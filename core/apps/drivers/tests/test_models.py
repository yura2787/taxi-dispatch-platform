"""The driver profile: a new driver waits for approval, and only known statuses exist."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from apps.drivers.models import DriverProfile, DriverStatus
from factories import make_driver


@pytest.mark.django_db
class TestDriverProfile:
    def test_new_driver_profile_is_pending(self, driver):
        assert driver.driver_profile.status == DriverStatus.PENDING

    def test_builder_puts_the_profile_into_the_requested_status(self):
        driver = make_driver(status=DriverStatus.APPROVED)

        assert DriverProfile.objects.get(user=driver).status == DriverStatus.APPROVED

    def test_status_outside_the_list_is_rejected(self, driver):
        profile = driver.driver_profile
        profile.status = "on_vacation"

        with pytest.raises(ValidationError) as exc_info:
            profile.full_clean()

        assert "status" in exc_info.value.message_dict

    def test_database_rejects_a_status_outside_the_list(self, driver):
        # .update() skips full_clean, so only the constraint can stop it.
        with pytest.raises(IntegrityError), transaction.atomic():
            DriverProfile.objects.filter(user=driver).update(status="on_vacation")

    def test_profile_is_shown_by_the_driver_email(self, driver):
        assert str(driver.driver_profile) == f"Driver profile of {driver.email}"

    def test_profile_is_deleted_with_the_user(self, driver):
        driver.delete()

        assert not DriverProfile.objects.exists()
