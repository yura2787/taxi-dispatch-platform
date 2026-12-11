"""Registration services: what a new passenger or driver consists of, all or nothing."""

from unittest import mock

import pytest
from django.db import IntegrityError

from apps.accounts.models import PassengerProfile, Role, User
from apps.accounts.services import register_driver, register_passenger
from apps.drivers.models import DriverProfile, DriverStatus
from factories import DEFAULT_PASSWORD

NEW_ACCOUNT = {
    "email": "Olena@Example.com",
    "password": DEFAULT_PASSWORD,
    "first_name": "Olena",
    "last_name": "Koval",
    "phone": "+380501234567",
}


@pytest.mark.django_db
class TestRegisterPassenger:
    def test_passenger_gets_the_role_and_a_default_profile(self):
        user = register_passenger(**NEW_ACCOUNT)

        assert user.role == Role.PASSENGER
        profile = user.passenger_profile
        assert profile.rating_avg == 5
        assert profile.rating_count == 0
        assert profile.default_payment_method == "cash"

    def test_passenger_has_no_driver_profile(self):
        user = register_passenger(**NEW_ACCOUNT)

        assert not DriverProfile.objects.filter(user=user).exists()

    def test_account_data_is_stored_as_given_with_a_normalised_email(self):
        user = register_passenger(**NEW_ACCOUNT)

        user.refresh_from_db()
        assert user.email == "olena@example.com"
        assert (user.first_name, user.last_name, user.phone) == (
            "Olena",
            "Koval",
            "+380501234567",
        )
        assert user.check_password(DEFAULT_PASSWORD)

    def test_failed_profile_leaves_no_user_behind(self):
        with (
            mock.patch.object(PassengerProfile.objects, "create", side_effect=RuntimeError),
            pytest.raises(RuntimeError),
        ):
            register_passenger(**NEW_ACCOUNT)

        assert not User.objects.exists()

    def test_taken_email_in_another_case_creates_nothing_more(self):
        register_passenger(**NEW_ACCOUNT)

        with pytest.raises(IntegrityError):
            register_passenger(**{**NEW_ACCOUNT, "email": "OLENA@example.com"})

        assert User.objects.count() == 1
        assert PassengerProfile.objects.count() == 1


@pytest.mark.django_db
class TestRegisterDriver:
    def test_driver_gets_the_role_and_a_pending_profile(self):
        user = register_driver(**NEW_ACCOUNT)

        assert user.role == Role.DRIVER
        assert user.driver_profile.status == DriverStatus.PENDING

    def test_driver_has_no_passenger_profile(self):
        user = register_driver(**NEW_ACCOUNT)

        assert not PassengerProfile.objects.filter(user=user).exists()

    def test_failed_profile_leaves_no_user_behind(self):
        with (
            mock.patch.object(DriverProfile.objects, "create", side_effect=RuntimeError),
            pytest.raises(RuntimeError),
        ):
            register_driver(**NEW_ACCOUNT)

        assert not User.objects.exists()
