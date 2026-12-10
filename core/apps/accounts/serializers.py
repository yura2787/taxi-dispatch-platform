from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import exceptions, serializers
from rest_framework.fields import get_error_detail

from apps.drivers.models import DriverProfile

from .models import PassengerProfile, User, phone_validator
from .tokens import rotate_refresh

EMAIL_TAKEN = "A user with this email already exists."


def encodable_text(value):
    """Refuses a lone surrogate ("\\ud800"): valid JSON, but no UTF-8 for the database
    or the hasher, which would fail with a 500."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise serializers.ValidationError("Enter valid text.", code="invalid") from None


TEXT = [encodable_text]

INVALID_CREDENTIALS = "The email or the password is incorrect."


class RegisterSerializer(serializers.Serializer):
    """The body of a registration; which kind of account it makes is the view's choice.

    Only these fields are read: anything else in the body (role, is_staff, ...) is
    ignored, so nobody can register as an admin or a dispatcher.
    """

    email = serializers.EmailField(max_length=254, validators=TEXT)
    # Kept exactly as typed: a space is a legitimate part of a password. Capped so a
    # huge body cannot keep the hasher busy.
    password = serializers.CharField(
        write_only=True, trim_whitespace=False, max_length=128, validators=TEXT
    )
    first_name = serializers.CharField(max_length=150, validators=TEXT)
    last_name = serializers.CharField(max_length=150, validators=TEXT)
    phone = serializers.CharField(max_length=16, validators=[*TEXT, phone_validator])

    def validate_email(self, value):
        email = User.objects.normalize_email(value)
        # Telling that an email is taken cannot be hidden without email confirmation;
        # registration is rate-limited instead.
        if User.objects.filter(email=email).exists():
            raise serializers.ValidationError(EMAIL_TAKEN, code="email_taken")
        return email

    def validate(self, attrs):
        # With the would-be user, so the similarity check sees the email and the name.
        # DRF calls this only once every field is valid: password errors come after
        # the field errors are fixed, never mixed with them.
        user = User(**{key: value for key, value in attrs.items() if key != "password"})
        try:
            validate_password(attrs["password"], user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": get_error_detail(exc)}) from exc
        return attrs

    def create(self, validated_data):
        register = validated_data.pop("register")
        try:
            return register(**validated_data)
        except IntegrityError:
            # Two registrations with one email at once: both pass validate_email, the
            # second hits the unique constraint. The same answer as above, not a 500.
            if User.objects.filter(email=validated_data["email"]).exists():
                raise serializers.ValidationError(
                    {"email": [serializers.ErrorDetail(EMAIL_TAKEN, code="email_taken")]}
                ) from None
            raise


class LoginSerializer(serializers.Serializer):
    """Email and password; ``validated_data["user"]`` is who they belong to.

    An unknown email, a wrong password and a deactivated account get one and the same
    answer, and take the same time: ModelBackend hashes the password even when no
    user has the email. So the user is looked up by authenticate() alone; a lookup of
    our own before it would answer an unknown email faster and give it away.
    """

    # Not an EmailField: a malformed email is just one more unknown email. A missing or
    # blank field is still a 400: it is about the shape of the request, not about
    # any account.
    email = serializers.CharField(max_length=254, validators=TEXT)
    password = serializers.CharField(
        write_only=True, trim_whitespace=False, max_length=128, validators=TEXT
    )

    def validate(self, attrs):
        user = authenticate(
            self.context.get("request"),
            email=User.objects.normalize_email(attrs["email"]),
            password=attrs["password"],
        )
        if user is None:
            raise exceptions.AuthenticationFailed(INVALID_CREDENTIALS)
        return {"user": user}


class RefreshTokenSerializer(serializers.Serializer):
    """A refresh token; ``save()`` blacklists it and returns a new pair."""

    # A real token is a few hundred ASCII characters; the cap keeps garbage short.
    refresh = serializers.CharField(max_length=4096, validators=TEXT)

    def create(self, validated_data):
        return rotate_refresh(validated_data["refresh"])


class PassengerProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = PassengerProfile
        fields = ("rating_avg", "rating_count", "default_payment_method")


class DriverProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = DriverProfile
        fields = ("status",)


class ProfileSerializer(serializers.ModelSerializer):
    """The account as its owner sees it; the profile of the other role is null."""

    # date_joined of AbstractUser is the creation time; the API calls it created_at.
    created_at = serializers.DateTimeField(source="date_joined", read_only=True)
    passenger = serializers.SerializerMethodField()
    driver = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            "id",
            "email",
            "phone",
            "first_name",
            "last_name",
            "role",
            "created_at",
            "passenger",
            "driver",
        )

    def get_passenger(self, user):
        profile = _profile(user, "passenger_profile")
        return PassengerProfileSerializer(profile).data if profile else None

    def get_driver(self, user):
        profile = _profile(user, "driver_profile")
        return DriverProfileSerializer(profile).data if profile else None


def _profile(user, related_name):
    # Dispatchers and admins have no profile at all.
    try:
        return getattr(user, related_name)
    except ObjectDoesNotExist:
        return None
