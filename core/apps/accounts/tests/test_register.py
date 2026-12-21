"""Registration API: a passenger or a driver signs up and gets their profile back."""

import json
from datetime import datetime
from unittest import mock

import pytest
from django.db import IntegrityError
from django.urls import reverse
from rest_framework import status

from apps.accounts.models import PassengerProfile, Role, User
from apps.accounts.serializers import RegisterSerializer
from apps.accounts.views import RegisterPassengerView
from apps.drivers.models import DriverProfile, DriverStatus
from factories import DEFAULT_PASSWORD, make_user

PASSENGER_URL = reverse("accounts:register")
DRIVER_URL = reverse("accounts:register-driver")


def sign_up(**overrides):
    return {
        "email": "olena@example.com",
        "password": DEFAULT_PASSWORD,
        "first_name": "Olena",
        "last_name": "Koval",
        "phone": "+380501234567",
        **overrides,
    }


def field_codes(response, field):
    return [error["code"] for error in response.data["error"]["details"][field]]


@pytest.mark.django_db
class TestRegisterPassenger:
    def test_passenger_is_created_and_gets_the_profile_back(self, api_client):
        response = api_client.post(PASSENGER_URL, sign_up(), format="json")

        assert response.status_code == status.HTTP_201_CREATED
        user = User.objects.get(email="olena@example.com")
        body = response.json()
        assert body == {
            "id": user.pk,
            "email": "olena@example.com",
            "phone": "+380501234567",
            "first_name": "Olena",
            "last_name": "Koval",
            "role": "passenger",
            "created_at": body["created_at"],
            "passenger": {
                "rating_avg": "5.00",
                "rating_count": 0,
                "default_payment_method": "cash",
            },
            "driver": None,
        }

    def test_created_at_is_iso_8601_in_utc(self, api_client):
        response = api_client.post(PASSENGER_URL, sign_up(), format="json")

        created_at = response.json()["created_at"]
        assert created_at.endswith("Z")
        assert datetime.fromisoformat(created_at).utcoffset().total_seconds() == 0

    def test_passenger_gets_a_profile_in_the_database(self, api_client):
        api_client.post(PASSENGER_URL, sign_up(), format="json")

        user = User.objects.get(email="olena@example.com")
        assert user.role == Role.PASSENGER
        assert PassengerProfile.objects.filter(user=user).exists()
        assert not DriverProfile.objects.filter(user=user).exists()

    def test_password_is_stored_as_a_hash_and_never_returned(self, api_client):
        response = api_client.post(PASSENGER_URL, sign_up(), format="json")

        user = User.objects.get(email="olena@example.com")
        assert user.check_password(DEFAULT_PASSWORD)
        assert "password" not in response.json()
        assert user.password not in response.content.decode()

    def test_email_is_stored_normalised(self, api_client):
        api_client.post(PASSENGER_URL, sign_up(email=" Olena@Example.COM "), format="json")

        assert User.objects.filter(email="olena@example.com").exists()

    def test_password_keeps_its_spaces(self, api_client):
        password = f" {DEFAULT_PASSWORD} "

        api_client.post(PASSENGER_URL, sign_up(password=password), format="json")

        assert User.objects.get(email="olena@example.com").check_password(password)


@pytest.mark.django_db
class TestRegisterDriver:
    def test_driver_is_created_with_a_pending_profile(self, api_client):
        response = api_client.post(DRIVER_URL, sign_up(), format="json")

        assert response.status_code == status.HTTP_201_CREATED
        body = response.json()
        assert body["role"] == "driver"
        assert body["driver"] == {"status": "pending"}
        assert body["passenger"] is None
        user = User.objects.get(email="olena@example.com")
        assert user.driver_profile.status == DriverStatus.PENDING
        assert not PassengerProfile.objects.filter(user=user).exists()


@pytest.mark.django_db
def test_stale_token_in_the_headers_does_not_block_registration(api_client):
    api_client.credentials(HTTP_AUTHORIZATION="Bearer expired.or.garbage")

    response = api_client.post(PASSENGER_URL, sign_up(), format="json")

    assert response.status_code == status.HTTP_201_CREATED


@pytest.mark.django_db
class TestNoPrivilegesFromTheBody:
    @pytest.mark.parametrize("url", [PASSENGER_URL, DRIVER_URL])
    def test_role_and_admin_flags_in_the_body_are_ignored(self, api_client, url):
        body = sign_up(role="admin", is_staff=True, is_superuser=True)

        response = api_client.post(url, body, format="json")

        assert response.status_code == status.HTTP_201_CREATED
        user = User.objects.get(email="olena@example.com")
        assert user.role in (Role.PASSENGER, Role.DRIVER)
        assert not user.is_staff
        assert not user.is_superuser


