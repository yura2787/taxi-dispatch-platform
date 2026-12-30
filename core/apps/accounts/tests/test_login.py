"""Login, refresh and logout: the life of a pair of tokens."""

import json
import logging
from datetime import timedelta
from unittest import mock

import jwt
import pytest
from asgiref.sync import async_to_sync
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.urls import reverse
from rest_framework import status
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.accounts.backends import EmailBackend
from apps.accounts.models import Role, User
from apps.accounts.tokens import RefreshToken
from config.settings import base as base_settings
from factories import DEFAULT_PASSWORD, make_admin, make_dispatcher, make_driver, make_passenger

LOGIN_URL = reverse("accounts:login")
REFRESH_URL = reverse("accounts:token-refresh")
LOGOUT_URL = reverse("accounts:logout")


# The name that makes the longest tokens: as many characters as the form takes, each
# an emoji, which a token spells as two \uXXXX escapes.
LONGEST_NAME = {"first_name": "😀" * 150, "last_name": "😀" * 150}


def log_in(client, email, password=DEFAULT_PASSWORD):
    return client.post(LOGIN_URL, {"email": email, "password": password}, format="json")


def refresh_with(client, refresh):
    return client.post(REFRESH_URL, {"refresh": str(refresh)}, format="json")


def log_out(client, refresh):
    return client.post(LOGOUT_URL, {"refresh": str(refresh)}, format="json")


def assert_token_invalid(response):
    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {
        "error": {"code": "token_invalid", "message": "The token is invalid or expired."}
    }
    assert response["WWW-Authenticate"] == 'Bearer realm="api"'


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

    def test_email_too_long_for_any_account_is_just_another_unknown_email(
        self, api_client, email_too_long_in_lower_case
    ):
        response = log_in(api_client, email_too_long_in_lower_case)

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


