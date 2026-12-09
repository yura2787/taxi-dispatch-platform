from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from rest_framework import serializers
from rest_framework.fields import get_error_detail

from apps.drivers.models import DriverProfile

from .models import PassengerProfile, User, phone_validator

EMAIL_TAKEN = "A user with this email already exists."


class RegisterSerializer(serializers.Serializer):
    """The body of a registration; which kind of account it makes is the view's choice.

    Only these fields are read: anything else in the body (role, is_staff, ...) is
    ignored, so nobody can register as an admin or a dispatcher.
    """

    email = serializers.EmailField(max_length=254)
    # Kept exactly as typed: a space is a legitimate part of a password. Capped so a
    # huge body cannot keep the hasher busy.
    password = serializers.CharField(write_only=True, trim_whitespace=False, max_length=128)
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=16, validators=[phone_validator])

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
