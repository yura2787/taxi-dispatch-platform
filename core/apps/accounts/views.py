"""Thin API views: serializers validate, services do the work."""

from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .serializers import ProfileSerializer, RegisterSerializer


class RegisterView(APIView):
    """Creates an account and answers with its profile, without tokens: tokens are
    issued only by the login, one rate-limited place."""

    permission_classes = [AllowAny]
    # Public: a stale token left in the client's headers must not block registration.
    authentication_classes = []
    register = None  # the registration service, set by the subclasses

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save(register=self.register)
        return Response(ProfileSerializer(user).data, status=status.HTTP_201_CREATED)


class RegisterPassengerView(RegisterView):
    register = staticmethod(services.register_passenger)


class RegisterDriverView(RegisterView):
    register = staticmethod(services.register_driver)
