"""Login: email and password for a pair of tokens, one answer for every failure."""

import json
from unittest import mock

import pytest
from asgiref.sync import async_to_sync
from django.contrib.auth.hashers import make_password
from django.urls import reverse
from rest_framework import status

from apps.accounts.backends import EmailBackend
from apps.accounts.models import User
from config.settings import base as base_settings
from factories import DEFAULT_PASSWORD, make_admin, make_dispatcher, make_driver, make_passenger

LOGIN_URL = reverse("accounts:login")


def log_in(client, email, password=DEFAULT_PASSWORD):
    return client.post(LOGIN_URL, {"email": email, "password": password}, format="json")


@pytest.mark.django_db
class TestLogin:
    def test_right_credentials_give_an_access_and_a_refresh_token(
        self, api_client, passenger, decode_as_realtime
    ):
        response = log_in(api_client, passenger.email)

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert set(body) == {"access", "refresh"}
        access = decode_as_realtime(body["access"])
        assert (access["token_type"], access["user_id"], access["role"]) == (
            "access",
            passenger.pk,
            "passenger",
        )
        assert decode_as_realtime(body["refresh"])["token_type"] == "refresh"

    def test_login_records_the_time_of_the_last_login(self, api_client, passenger):
        assert passenger.last_login is None

        log_in(api_client, passenger.email)

        passenger.refresh_from_db()
        assert passenger.last_login is not None

    @pytest.mark.parametrize("typed", ["OLENA@EXAMPLE.COM", "  olena@example.com "])
    def test_email_is_matched_however_it_was_typed(self, api_client, typed):
        make_passenger(email="olena@example.com")

        response = log_in(api_client, typed)

        assert response.status_code == status.HTTP_200_OK

    def test_password_is_compared_exactly_as_typed(self, api_client):
        user = make_passenger(password=f" {DEFAULT_PASSWORD} ")

        assert log_in(api_client, user.email, f" {DEFAULT_PASSWORD} ").status_code == 200
        assert log_in(api_client, user.email, DEFAULT_PASSWORD).status_code == 401

    def test_password_hashed_by_an_older_hasher_still_logs_in(
        self, api_client, passenger, settings
    ):
        settings.PASSWORD_HASHERS = base_settings.PASSWORD_HASHERS
        passenger.password = make_password(DEFAULT_PASSWORD, hasher="pbkdf2_sha256")
        passenger.save(update_fields=["password"])

        response = log_in(api_client, passenger.email)

        assert response.status_code == status.HTTP_200_OK

    def test_pending_driver_logs_in_to_go_through_onboarding(self, api_client, decode_as_realtime):
        driver = make_driver()  # pending

        response = log_in(api_client, driver.email)

        assert response.status_code == status.HTTP_200_OK
        assert decode_as_realtime(response.json()["access"])["role"] == "driver"

    @pytest.mark.parametrize(
        ("make", "role"), [(make_dispatcher, "dispatcher"), (make_admin, "admin")]
    )
    def test_staff_roles_log_in_with_their_role(self, api_client, decode_as_realtime, make, role):
        user = make()

        response = log_in(api_client, user.email)

        assert decode_as_realtime(response.json()["access"])["role"] == role

    def test_stale_token_in_the_headers_does_not_block_the_login(self, api_client, passenger):
        api_client.credentials(HTTP_AUTHORIZATION="Bearer expired.or.garbage")

        response = log_in(api_client, passenger.email)

        assert response.status_code == status.HTTP_200_OK


