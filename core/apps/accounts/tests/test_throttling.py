"""Rate limits of the auth endpoints: guessing runs out, and a forged header does not
reset the count. The cache is in-process here (LocMemCache) and empty in every test."""

import pytest
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status

from apps.accounts.throttles import client_network
from apps.accounts.tokens import RefreshToken
from factories import DEFAULT_PASSWORD, make_passenger

LOGIN_URL = reverse("accounts:login")
REFRESH_URL = reverse("accounts:token-refresh")
REGISTER_URL = reverse("accounts:register")
CHANGE_URL = reverse("accounts:password-change")


def log_in(client, email="nobody@example.com", ip="203.0.113.1", **headers):
    body = {"email": email, "password": "Wrong-pass-123"}
    return client.post(LOGIN_URL, body, format="json", REMOTE_ADDR=ip, **headers)


def assert_throttled(response):
    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    error = response.json()["error"]
    assert error["code"] == "throttled"
    assert "details" not in error
    seconds = int(response["Retry-After"])
    assert seconds > 0
    assert f"{seconds} second" in error["message"]


@pytest.mark.parametrize(
    ("ident", "counted_as"),
    [
        ("203.0.113.1", "203.0.113.1"),
        ("2001:db8:1:2:3:4:5:6", "2001:db8:1:2::/64"),
        # Not an address (a misconfigured proxy): counted as it is, not an error.
        ("unknown", "unknown"),
    ],
)
def test_client_is_counted_by_ipv4_address_or_ipv6_block(ident, counted_as):
    assert client_network(ident) == counted_as


@pytest.mark.django_db
class TestLoginLimits:
    def test_eleventh_login_from_one_ip_in_a_minute_is_throttled(self, api_client):
        for attempt in range(10):
            # Each a different account, so only the IP limit counts.
            response = log_in(api_client, email=f"user{attempt}@example.com")
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        assert_throttled(log_in(api_client, email="user10@example.com"))

    def test_successful_logins_count_too(self, api_client, passenger):
        body = {"email": passenger.email, "password": DEFAULT_PASSWORD}
        for _ in range(10):
            api_client.post(LOGIN_URL, body, format="json")

        assert_throttled(api_client.post(LOGIN_URL, body, format="json"))

    def test_other_ips_are_not_held_back_by_one_that_is(self, api_client):
        for attempt in range(11):
            log_in(api_client, email=f"user{attempt}@example.com")

        response = log_in(api_client, ip="203.0.113.2")
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_one_email_guessed_from_many_ips_is_throttled(self, api_client):
        for attempt in range(20):
            response = log_in(api_client, email="victim@example.com", ip=f"198.51.100.{attempt}")
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        assert_throttled(log_in(api_client, email="victim@example.com", ip="198.51.100.99"))

    def test_case_and_spaces_of_the_email_do_not_make_a_new_counter(self, api_client):
        for attempt in range(20):
            email = "Victim@Example.com" if attempt % 2 else " victim@example.com "
            log_in(api_client, email=email, ip=f"198.51.100.{attempt}")

        assert_throttled(log_in(api_client, email="VICTIM@EXAMPLE.COM", ip="198.51.100.99"))

    # Padding longer than any real email: the login trims it before checking the
    # length, so the limit has to look at the trimmed email too.
    @pytest.mark.parametrize(
        "padding",
        [" " * 300, "\t" * 300, "　" * 300],
        ids=["spaces", "tabs", "ideographic-spaces"],
    )
    def test_email_padded_past_any_real_length_still_counts_for_its_account(
        self, api_client, padding
    ):
        for attempt in range(20):
            response = log_in(
                api_client, email=f"victim@example.com{padding}", ip=f"198.51.100.{attempt}"
            )
            # A password check, not a 400: the padding reaches the login itself.
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        assert_throttled(log_in(api_client, email="victim@example.com", ip="198.51.100.99"))

    def test_email_of_any_length_has_a_counter_of_its_own(self, api_client):
        long_email = f"{'x' * 300}@example.com"
        for attempt in range(20):
            log_in(api_client, email=long_email, ip=f"198.51.100.{attempt}")

        assert_throttled(log_in(api_client, email=long_email, ip="198.51.100.99"))

    def test_forged_first_forwarded_address_does_not_reset_the_count(self, api_client):
        # nginx appends the address it saw to whatever the client sent; only that
        # last one counts (NUM_PROXIES = 1), whatever the client puts before it.
        def forged(attempt):
            return log_in(
                api_client,
                email=f"user{attempt}@example.com",
                ip="172.18.0.5",  # nginx itself
                HTTP_X_FORWARDED_FOR=f"10.0.0.{attempt}, 203.0.113.7",
            )

        for attempt in range(10):
            assert forged(attempt).status_code == status.HTTP_401_UNAUTHORIZED

        assert_throttled(forged(10))

    def test_addresses_of_one_ipv6_block_share_a_counter(self, api_client):
        for attempt in range(10):
            log_in(api_client, email=f"user{attempt}@example.com", ip=f"2001:db8:1:2::{attempt}")

        assert_throttled(log_in(api_client, ip="2001:db8:1:2:ffff::1"))
        other_block = log_in(api_client, ip="2001:db8:1:3::1")
        assert other_block.status_code == status.HTTP_401_UNAUTHORIZED

    def test_cache_holds_no_email_address(self, api_client):
        log_in(api_client, email="victim@example.com")

        keys = cache._cache.keys()  # LocMemCache's own store
        assert keys
        assert not any("victim" in key for key in keys)

    def test_email_too_long_to_be_real_is_still_limited_by_ip(self, api_client):
        for attempt in range(10):
            log_in(api_client, email=f"{attempt}{'x' * 300}@example.com")

        assert_throttled(log_in(api_client, email="x" * 300))

    def test_body_without_an_email_is_still_limited_by_ip(self, api_client):
        for _ in range(10):
            api_client.post(LOGIN_URL, {}, format="json")

        assert_throttled(api_client.post(LOGIN_URL, {}, format="json"))


