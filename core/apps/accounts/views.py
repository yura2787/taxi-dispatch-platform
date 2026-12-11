"""Thin API views: serializers validate, services do the work."""

from django.contrib.auth.models import update_last_login
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .serializers import (
    LoginSerializer,
    MeUpdateSerializer,
    PasswordChangeSerializer,
    ProfileSerializer,
    RefreshTokenSerializer,
    RegisterSerializer,
)
from .throttles import (
    LoginEmailThrottle,
    LoginThrottle,
    PasswordChangeThrottle,
    RegisterThrottle,
    TokenRefreshThrottle,
)
from .tokens import JWTAuthentication, revoke_refresh, rotate_refresh, token_pair


# Error reports (the debug page, mail to admins, an error tracker) mask the password.
@method_decorator(sensitive_post_parameters("password"), name="dispatch")
class RegisterView(APIView):
    """Creates an account and answers with its profile, without tokens: tokens are
    issued only by the login, one rate-limited place."""

    permission_classes = [AllowAny]
    # Public: a stale token left in the client's headers must not block registration.
    authentication_classes = []
    register = None  # the registration service, set by the subclasses
    throttle_classes = [RegisterThrottle]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save(register=self.register)
        return Response(ProfileSerializer(user).data, status=status.HTTP_201_CREATED)


class RegisterPassengerView(RegisterView):
    register = staticmethod(services.register_passenger)


class RegisterDriverView(RegisterView):
    register = staticmethod(services.register_driver)


class PublicTokenView(APIView):
    """A public view that answers a bad credential or token with 401 and a challenge."""

    permission_classes = [AllowAny]
    # Public: a stale token left in the client's headers must not get in the way.
    authentication_classes = []

    def get_authenticate_header(self, request):
        # Without authenticators DRF would turn the 401 into a 403; the challenge
        # names the scheme the issued tokens are used with.
        return JWTAuthentication().authenticate_header(request)


@method_decorator(sensitive_post_parameters("password"), name="dispatch")
class LoginView(PublicTokenView):
    """Email and password for a pair of tokens; the one place that checks a password."""

    throttle_classes = [LoginThrottle, LoginEmailThrottle]

    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        update_last_login(None, user)
        return Response(token_pair(user))


@method_decorator(sensitive_post_parameters("refresh"), name="dispatch")
class RefreshTokenView(PublicTokenView):
    """A refresh token for a new pair; the old refresh token stops working."""

    throttle_classes = [TokenRefreshThrottle]

    def post(self, request):
        serializer = RefreshTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(rotate_refresh(serializer.validated_data["refresh"]))


@method_decorator(sensitive_post_parameters("refresh"), name="dispatch")
class LogoutView(PublicTokenView):
    """Ends a session by its refresh token; no access token needed, so a client whose
    access token has expired can still log out."""

    def post(self, request):
        serializer = RefreshTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        revoke_refresh(serializer.validated_data["refresh"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """The profile of the user the access token belongs to."""

    http_method_names = ["get", "patch", "options"]

    def get(self, request):
        return Response(ProfileSerializer(request.user).data)

    def patch(self, request):
        serializer = MeUpdateSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(ProfileSerializer(user).data)


@method_decorator(sensitive_post_parameters("old_password", "new_password"), name="dispatch")
class PasswordChangeView(APIView):
    """Changes the password of the user the access token belongs to and logs every
    session of theirs out: to go on, the client logs in again."""

    throttle_classes = [PasswordChangeThrottle]

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data, context={"user": request.user})
        serializer.is_valid(raise_exception=True)
        services.change_password(request.user, serializer.validated_data["new_password"])
        return Response(status=status.HTTP_204_NO_CONTENT)
