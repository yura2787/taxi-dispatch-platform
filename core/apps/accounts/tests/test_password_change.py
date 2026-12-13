"""Password change: the new password works, and every session has to log in again."""

import io
import logging
import threading
import time
from unittest import mock

import pytest
from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.db import connection, connections
from django.urls import reverse
from rest_framework import status
from rest_framework_simplejwt.exceptions import InvalidToken

from apps.accounts import services, tokens
from apps.accounts.models import User
from apps.accounts.tokens import RefreshToken, rotate_refresh
from config.settings import base as base_settings
from factories import DEFAULT_PASSWORD, make_passenger

CHANGE_URL = reverse("accounts:password-change")
LOGIN_URL = reverse("accounts:login")
REFRESH_URL = reverse("accounts:token-refresh")
NEW_PASSWORD = "Brand-new-pass-456"


def change(client, old=DEFAULT_PASSWORD, new=NEW_PASSWORD):
    return client.post(CHANGE_URL, {"old_password": old, "new_password": new}, format="json")


def log_in(client, email, password):
    return client.post(LOGIN_URL, {"email": email, "password": password}, format="json")


def refresh_with(client, refresh):
    return client.post(REFRESH_URL, {"refresh": str(refresh)}, format="json")


def error_codes(response, field):
    return [error["code"] for error in response.json()["error"]["details"][field]]


@pytest.mark.django_db
class TestPasswordChange:
    @pytest.fixture
    def client(self, auth_client, passenger):
        return auth_client(passenger)

    def test_change_answers_no_content(self, client):
        response = change(client)

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert response.content == b""

    def test_new_password_works_and_the_old_one_does_not(self, client, api_client, passenger):
        change(client)

        assert log_in(api_client, passenger.email, NEW_PASSWORD).status_code == status.HTTP_200_OK
        old = log_in(api_client, passenger.email, DEFAULT_PASSWORD)
        assert old.status_code == status.HTTP_401_UNAUTHORIZED

    def test_every_refresh_token_of_the_user_is_revoked(self, client, api_client, passenger):
        phone = log_in(api_client, passenger.email, DEFAULT_PASSWORD).json()["refresh"]
        laptop = log_in(api_client, passenger.email, DEFAULT_PASSWORD).json()["refresh"]

        change(client)

        for refresh in (phone, laptop):
            response = refresh_with(api_client, refresh)
            assert response.status_code == status.HTTP_401_UNAUTHORIZED
            assert response.json()["error"]["code"] == "token_invalid"

    def test_tokens_of_other_users_are_untouched(self, client, api_client):
        other = make_passenger(email="other@example.com")
        refresh = log_in(api_client, other.email, DEFAULT_PASSWORD).json()["refresh"]

        change(client)

        assert refresh_with(api_client, refresh).status_code == status.HTTP_200_OK

    def test_token_already_logged_out_does_not_get_in_the_way(self, client, api_client, passenger):
        refresh = log_in(api_client, passenger.email, DEFAULT_PASSWORD).json()["refresh"]
        api_client.post(reverse("accounts:logout"), {"refresh": refresh}, format="json")

        assert change(client).status_code == status.HTTP_204_NO_CONTENT

    def test_wrong_old_password_is_refused_and_nothing_changes(self, client, api_client, passenger):
        refresh = log_in(api_client, passenger.email, DEFAULT_PASSWORD).json()["refresh"]

        response = change(client, old="Not-my-password-1")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["error"]["code"] == "validation_error"
        assert error_codes(response, "old_password") == ["wrong_password"]
        passenger.refresh_from_db()
        assert passenger.check_password(DEFAULT_PASSWORD)
        assert refresh_with(api_client, refresh).status_code == status.HTTP_200_OK

    @pytest.mark.parametrize(
        ("new", "code"),
        [("short1", "password_too_short"), ("password123", "password_too_common"), ("", "blank")],
    )
    def test_weak_new_password_is_refused(self, client, passenger, new, code):
        response = change(client, new=new)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert code in error_codes(response, "new_password")
        passenger.refresh_from_db()
        assert passenger.check_password(DEFAULT_PASSWORD)

    def test_new_password_like_the_users_name_is_refused(self, auth_client):
        user = make_passenger(first_name="Oleksandra")

        response = change(auth_client(user), new="Oleksandra1")

        assert "password_too_similar" in error_codes(response, "new_password")

    def test_new_password_equal_to_the_old_one_is_refused(self, client):
        response = change(client, new=DEFAULT_PASSWORD)

        assert error_codes(response, "new_password") == ["same_password"]

    def test_change_is_logged_without_the_passwords(self, client, passenger, caplog):
        RefreshToken.for_user(passenger)  # a second session, besides the client's own

        with caplog.at_level(logging.INFO, logger="apps.accounts.services"):
            change(client)

        assert f"user_id={passenger.pk} revoked_tokens=2" in caplog.text
        assert DEFAULT_PASSWORD not in caplog.text
        assert NEW_PASSWORD not in caplog.text

    def test_spaces_in_passwords_are_kept(self, client, api_client, passenger):
        change(client, new=f" {NEW_PASSWORD} ")

        response = log_in(api_client, passenger.email, f" {NEW_PASSWORD} ")
        assert response.status_code == status.HTTP_200_OK

    def test_missing_fields_are_required(self, client):
        response = client.post(CHANGE_URL, {}, format="json")

        details = response.json()["error"]["details"]
        assert [details[field][0]["code"] for field in ("old_password", "new_password")] == [
            "required",
            "required",
        ]

    def test_password_too_long_to_hash_is_refused(self, client):
        response = change(client, new="x" * 129)

        assert error_codes(response, "new_password") == ["max_length"]

    def test_failed_revocation_keeps_the_old_password(self, client, passenger):
        with (
            mock.patch.object(
                services.BlacklistedToken.objects, "bulk_create", side_effect=RuntimeError
            ),
            pytest.raises(RuntimeError),
        ):
            change(client)

        passenger.refresh_from_db()
        assert passenger.check_password(DEFAULT_PASSWORD)

    def test_without_a_token_is_not_authenticated(self, api_client):
        response = change(api_client)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "not_authenticated"

    def test_refresh_token_cannot_change_the_password(self, api_client, passenger):
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(passenger)}")

        assert change(api_client).status_code == status.HTTP_401_UNAUTHORIZED

    def test_get_is_not_allowed(self, client):
        assert client.get(CHANGE_URL).status_code == status.HTTP_405_METHOD_NOT_ALLOWED