@pytest.mark.django_db
class TestOtherLimits:
    def test_sixth_registration_from_one_ip_in_an_hour_is_throttled(self, api_client):
        def register(attempt):
            body = {
                "email": f"new{attempt}@example.com",
                "password": DEFAULT_PASSWORD,
                "first_name": "Olena",
                "last_name": "Koval",
                "phone": "+380501234567",
            }
            return api_client.post(REGISTER_URL, body, format="json")

        for attempt in range(5):
            assert register(attempt).status_code == status.HTTP_201_CREATED

        assert_throttled(register(5))

    def test_thirty_first_refresh_from_one_ip_in_a_minute_is_throttled(self, api_client):
        for _ in range(30):
            response = api_client.post(REFRESH_URL, {"refresh": "garbage"}, format="json")
            assert response.status_code == status.HTTP_401_UNAUTHORIZED

        assert_throttled(api_client.post(REFRESH_URL, {"refresh": "garbage"}, format="json"))

    def test_sixth_password_change_of_a_user_in_an_hour_is_throttled(self, auth_client, passenger):
        client = auth_client(passenger)

        def guess(attempt):
            body = {"old_password": f"Guess-{attempt}-pass", "new_password": "Brand-new-pass-456"}
            return client.post(CHANGE_URL, body, format="json")

        for attempt in range(5):
            assert guess(attempt).status_code == status.HTTP_400_BAD_REQUEST

        assert_throttled(guess(5))

    def test_password_change_limit_is_per_user(self, auth_client, passenger):
        client = auth_client(passenger)
        body = {"old_password": "Guess-pass-1", "new_password": "Brand-new-pass-456"}
        for _ in range(6):
            client.post(CHANGE_URL, body, format="json")

        other = auth_client(make_passenger(email="other@example.com"))
        response = other.post(CHANGE_URL, body, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_logout_and_me_have_no_limits(self, auth_client, passenger, api_client):
        client = auth_client(passenger)
        for _ in range(40):
            assert client.get(reverse("accounts:me")).status_code == status.HTTP_200_OK
        refresh = str(RefreshToken.for_user(passenger))
        response = api_client.post(reverse("accounts:logout"), {"refresh": refresh}, format="json")
        assert response.status_code == status.HTTP_204_NO_CONTENT


@pytest.mark.django_db
class TestCountersDoNotLeakBetweenTests:
    # Run in this order: the first one uses the whole IP limit up, and the second
    # would be refused if the cache were not cleared between tests (conftest.py).
    def test_a_uses_the_whole_limit_up(self, api_client):
        for attempt in range(11):
            response = log_in(api_client, email=f"user{attempt}@example.com")

        assert_throttled(response)

    def test_b_starts_with_a_fresh_limit(self, api_client):
        assert log_in(api_client).status_code == status.HTTP_401_UNAUTHORIZED
