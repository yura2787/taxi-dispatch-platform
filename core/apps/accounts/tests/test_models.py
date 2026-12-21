"""The custom user model (email login, roles, who may be staff), the passenger
profile, and the migrations."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction

from apps.accounts.models import PaymentMethod, Role, User
from factories import DEFAULT_PASSWORD, make_dispatcher, make_user


def test_project_uses_the_custom_user_model():
    assert get_user_model() is User


def test_roles_match_the_realtime_contract():
    # The values travel in the JWT `role` claim; realtime/app/auth.py has the same
    # Role enum (dispatcher is added there with the JWT check).
    assert set(Role.values) == {"passenger", "driver", "dispatcher", "admin"}


@pytest.mark.django_db
class TestEmail:
    def test_email_is_stored_in_lower_case(self):
        user = User.objects.create_user(email="  Olena@Example.COM ", password=DEFAULT_PASSWORD)

        assert user.email == "olena@example.com"

    def test_email_saved_around_the_manager_is_normalised_too(self):
        user = User.objects.create(email="Olena@Example.com")

        user.refresh_from_db()
        assert user.email == "olena@example.com"

    def test_same_email_in_another_case_is_rejected_by_the_database(self):
        # bulk_create skips save(), so only the case-insensitive constraint can stop it.
        User.objects.bulk_create([User(email="Olena@Example.com")])

        with pytest.raises(IntegrityError), transaction.atomic():
            User.objects.create_user(email="olena@example.com", password=DEFAULT_PASSWORD)

    def test_user_without_email_is_refused(self):
        with pytest.raises(ValueError, match="email must be set"):
            User.objects.create_user(email="  ", password=DEFAULT_PASSWORD)

    def test_email_too_long_once_in_lower_case_is_refused_before_the_database(
        self, email_too_long_in_lower_case
    ):
        with pytest.raises(ValueError, match="longer than 254"):
            User.objects.create_user(email=email_too_long_in_lower_case, password=DEFAULT_PASSWORD)

        assert not User.objects.exists()

    def test_full_clean_reports_an_email_too_long_once_in_lower_case(
        self, email_too_long_in_lower_case
    ):
        user = User(email=email_too_long_in_lower_case, role=Role.PASSENGER)
        user.set_unusable_password()

        with pytest.raises(ValidationError) as exc_info:
            user.full_clean()

        # As typed it fits, so only the check after the normalisation catches it.
        assert [error.code for error in exc_info.value.error_dict["email"]] == ["max_length"]
        assert set(exc_info.value.error_dict) == {"email"}

    def test_natural_key_lookup_ignores_letter_case(self):
        user = make_user(email="olena@example.com")

        found = User.objects.get_by_natural_key("OLENA@example.com")

        assert found == user

    def test_unknown_email_is_not_found_by_natural_key(self):
        with pytest.raises(User.DoesNotExist):
            User.objects.get_by_natural_key("nobody@example.com")

    def test_full_clean_reports_an_email_taken_in_another_case_on_the_field(self):
        make_user(email="olena@example.com")
        user = User(email="Olena@Example.com", role=Role.PASSENGER)
        user.set_unusable_password()

        with pytest.raises(ValidationError) as exc_info:
            user.full_clean()

        # clean() normalises first, so the plain unique check on the field catches it.
        assert set(exc_info.value.message_dict) == {"email"}

    def test_clean_normalises_the_email(self):
        user = User(email="Olena@Example.com", role=Role.PASSENGER)

        user.clean()

        assert user.email == "olena@example.com"


@pytest.mark.django_db
class TestCreateUser:
    def test_new_user_is_a_passenger_without_admin_rights(self):
        user = User.objects.create_user(email="olena@example.com", password=DEFAULT_PASSWORD)

        assert user.role == Role.PASSENGER
        assert not user.is_staff
        assert not user.is_superuser

    def test_password_is_stored_as_a_hash(self):
        user = make_user(password=DEFAULT_PASSWORD)

        assert user.password != DEFAULT_PASSWORD
        assert user.check_password(DEFAULT_PASSWORD)

    @pytest.mark.parametrize("flag", ["is_staff", "is_superuser"])
    def test_admin_flag_on_another_role_is_refused(self, flag):
        with pytest.raises(ValueError, match="role=admin"):
            User.objects.create_user(
                email="olena@example.com", password=DEFAULT_PASSWORD, **{flag: True}
            )

    def test_user_without_password_cannot_log_in_with_any(self):
        user = User.objects.create_user(email="olena@example.com")

        assert not user.has_usable_password()


@pytest.mark.django_db
class TestCreateSuperuser:
    def test_superuser_is_an_admin_with_staff_rights(self, admin_user):
        assert admin_user.role == Role.ADMIN
        assert admin_user.is_staff
        assert admin_user.is_superuser

    def test_superuser_with_another_role_is_refused(self):
        with pytest.raises(ValueError, match="role=admin"):
            User.objects.create_superuser(
                email="boss@example.com", password=DEFAULT_PASSWORD, role=Role.DRIVER
            )

    @pytest.mark.parametrize("flag", ["is_staff", "is_superuser"])
    def test_superuser_without_an_admin_flag_is_refused(self, flag):
        with pytest.raises(ValueError, match=flag):
            User.objects.create_superuser(
                email="boss@example.com", password=DEFAULT_PASSWORD, **{flag: False}
            )

    def test_createsuperuser_command_makes_an_admin(self, monkeypatch):
        monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", DEFAULT_PASSWORD)

        call_command("createsuperuser", "--noinput", "--email", "Boss@Example.com")

        user = User.objects.get(email="boss@example.com")
        assert user.role == Role.ADMIN
        assert user.is_staff
        assert user.is_superuser


@pytest.mark.django_db
class TestAdminRightsNeedAdminRole:
    @pytest.mark.parametrize(
        ("role", "flags"),
        [
            (Role.DISPATCHER, {"is_staff": True}),
            (Role.PASSENGER, {"is_superuser": True}),
        ],
    )
    def test_database_rejects_admin_flags_on_another_role(self, role, flags):
        with pytest.raises(IntegrityError), transaction.atomic():
            User.objects.create(email="x@example.com", role=role, **flags)

    def test_database_accepts_admin_flags_on_an_admin(self):
        user = User.objects.create(
            email="boss@example.com", role=Role.ADMIN, is_staff=True, is_superuser=True
        )

        assert user.pk is not None

    @pytest.mark.parametrize("flag", ["is_staff", "is_superuser"])
    def test_clean_explains_which_flag_needs_the_admin_role(self, flag):
        user = User(email="x@example.com", role=Role.DISPATCHER, **{flag: True})

        with pytest.raises(ValidationError) as exc_info:
            user.clean()

        # Keyed by the flag: that is the field the admin form can change.
        assert set(exc_info.value.message_dict) == {flag}

    def test_clean_reports_both_flags_at_once(self):
        user = User(email="x@example.com", role=Role.PASSENGER, is_staff=True, is_superuser=True)

        with pytest.raises(ValidationError) as exc_info:
            user.clean()

        assert set(exc_info.value.message_dict) == {"is_staff", "is_superuser"}

    def test_full_clean_shows_only_the_readable_error_not_the_constraint(self):
        # This is what the admin form runs: the flag error from clean() must not be
        # joined by the raw "Constraint ... is violated" message.
        user = User(email="x@example.com", role=Role.DISPATCHER, is_staff=True)
        user.set_unusable_password()

        with pytest.raises(ValidationError) as exc_info:
            user.full_clean()

        assert set(exc_info.value.message_dict) == {"is_staff"}

    def test_clean_accepts_a_plain_dispatcher(self):
        user = make_dispatcher()

        user.clean()  # no ValidationError


@pytest.mark.django_db
class TestPhone:
    @pytest.mark.parametrize("phone", ["+380501234567", "+12025550123", ""])
    def test_valid_or_empty_phone_passes_validation(self, phone):
        user = make_user(phone=phone)

        user.full_clean()  # no ValidationError

    @pytest.mark.parametrize(
        "phone",
        [
            "0501234567",  # no "+" and country code
            "+0501234567",  # country codes never start with 0
            "+380 50 123 45 67",  # spaces
            "+3805",  # too short
            "+3805012345678901",  # longer than E.164 allows
            "+380501234567\n",  # a trailing newline slips through "$", not "\Z"
        ],
    )
    def test_phone_outside_e164_is_rejected(self, phone):
        user = make_user()
        user.phone = phone

        with pytest.raises(ValidationError) as exc_info:
            user.full_clean()

        assert "phone" in exc_info.value.message_dict


class TestNames:
    def test_full_name_joins_first_and_last_name(self):
        user = User(first_name="Olena", last_name="Koval")

        assert user.full_name == "Olena Koval"

    def test_full_name_without_last_name_has_no_stray_space(self):
        user = User(first_name="Olena", last_name="")

        assert user.full_name == "Olena"

    def test_user_is_shown_by_email(self):
        user = User(email="olena@example.com")

        assert str(user) == "olena@example.com"


@pytest.mark.django_db
def test_every_model_change_has_a_migration():
    # Exits with an error if makemigrations would generate anything.
    call_command("makemigrations", "--check", "--dry-run", verbosity=0)


@pytest.mark.django_db
class TestPassengerProfile:
    def test_new_passenger_starts_with_top_rating_and_cash(self, passenger):
        profile = passenger.passenger_profile

        assert profile.rating_avg == Decimal("5.00")
        assert profile.rating_count == 0
        assert profile.default_payment_method == PaymentMethod.CASH

    @pytest.mark.parametrize("rating", [Decimal("0.99"), Decimal("5.01")])
    def test_rating_outside_one_to_five_is_rejected_by_the_database(self, passenger, rating):
        profile = passenger.passenger_profile
        profile.rating_avg = rating

        with pytest.raises(IntegrityError), transaction.atomic():
            profile.save()

    @pytest.mark.parametrize("rating", [Decimal("1.00"), Decimal("5.00")])
    def test_rating_on_the_bounds_is_accepted(self, passenger, rating):
        profile = passenger.passenger_profile
        profile.rating_avg = rating

        profile.save()  # no IntegrityError

    def test_profile_is_shown_by_the_passenger_email(self, passenger):
        assert str(passenger.passenger_profile) == f"Passenger profile of {passenger.email}"
