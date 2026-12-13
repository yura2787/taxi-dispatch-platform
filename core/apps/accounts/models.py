from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.db.models.functions import Lower

from .managers import EMAIL_MAX_LENGTH, UserManager


class Role(models.TextChoices):
    """One role per user; API permissions are decided by it alone.

    The values are a contract: they travel in the JWT `role` claim and must match
    Role in realtime/app/auth.py (dispatcher is added there with the JWT check).
    """

    PASSENGER = "passenger", "Passenger"
    DRIVER = "driver", "Driver"
    # Watches the live map; no access to the Django admin.
    DISPATCHER = "dispatcher", "Dispatcher"
    # The only role that may have is_staff / is_superuser.
    ADMIN = "admin", "Admin"


# E.164: "+", a country code that does not start with 0, at most 15 digits in all.
# \Z, not $: $ also matches before a trailing newline.
phone_validator = RegexValidator(
    regex=r"^\+[1-9][0-9]{7,14}\Z",
    message="Enter a phone number in international format, e.g. +380501234567.",
    code="invalid_phone",
)


class User(AbstractUser):
    username = None
    # unique=True is what Django's auth checks require of USERNAME_FIELD; the
    # case-insensitive constraint below is the real rule.
    email = models.EmailField("email address", max_length=EMAIL_MAX_LENGTH, unique=True)
    # Required at registration, empty only for admins made by `createsuperuser`.
    # Not unique: nothing confirms that the number belongs to the user (no SMS).
    phone = models.CharField(max_length=16, blank=True, validators=[phone_validator])
    role = models.CharField(max_length=16, choices=Role, default=Role.PASSENGER, db_index=True)

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        constraints = [
            # A safety net under the manager's normalisation: even an email saved
            # around it cannot duplicate an account in another letter case.
            models.UniqueConstraint(Lower("email"), name="accounts_user_email_ci_unique"),
            # Only admins may enter the Django admin (clean() explains it in forms).
            models.CheckConstraint(
                condition=models.Q(is_superuser=False) | models.Q(role=Role.ADMIN),
                name="accounts_user_superuser_is_admin",
            ),
            models.CheckConstraint(
                condition=models.Q(is_staff=False) | models.Q(role=Role.ADMIN),
                name="accounts_user_staff_is_admin",
            ),
        ]

    def __str__(self):
        return self.email

    # Set by set_unusable_password() until the user is saved; see save().
    _password_turned_off = False

    def save(self, *args, **kwargs):
        # Also for a user saved around the manager (User(...).save(), objects.create):
        # login looks the email up normalised, so a mixed-case one could never log in.
        self.email = self.__class__.objects.normalize_email(self.email)

        # Whether this save changes the password of an existing user, read before
        # AbstractBaseUser.save() clears _password. Django sets that flag in
        # set_password() only, and clears it when it rehashes the same password with
        # a newer hasher at login: not a change. A new user has no sessions yet.
        update_fields = kwargs.get("update_fields")
        saves_password = update_fields is None or "password" in update_fields
        changed = self._password is not None or self._password_turned_off
        if saves_password and changed and not self._state.adding:
            # A new password ends every session, wherever it was set: the API, the
            # admin, `manage.py changepassword`. Both or neither: a password saved
            # without its revocation would leave a thief's refresh token working.
            with transaction.atomic(using=kwargs.get("using")):
                super().save(*args, **kwargs)
                from .services import revoke_refresh_tokens  # services imports this module

                revoke_refresh_tokens(self)
        else:
            super().save(*args, **kwargs)
        if saves_password:
            self._password_turned_off = False

    def set_unusable_password(self):
        # Django does not count this as a password change, but turning password login
        # off (the admin offers it for a compromised account) must end the sessions too.
        super().set_unusable_password()
        self._password_turned_off = True

    def clean(self):
        super().clean()  # normalises the email through UserManager.normalize_email
        errors = {}
        # clean_fields() checked the length as typed, before the normalisation above.
        if len(self.email) > EMAIL_MAX_LENGTH:
            errors["email"] = ValidationError(
                f"Ensure this value has at most {EMAIL_MAX_LENGTH} characters in lower case "
                f"(it has {len(self.email)}).",
                code="max_length",
            )
        # Keyed by the flag, not by role: the role is fixed once the user exists,
        # so the flag is what the admin has to change.
        if self.is_superuser and self.role != Role.ADMIN:
            errors["is_superuser"] = "Only a user with the admin role can be a superuser."
        if self.is_staff and self.role != Role.ADMIN:
            errors["is_staff"] = "Only a user with the admin role can access the admin site."
        if errors:
            raise ValidationError(errors)

    @property
    def full_name(self):
        """First and last name, without a stray space if one is missing."""
        return self.get_full_name()


class PaymentMethod(models.TextChoices):
    CASH = "cash", "Cash"
    CARD = "card", "Card"


class PassengerProfile(models.Model):
    """What a passenger has beyond the account; exactly one per passenger.

    Made together with the user by services.register_passenger, never by a signal:
    one transaction, and the role decides which profile a user gets.
    """

    user = models.OneToOneField(
        User, primary_key=True, on_delete=models.CASCADE, related_name="passenger_profile"
    )
    # Average of the ratings drivers gave; a new passenger starts at the top.
    rating_avg = models.DecimalField(max_digits=3, decimal_places=2, default=Decimal("5.00"))
    rating_count = models.PositiveIntegerField(default=0)
    # Card payments arrive with Stripe (stage 7); until then every trip is cash.
    default_payment_method = models.CharField(
        max_length=8, choices=PaymentMethod, default=PaymentMethod.CASH
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating_avg__gte=Decimal("1.00"))
                & models.Q(rating_avg__lte=Decimal("5.00")),
                name="accounts_passengerprofile_rating_avg_range",
            ),
        ]

    def __str__(self):
        return f"Passenger profile of {self.user}"
