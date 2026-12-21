"""Rate limits of the auth endpoints: guessing runs out, a forged header does not reset
the count, and parallel requests do not get past the limit. The cache is in-process
(LocMemCache) and empty in every test, except where a real Redis is needed to race."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.cache import cache
from django.test import RequestFactory
from django.urls import reverse
from redis import Redis
from rest_framework import status

from apps.accounts.throttles import IPRateThrottle, client_network, refused_for
from apps.accounts.tokens import RefreshToken
from config.settings import base as base_settings
from conftest import TEST_KEY_PREFIX, TEST_REDIS_URL
from factories import DEFAULT_PASSWORD, make_passenger

LOGIN_URL = reverse("accounts:login")
REFRESH_URL = reverse("accounts:token-refresh")
REGISTER_URL = reverse("accounts:register")
CHANGE_URL = reverse("accounts:password-change")
# More requests than the highest of the rates (whatever the period) lets through.
MORE_THAN_ANY_LIMIT = 1 + max(
    int(rate.split("/")[0])
    for rate in base_settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"].values()
)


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

        for _ in range(MORE_THAN_ANY_LIMIT):
            assert client.get(reverse("accounts:me")).status_code == status.HTTP_200_OK
        for _ in range(MORE_THAN_ANY_LIMIT):
            refresh = str(RefreshToken.for_user(passenger))
            response = api_client.post(
                reverse("accounts:logout"), {"refresh": refresh}, format="json"
            )
            assert response.status_code == status.HTTP_204_NO_CONTENT


@pytest.mark.django_db
class TestCountersDoNotLeakBetweenTests:
    # The same test twice: whichever runs second would be refused at once if the
    # cache were not cleared between tests (conftest.py). Either alone, in any order,
    # passes as well.
    @pytest.mark.parametrize("run", [1, 2])
    def test_each_test_starts_with_a_fresh_limit(self, api_client, run):
        assert log_in(api_client).status_code == status.HTTP_401_UNAUTHORIZED

        for attempt in range(10):
            response = log_in(api_client, email=f"user{attempt}@example.com")

        assert_throttled(response)  # and leaves the limit used up for the next one


# ---- The sliding window, with the time set rather than waited for

LIMIT = 10
MINUTE = 60
# The start of a window: the windows are aligned to the epoch.
WINDOW_START = 100 * MINUTE


def wait_for(*, previous, current, elapsed):
    return refused_for(
        previous=previous, current=current, elapsed=elapsed, duration=MINUTE, limit=LIMIT
    )


class TestRefusedFor:
    def test_requests_within_the_limit_go_on(self):
        assert wait_for(previous=0, current=LIMIT, elapsed=30) is None

    def test_previous_window_counts_by_the_share_of_it_still_inside(self):
        # Half of the previous minute lies in the last 60 s: 10 / 2 + 5 = 10.
        assert wait_for(previous=10, current=5, elapsed=30) is None
        assert wait_for(previous=10, current=6, elapsed=30) is not None

    def test_burst_at_the_edge_of_two_windows_does_not_double_the_limit(self):
        # 10 in the last second of one window: the next one is not a fresh start.
        assert wait_for(previous=10, current=1, elapsed=0.5) is not None

    @pytest.mark.parametrize(
        ("previous", "current", "elapsed"),
        [(0, 11, 20), (10, 6, 30), (10, 1, 0.5), (7, 11, 59), (3, 11, 1)],
        ids=["full-window", "previous-sliding-out", "edge-burst", "end-of-window", "long-wait"],
    )
    def test_wait_is_exactly_until_the_next_request_fits(self, previous, current, elapsed):
        wait = wait_for(previous=previous, current=current, elapsed=elapsed)
        counted = current - 1  # the refused request is not counted

        def next_request_fits(after):
            moment = elapsed + after
            if moment < MINUTE:
                return wait_for(previous=previous, current=counted + 1, elapsed=moment) is None
            # In the next window, where this one is the previous.
            return wait_for(previous=counted, current=1, elapsed=moment - MINUTE) is None

        assert next_request_fits(wait + 1e-6)
        assert not next_request_fits(wait - 1e-3)


class MinuteThrottle(IPRateThrottle):
    scope = "test"
    rate = f"{LIMIT}/min"


def ask(at, ip="203.0.113.1"):
    """One request to MinuteThrottle at the time ``at``: (let through, the throttle)."""
    throttle = MinuteThrottle()
    throttle.timer = lambda: at
    allowed = throttle.allow_request(RequestFactory().get("/", REMOTE_ADDR=ip), None)
    return allowed, throttle


class TestSlidingWindowThrottle:
    def test_refused_requests_do_not_count(self):
        for _ in range(LIMIT):
            ask(WINDOW_START)
        for _ in range(50):
            assert not ask(WINDOW_START + 10)[0]

        # 6 s into the next minute, 1 of the 10 has slid out: room for exactly one,
        # which there would not be if the 50 refused ones had counted.
        assert ask(WINDOW_START + MINUTE + 6)[0]
        assert not ask(WINDOW_START + MINUTE + 6)[0]

    def test_burst_at_the_edge_of_two_windows_is_still_limited(self):
        for _ in range(LIMIT):
            assert ask(WINDOW_START + MINUTE - 1)[0]

        assert not ask(WINDOW_START + MINUTE + 0.5)[0]

    def test_retry_after_is_when_the_next_request_gets_through(self):
        for _ in range(LIMIT):
            ask(WINDOW_START + 20)

        allowed, throttle = ask(WINDOW_START + 20)
        wait = throttle.wait()

        assert not allowed
        assert not ask(WINDOW_START + 20 + wait - 0.01)[0]
        assert ask(WINDOW_START + 20 + wait)[0]

    def test_rate_of_none_turns_the_limit_off_as_in_drf(self):
        class Unlimited(MinuteThrottle):
            rate = None

            def get_rate(self):
                return None  # what "scope": None in DEFAULT_THROTTLE_RATES gives

        throttle = Unlimited()

        assert all(
            throttle.allow_request(RequestFactory().get("/"), None) for _ in range(LIMIT + 1)
        )

    def test_other_clients_have_counters_of_their_own(self):
        for _ in range(LIMIT + 1):
            ask(WINDOW_START)

        assert ask(WINDOW_START, ip="203.0.113.2")[0]


class TestOnRealRedis:
    """What LocMemCache cannot show: requests in parallel, over the network."""

    @pytest.fixture(autouse=True)
    def _count_in_redis(self, redis_cache, monkeypatch):
        monkeypatch.setattr(MinuteThrottle, "cache", redis_cache)

    def test_parallel_requests_never_get_past_the_limit(self):
        # DRF's own throttle let 13 of 40 logins at once through a limit of 10.
        requests = 40
        start = threading.Barrier(requests)

        def attempt(_):
            throttle = MinuteThrottle()
            request = RequestFactory().get("/", REMOTE_ADDR="203.0.113.1")
            start.wait()  # all at once, not one after another
            return throttle.allow_request(request, None)

        with ThreadPoolExecutor(max_workers=requests) as pool:
            let_through = list(pool.map(attempt, range(requests)))

        assert let_through.count(True) == LIMIT

    def test_counters_expire_after_two_windows(self):
        ask(WINDOW_START)
        client = Redis.from_url(TEST_REDIS_URL)

        keys = list(client.scan_iter(f"{TEST_KEY_PREFIX}:*"))
        ttls = [client.ttl(key) for key in keys]
        client.close()

        # One counter, kept for this window and the next one, which still weighs it.
        assert len(keys) == 1
        assert 0 < ttls[0] <= 2 * MINUTE