@pytest.mark.django_db
class TestEveryWayOfSettingAPassword:
    """Not only the API: a password set or turned off anywhere ends every session, and
    nothing but such a change does."""

    @pytest.fixture
    def session(self, passenger):
        """A refresh token of ``passenger``, as one of their logged-in devices holds it."""
        return RefreshToken.for_user(passenger)

    def assert_ended(self, api_client, session):
        response = refresh_with(api_client, session)
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "token_invalid"

    def assert_alive(self, api_client, session):
        assert refresh_with(api_client, session).status_code == status.HTTP_200_OK

    def test_new_password_set_in_the_admin_ends_the_sessions(
        self, admin_client, api_client, passenger, session
    ):
        url = reverse("admin:auth_user_password_change", args=[passenger.pk])

        response = admin_client.post(
            url, {"usable_password": "true", "password1": NEW_PASSWORD, "password2": NEW_PASSWORD}
        )

        # Back to the user's page: the admin saved it (a failure stays on this page).
        assert response["Location"] == reverse("admin:accounts_user_change", args=[passenger.pk])
        self.assert_ended(api_client, session)
        assert log_in(api_client, passenger.email, NEW_PASSWORD).status_code == status.HTTP_200_OK

    def test_password_login_turned_off_in_the_admin_ends_the_sessions(
        self, admin_client, api_client, passenger, session
    ):
        # What an admin does with a compromised account.
        url = reverse("admin:auth_user_password_change", args=[passenger.pk])

        # The admin acts only on its "Disable password-based authentication" button.
        response = admin_client.post(url, {"usable_password": "false", "unset-password": "1"})

        assert response["Location"] == reverse("admin:accounts_user_change", args=[passenger.pk])
        passenger.refresh_from_db()
        assert not passenger.has_usable_password()
        self.assert_ended(api_client, session)

    def test_changepassword_command_ends_the_sessions(self, api_client, passenger, session):
        with mock.patch(
            "django.contrib.auth.management.commands.changepassword.getpass.getpass",
            return_value=NEW_PASSWORD,
        ):
            call_command("changepassword", passenger.email, stdout=io.StringIO())

        self.assert_ended(api_client, session)

    def test_failed_revocation_leaves_the_password_and_the_sessions_as_they_were(
        self, api_client, passenger, session
    ):
        passenger.set_password(NEW_PASSWORD)
        with (
            mock.patch.object(
                services.BlacklistedToken.objects, "bulk_create", side_effect=RuntimeError
            ),
            pytest.raises(RuntimeError),
        ):
            passenger.save()

        passenger.refresh_from_db()
        assert passenger.check_password(DEFAULT_PASSWORD)
        self.assert_alive(api_client, session)

    def test_rehash_by_a_newer_hasher_at_login_keeps_the_sessions(
        self, settings, api_client, passenger, session
    ):
        # The same password, only stored better: not a change, so no one is logged out.
        settings.PASSWORD_HASHERS = base_settings.PASSWORD_HASHERS
        passenger.password = make_password(DEFAULT_PASSWORD, hasher="pbkdf2_sha256")
        passenger.save(update_fields=["password"])

        assert log_in(api_client, passenger.email, DEFAULT_PASSWORD).status_code == 200

        passenger.refresh_from_db()
        assert passenger.password.startswith("argon2")  # the rehash did happen
        self.assert_alive(api_client, session)

    def test_saving_other_fields_keeps_the_sessions(self, api_client, passenger, session):
        passenger.first_name = "Oksana"
        passenger.save()

        self.assert_alive(api_client, session)

    def test_password_left_out_of_the_save_keeps_the_sessions(self, api_client, passenger, session):
        passenger.set_password(NEW_PASSWORD)
        passenger.save(update_fields=["first_name"])

        passenger.refresh_from_db()
        assert passenger.check_password(DEFAULT_PASSWORD)  # not saved, so not changed
        self.assert_alive(api_client, session)

    def test_turned_off_password_ends_the_sessions_only_once(self, api_client, passenger):
        passenger.set_unusable_password()
        passenger.save()
        later = RefreshToken.for_user(passenger)  # e.g. a session an admin made since

        passenger.first_name = "Oksana"
        passenger.save()

        self.assert_alive(api_client, later)

    def test_new_user_revokes_nothing(self, caplog):
        with caplog.at_level(logging.INFO, logger="apps.accounts.services"):
            make_passenger(email="new@example.com")

        assert "Password changed" not in caplog.text