@pytest.mark.django_db
class TestTokenRefresh:
    @pytest.fixture
    def refresh(self, api_client, passenger):
        """The refresh token of a real login of ``passenger``."""
        return log_in(api_client, passenger.email).json()["refresh"]

    def test_refresh_gives_a_new_pair(self, api_client, passenger, refresh, decode_as_realtime):
        response = refresh_with(api_client, refresh)

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert set(body) == {"access", "refresh"}
        assert body["refresh"] != refresh
        access = decode_as_realtime(body["access"])
        assert (access["token_type"], access["user_id"]) == ("access", passenger.pk)
        assert jwt.get_unverified_header(body["access"])["kid"] == settings.JWT_KEY_ID

    def test_user_with_the_longest_name_can_refresh(self, api_client):
        user = make_passenger(**LONGEST_NAME)
        refresh = log_in(api_client, user.email).json()["refresh"]

        response = refresh_with(api_client, refresh)

        assert response.status_code == status.HTTP_200_OK

    def test_used_refresh_token_works_only_once(self, api_client, refresh):
        refresh_with(api_client, refresh)

        assert_token_invalid(refresh_with(api_client, refresh))

    def test_used_refresh_token_is_blacklisted(self, api_client, refresh):
        refresh_with(api_client, refresh)

        jti = jwt.decode(refresh, options={"verify_signature": False})["jti"]
        assert BlacklistedToken.objects.filter(token__jti=jti).exists()

    def test_reuse_is_logged_with_the_ids_but_not_the_token(
        self, api_client, passenger, refresh, caplog
    ):
        refresh_with(api_client, refresh)

        with caplog.at_level(logging.WARNING, logger="apps.accounts.tokens"):
            refresh_with(api_client, refresh)

        jti = jwt.decode(refresh, options={"verify_signature": False})["jti"]
        assert f"jti={jti} user_id={passenger.pk}" in caplog.text
        assert refresh not in caplog.text

    def test_failed_issue_leaves_the_old_refresh_token_usable(self, api_client, passenger, refresh):
        issued = OutstandingToken.objects.filter(user=passenger).count()
        with (
            mock.patch("apps.accounts.tokens.token_pair", side_effect=RuntimeError),
            pytest.raises(RuntimeError),
        ):
            refresh_with(api_client, refresh)

        assert not BlacklistedToken.objects.exists()
        assert OutstandingToken.objects.filter(user=passenger).count() == issued
        assert refresh_with(api_client, refresh).status_code == status.HTTP_200_OK

    def test_new_refresh_token_works_in_turn(self, api_client, refresh):
        new_refresh = refresh_with(api_client, refresh).json()["refresh"]

        assert refresh_with(api_client, new_refresh).status_code == status.HTTP_200_OK

    def test_claims_come_from_the_user_as_they_are_now(
        self, api_client, passenger, refresh, decode_as_realtime
    ):
        # Changed in the database between the login and the refresh, as an admin would.
        User.objects.filter(pk=passenger.pk).update(role=Role.DRIVER, first_name="Oksana")

        body = refresh_with(api_client, refresh).json()

        for token in (body["access"], body["refresh"]):
            claims = decode_as_realtime(token)
            assert (claims["role"], claims["name"]) == ("driver", "Oksana Koval")

    def test_deactivated_user_cannot_refresh(self, api_client, passenger, refresh):
        passenger.is_active = False
        passenger.save(update_fields=["is_active"])

        assert_token_invalid(refresh_with(api_client, refresh))

    def test_deleted_user_is_token_invalid_not_500(self, api_client, passenger, refresh):
        passenger.delete()

        assert_token_invalid(refresh_with(api_client, refresh))

    def test_access_token_is_not_a_refresh_token(self, api_client, passenger):
        access = log_in(api_client, passenger.email).json()["access"]

        assert_token_invalid(refresh_with(api_client, access))

    def test_expired_refresh_token_is_refused(self, api_client, passenger):
        refresh = RefreshToken.for_user(passenger)
        refresh.set_exp(lifetime=timedelta(seconds=-1))

        assert_token_invalid(refresh_with(api_client, refresh))

    @pytest.mark.parametrize("garbage", ["garbage", "a.b.c", "x" * 8192])
    def test_garbage_is_token_invalid(self, api_client, garbage):
        assert_token_invalid(refresh_with(api_client, garbage))

    def test_refresh_token_signed_by_another_key_is_refused(self, api_client, refresh):
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        claims = jwt.decode(refresh, options={"verify_signature": False})
        forged = jwt.encode(claims, other_key, algorithm="RS256")

        assert_token_invalid(refresh_with(api_client, forged))

    @pytest.mark.parametrize("user_id", [None, "abc"])
    def test_refresh_token_without_a_numeric_user_id_is_token_invalid_not_500(
        self, api_client, passenger, user_id
    ):
        refresh = RefreshToken.for_user(passenger)
        if user_id is None:
            del refresh["user_id"]
        else:
            refresh["user_id"] = user_id

        assert_token_invalid(refresh_with(api_client, refresh))

    def test_get_is_not_allowed(self, api_client):
        assert api_client.get(REFRESH_URL).status_code == status.HTTP_405_METHOD_NOT_ALLOWED

    def test_missing_refresh_is_a_validation_error(self, api_client):
        response = api_client.post(REFRESH_URL, {}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["details"]["refresh"][0]["code"] == "required"

    def test_stale_access_token_in_the_headers_does_not_block_the_refresh(
        self, api_client, refresh
    ):
        api_client.credentials(HTTP_AUTHORIZATION="Bearer expired.or.garbage")

        assert refresh_with(api_client, refresh).status_code == status.HTTP_200_OK

    def test_of_two_simultaneous_refreshes_only_one_gets_a_pair(
        self, api_client, passenger, refresh
    ):
        first = refresh_with(api_client, refresh)
        issued = OutstandingToken.objects.filter(user=passenger).count()

        # The second request checked the blacklist before the first one wrote to it:
        # it gets past the check and meets the first one's row at the insert.
        with mock.patch.object(RefreshToken, "check_blacklist"):
            second = refresh_with(api_client, refresh)

        assert first.status_code == status.HTTP_200_OK
        assert_token_invalid(second)
        assert OutstandingToken.objects.filter(user=passenger).count() == issued
        assert BlacklistedToken.objects.filter(token__user=passenger).count() == 1


@pytest.mark.django_db
class TestLogout:
    @pytest.fixture
    def tokens(self, api_client, passenger):
        """The access and refresh tokens of a real login of ``passenger``."""
        return log_in(api_client, passenger.email).json()

    def test_logout_answers_no_content(self, api_client, tokens):
        response = log_out(api_client, tokens["refresh"])

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert response.content == b""

    def test_user_with_the_longest_name_can_log_out(self, api_client):
        user = make_passenger(**LONGEST_NAME)
        refresh = log_in(api_client, user.email).json()["refresh"]

        response = log_out(api_client, refresh)

        assert response.status_code == status.HTTP_204_NO_CONTENT

    def test_refresh_token_stops_working_after_logout(self, api_client, tokens):
        log_out(api_client, tokens["refresh"])

        assert_token_invalid(refresh_with(api_client, tokens["refresh"]))

    def test_second_logout_with_the_same_token_is_token_invalid(self, api_client, tokens):
        log_out(api_client, tokens["refresh"])

        assert_token_invalid(log_out(api_client, tokens["refresh"]))

    def test_second_logout_is_not_logged_as_a_stolen_token(self, api_client, tokens, caplog):
        log_out(api_client, tokens["refresh"])

        with caplog.at_level(logging.WARNING, logger="apps.accounts.tokens"):
            log_out(api_client, tokens["refresh"])

        assert "Reused" not in caplog.text

    def test_other_sessions_of_the_user_stay_logged_in(self, api_client, passenger, tokens):
        other = log_in(api_client, passenger.email).json()

        log_out(api_client, tokens["refresh"])

        assert refresh_with(api_client, other["refresh"]).status_code == status.HTTP_200_OK

    def test_no_access_token_is_needed_to_log_out(self, api_client, tokens):
        # A client whose access token has expired must still be able to log out.
        api_client.credentials(HTTP_AUTHORIZATION="Bearer expired.or.garbage")

        assert log_out(api_client, tokens["refresh"]).status_code == status.HTTP_204_NO_CONTENT

    @pytest.mark.parametrize("garbage", ["garbage", "a.b.c"])
    def test_garbage_is_token_invalid(self, api_client, garbage):
        assert_token_invalid(log_out(api_client, garbage))

    def test_deactivated_user_can_still_log_out(self, api_client, passenger, tokens):
        # Revoking a token is always safe; no reason to refuse it.
        passenger.is_active = False
        passenger.save(update_fields=["is_active"])

        assert log_out(api_client, tokens["refresh"]).status_code == status.HTTP_204_NO_CONTENT

    def test_token_of_a_deleted_user_can_still_be_revoked(self, api_client, passenger, tokens):
        passenger.delete()

        assert log_out(api_client, tokens["refresh"]).status_code == status.HTTP_204_NO_CONTENT

    def test_refresh_token_longer_than_any_real_one_is_a_validation_error(self, api_client):
        response = log_out(api_client, "x" * 8193)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["details"]["refresh"][0]["code"] == "max_length"

    def test_get_is_not_allowed(self, api_client):
        assert api_client.get(LOGOUT_URL).status_code == status.HTTP_405_METHOD_NOT_ALLOWED

    def test_access_token_cannot_log_out(self, api_client, tokens):
        assert_token_invalid(log_out(api_client, tokens["access"]))

    def test_expired_refresh_token_is_token_invalid(self, api_client, passenger):
        refresh = RefreshToken.for_user(passenger)
        refresh.set_exp(lifetime=timedelta(seconds=-1))

        assert_token_invalid(log_out(api_client, refresh))

    def test_of_two_simultaneous_logouts_one_succeeds(self, api_client, tokens):
        first = log_out(api_client, tokens["refresh"])

        # The second one checked the blacklist before the first one wrote to it.
        with mock.patch.object(RefreshToken, "check_blacklist"):
            second = log_out(api_client, tokens["refresh"])

        assert first.status_code == status.HTTP_204_NO_CONTENT
        assert_token_invalid(second)

    def test_missing_refresh_is_a_validation_error(self, api_client):
        response = api_client.post(LOGOUT_URL, {}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["details"]["refresh"][0]["code"] == "required"