@pytest.mark.django_db
class TestFailedLogin:
    @pytest.fixture
    def failures(self, api_client):
        """The responses to an unknown email, a wrong password and a deactivated user."""
        make_passenger(email="known@example.com")
        inactive = make_passenger(email="inactive@example.com")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        return {
            "unknown email": log_in(api_client, "nobody@example.com"),
            "wrong password": log_in(api_client, "known@example.com", "Wrong-pass-123"),
            "inactive": log_in(api_client, "inactive@example.com"),
        }

    def test_every_failure_is_invalid_credentials_with_a_bearer_challenge(self, failures):
        for response in failures.values():
            assert response.status_code == status.HTTP_401_UNAUTHORIZED
            assert response.json() == {
                "error": {
                    "code": "invalid_credentials",
                    "message": "The email or the password is incorrect.",
                }
            }
            assert response["WWW-Authenticate"] == 'Bearer realm="api"'

    def test_failures_cannot_be_told_apart(self, failures):
        unknown, wrong_password, inactive = failures.values()

        assert unknown.content == wrong_password.content == inactive.content
        assert unknown["WWW-Authenticate"] == wrong_password["WWW-Authenticate"]

    def test_unknown_email_still_costs_a_password_hash(self, api_client):
        # The same work as a wrong password, so the time does not tell them apart.
        with mock.patch.object(User, "set_password", autospec=True) as hash_password:
            log_in(api_client, "nobody@example.com")

        hash_password.assert_called_once()

    def test_account_without_a_usable_password_costs_a_hash_too(self, api_client):
        user = make_passenger()
        user.set_unusable_password()
        user.save(update_fields=["password"])

        with mock.patch.object(User, "set_password", autospec=True) as hash_password:
            response = log_in(api_client, user.email)

        assert response.json()["error"]["code"] == "invalid_credentials"
        hash_password.assert_called_once()

    def test_malformed_email_is_just_another_unknown_email(self, api_client):
        response = log_in(api_client, "not-an-email")

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "invalid_credentials"

    def test_failed_login_issues_no_token_and_records_no_login(self, api_client, passenger):
        response = log_in(api_client, passenger.email, "Wrong-pass-123")

        passenger.refresh_from_db()
        assert "access" not in response.json()
        assert passenger.last_login is None

    def test_deactivated_user_with_the_right_password_records_no_login(self, api_client, passenger):
        passenger.is_active = False
        passenger.save(update_fields=["is_active"])

        log_in(api_client, passenger.email)

        passenger.refresh_from_db()
        assert passenger.last_login is None


@pytest.mark.django_db
class TestMalformedLogin:
    """Errors about the shape of the request: they say nothing about any account."""

    @pytest.mark.parametrize("field", ["email", "password"])
    def test_missing_field_is_a_validation_error(self, api_client, field):
        body = {"email": "olena@example.com", "password": DEFAULT_PASSWORD}
        del body[field]

        response = api_client.post(LOGIN_URL, body, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["details"][field][0]["code"] == "required"

    @pytest.mark.parametrize("field", ["email", "password"])
    def test_blank_field_is_a_validation_error(self, api_client, field):
        body = {"email": "olena@example.com", "password": DEFAULT_PASSWORD, field: ""}

        response = api_client.post(LOGIN_URL, body, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["details"][field][0]["code"] == "blank"

    @pytest.mark.parametrize("field", ["email", "password"])
    def test_lone_surrogate_is_a_validation_error_not_a_500(self, api_client, field):
        body = {"email": "olena@example.com", "password": DEFAULT_PASSWORD, field: "x\ud800"}

        response = api_client.post(
            LOGIN_URL, json.dumps(body, ensure_ascii=True), content_type="application/json"
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["details"][field][0]["code"] == "invalid"

    def test_body_that_is_not_an_object_is_a_validation_error(self, api_client):
        response = api_client.post(LOGIN_URL, [], format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["code"] == "validation_error"

    def test_get_is_not_allowed(self, api_client):
        assert api_client.get(LOGIN_URL).status_code == status.HTTP_405_METHOD_NOT_ALLOWED


@pytest.mark.django_db
class TestEmailBackend:
    def test_no_password_authenticates_nobody(self, passenger):
        assert EmailBackend().authenticate(None, email=passenger.email) is None

    def test_async_login_follows_the_same_rules(self, passenger):
        backend = EmailBackend()

        user = async_to_sync(backend.aauthenticate)(
            None, email=passenger.email, password=DEFAULT_PASSWORD
        )
        nobody = async_to_sync(backend.aauthenticate)(
            None, email=passenger.email, password="Wrong-pass-123"
        )

        assert (user, nobody) == (passenger, None)