def wait_until_blocked_or_done(thread, timeout=5):
    """Returns once ``thread`` waits for a lock in Postgres, or has finished."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not thread.is_alive():
            return
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )
            if cursor.fetchone()[0]:
                return
        time.sleep(0.01)
    pytest.fail("The password change neither waited for a lock nor finished.")


def in_thread(target, outcome, name):
    """``target`` in a thread of its own, so on a connection of its own, as in
    another worker; its result or exception lands in ``outcome[name]``."""

    def run():
        try:
            outcome[name] = target()
        except Exception as exc:  # noqa: BLE001 - reported by the test, not lost
            outcome[name] = exc
        finally:
            connections.close_all()  # this thread's connections only

    thread = threading.Thread(target=run, name=name)
    thread.start()
    return thread


@pytest.mark.django_db(transaction=True)
def test_refresh_in_flight_during_a_password_change_does_not_outlive_it(passenger):
    # The race: a refresh has issued a new pair but not committed it when the password
    # changes. Unless the change waits for that commit (the refresh locks the user's
    # row), it does not see the new token, which then outlives the new password.
    old_refresh = str(RefreshToken.for_user(passenger))
    issued, release = threading.Event(), threading.Event()
    real_token_pair = tokens.token_pair

    def token_pair_then_pause(user):
        pair = real_token_pair(user)
        issued.set()
        release.wait(timeout=10)  # the refresh's transaction stays open meanwhile
        return pair

    def change():
        services.change_password(User.objects.get(pk=passenger.pk), NEW_PASSWORD)

    outcome = {}
    with mock.patch.object(tokens, "token_pair", token_pair_then_pause):
        refreshing = in_thread(lambda: rotate_refresh(old_refresh), outcome, "refresh")
        assert issued.wait(timeout=10), "the refresh never issued its pair"
        changing = in_thread(change, outcome, "change")
        wait_until_blocked_or_done(changing)
        release.set()
        refreshing.join(timeout=10)
        changing.join(timeout=10)

    assert not refreshing.is_alive() and not changing.is_alive()
    assert outcome["change"] is None
    new_refresh = outcome["refresh"]["refresh"]  # the refresh itself went through
    with pytest.raises(InvalidToken):
        rotate_refresh(new_refresh)