@pytest.mark.django_db
class TestInvalidRegistration:
    @pytest.mark.parametrize("url", [PASSENGER_URL, DRIVER_URL])
    def test_email_taken_in_another_case_is_email_taken(self, api_client, url):
        make_user(email="olena@example.com")

        response = api_client.post(url, sign_up(email="OLENA@example.com"), format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["code"] == "validation_error"
        assert field_codes(response, "email") == ["email_taken"]

    def test_email_taken_by_a_simultaneous_registration_is_email_taken_not_500(self, api_client):
        # The other request passed its own check first and then created the user:
        # this one gets past validate_email and hits the unique constraint.
        make_user(email="olena@example.com")
        with mock.patch.object(RegisterSerializer, "validate_email", lambda self, v: v):
            response = api_client.post(PASSENGER_URL, sign_up(), format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert field_codes(response, "email") == ["email_taken"]
        assert User.objects.filter(email="olena@example.com").count() == 1

    def test_integrity_error_not_about_the_email_is_not_disguised(self, api_client):
        # Only a taken email becomes email_taken; any other broken constraint is a bug.
        failing = mock.Mock(side_effect=IntegrityError("some other constraint"))
        with (
            mock.patch.object(RegisterPassengerView, "register", staticmethod(failing)),
            pytest.raises(IntegrityError),
        ):
            api_client.post(PASSENGER_URL, sign_up(), format="json")

    @pytest.mark.parametrize(
        ("field", "value", "code"),
        [
            ("password", "Short-1", "password_too_short"),
            ("password", "olena@example.co", "password_too_similar"),
            ("phone", "0501234567", "invalid_phone"),
            ("phone", "", "blank"),
            ("first_name", "", "blank"),
            ("last_name", "   ", "blank"),
            ("email", "not-an-email", "invalid"),
            ("first_name", "Olena\u200f", "invalid_name"),
        ],
    )
    def test_invalid_field_is_reported_with_its_code(self, api_client, field, value, code):
        response = api_client.post(PASSENGER_URL, sign_up(**{field: value}), format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert code in field_codes(response, field)
        assert not User.objects.exists()

    def test_email_too_long_once_in_lower_case_is_max_length_not_500(
        self, api_client, email_too_long_in_lower_case
    ):
        body = sign_up(email=email_too_long_in_lower_case)

        response = api_client.post(PASSENGER_URL, body, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert field_codes(response, "email") == ["max_length"]
        assert not User.objects.exists()

    @pytest.mark.parametrize("field", ["email", "password", "first_name", "last_name", "phone"])
    def test_every_field_is_required(self, api_client, field):
        body = sign_up()
        del body[field]

        response = api_client.post(PASSENGER_URL, body, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert field_codes(response, field) == ["required"]

    def test_password_close_to_the_first_name_is_refused(self, api_client):
        # The would-be user carries the names too, not only the email.
        body = sign_up(first_name="Oleksandra", password="Oleksandra1")

        response = api_client.post(PASSENGER_URL, body, format="json")

        assert "password_too_similar" in field_codes(response, "password")

    def test_password_errors_wait_until_the_other_fields_are_valid(self, api_client):
        body = sign_up(phone="0501234567", password="Short-1")

        response = api_client.post(PASSENGER_URL, body, format="json")

        assert set(response.data["error"]["details"]) == {"phone"}

    def test_body_that_is_not_an_object_is_a_validation_error(self, api_client):
        response = api_client.post(PASSENGER_URL, [], format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert field_codes(response, "non_field_errors") == ["invalid"]

    def test_form_encoded_body_is_an_unsupported_media_type(self, api_client):
        response = api_client.post(PASSENGER_URL, sign_up())  # multipart, not JSON

        assert response.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE

    @pytest.mark.parametrize("field", ["email", "password", "first_name", "last_name", "phone"])
    def test_lone_surrogate_is_a_validation_error_not_a_500(self, api_client, field):
        body = json.dumps(sign_up(**{field: "x\ud800"}), ensure_ascii=True)

        response = api_client.post(PASSENGER_URL, body, content_type="application/json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "invalid" in field_codes(response, field)

    def test_broken_json_is_invalid_json(self, api_client):
        response = api_client.post(PASSENGER_URL, '{"email": ', content_type="application/json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["code"] == "invalid_json"

    def test_get_is_not_allowed(self, api_client):
        response = api_client.get(PASSENGER_URL)

        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED


@pytest.mark.django_db
class TestAtomicity:
    @pytest.mark.parametrize(
        ("url", "profile_model"),
        [(PASSENGER_URL, PassengerProfile), (DRIVER_URL, DriverProfile)],
    )
    def test_failed_profile_leaves_no_user_behind(self, api_client, url, profile_model):
        with (
            mock.patch.object(profile_model.objects, "create", side_effect=RuntimeError),
            pytest.raises(RuntimeError),
        ):
            api_client.post(url, sign_up(), format="json")

        assert not User.objects.exists()
