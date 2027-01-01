import unicodedata

from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import exceptions, serializers
from rest_framework.fields import get_error_detail

from apps.drivers.models import DriverProfile

from .managers import EMAIL_MAX_LENGTH
from .models import PassengerProfile, Role, User, phone_validator

EMAIL_TAKEN = "A user with this email already exists."


def encodable_text(value):
    """Refuses a lone surrogate ("\\ud800"): valid JSON, but no UTF-8 for the database
    or the hasher, which would fail with a 500."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise serializers.ValidationError("Enter valid text.", code="invalid") from None


TEXT = [encodable_text]


def plain_name(value):
    """Refuses control and invisible formatting characters in a name: a line break or
    a right-to-left override would let a name pose as another in the dispatcher's
    screens. Letters, spaces, apostrophes and hyphens of any script are fine."""
    if any(unicodedata.category(char) in {"Cc", "Cf", "Co"} for char in value):
        raise serializers.ValidationError(
            "Use letters, spaces, apostrophes and hyphens only.", code="invalid_name"
        )


NAME = [*TEXT, plain_name]

INVALID_CREDENTIALS = "The email or the password is incorrect."


class PersonSerializer(serializers.Serializer):
    """Who the user is: the same rules at registration and in /api/me/."""

    first_name = serializers.CharField(max_length=150, validators=NAME)
    last_name = serializers.CharField(max_length=150, validators=NAME)
    phone = serializers.CharField(max_length=16, validators=[*TEXT, phone_validator])


class RegisterSerializer(PersonSerializer):
    """The body of a registration; which kind of account it makes is the view's choice.

    Only these fields are read: anything else in the body (role, is_staff, ...) is
    ignored, so nobody can register as an admin or a dispatcher.
    """

    email = serializers.EmailField(max_length=EMAIL_MAX_LENGTH, validators=TEXT)
    # Kept exactly as typed: a space is a legitimate part of a password. Capped so a
    # huge body cannot keep the hasher busy.
    password = serializers.CharField(
        write_only=True, trim_whitespace=False, max_length=128, validators=TEXT
    )

    def validate_email(self, value):
        email = User.objects.normalize_email(value)
        # max_length above is checked as typed; lower case can make it longer than
        # the column, which would fail in the database with a 500.
        if len(email) > EMAIL_MAX_LENGTH:
            raise serializers.ValidationError(
                f"Ensure this field has no more than {EMAIL_MAX_LENGTH} characters.",
                code="max_length",
            )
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


class MeUpdateSerializer(PersonSerializer):
    """What a user may change about themselves: names and phone, nothing else.

    Any other field in the body (email, role, is_staff, ...) is ignored. The new
    name reaches the tokens with the next refresh, which reads the user afresh.
    """

    def update(self, user, validated_data):
        for field, value in validated_data.items():
            setattr(user, field, value)
        if validated_data:
            user.save(update_fields=list(validated_data))
        return user


class PasswordChangeSerializer(serializers.Serializer):
    """The current password, to prove it is the owner, and a new one that passes the
    same validators as at registration. Needs the user in ``context["user"]``."""

    old_password = serializers.CharField(
        write_only=True, trim_whitespace=False, max_length=128, validators=TEXT
    )
    new_password = serializers.CharField(
        write_only=True, trim_whitespace=False, max_length=128, validators=TEXT
    )

    def validate_old_password(self, value):
        if not self.context["user"].check_password(value):
            raise serializers.ValidationError(
                "The current password is incorrect.", code="wrong_password"
            )
        return value

    def validate_new_password(self, value):
        try:
            validate_password(value, self.context["user"])
        except DjangoValidationError as exc:
            raise serializers.ValidationError(get_error_detail(exc)) from exc
        return value

    def validate(self, attrs):
        # Not a change, yet it would log every session out.
        if attrs["new_password"] == attrs["old_password"]:
            raise serializers.ValidationError(
                {"new_password": "The new password is the same as the current one."},
                code="same_password",
            )
        return attrs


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
    """The body of a refresh and of a logout: just the refresh token."""

    # The cap keeps garbage short, but must fit every real token, or its user can neither
    # refresh nor log out. A token carries the user's name with non-ASCII characters
    # written as \uXXXX. Measured: about 700 characters with an ordinary Latin name, 5500
    # with the longest one the form takes (300 emoji).
    refresh = serializers.CharField(max_length=8192, validators=TEXT)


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
        profile = _profile(user, Role.PASSENGER, "passenger_profile")
        return PassengerProfileSerializer(profile).data if profile else None

    def get_driver(self, user):
        profile = _profile(user, Role.DRIVER, "driver_profile")
        return DriverProfileSerializer(profile).data if profile else None


def _profile(user, role, related_name):
    # Only the role's own profile can exist (dispatchers and admins have none), so
    # the other one is not looked for in the database.
    if user.role != role:
        return None
    try:
        return getattr(user, related_name)
    except ObjectDoesNotExist:
        return None
