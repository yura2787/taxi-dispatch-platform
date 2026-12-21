"""Rate limits of the auth endpoints, counted in the shared Redis cache.

Each view names its own; there are no global limits. The rates are in
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]. Over the limit: 429 throttled with
Retry-After.
"""

import ipaddress

from django.utils.crypto import salted_hmac
from rest_framework.throttling import SimpleRateThrottle, UserRateThrottle

from .managers import UserManager


def refused_for(*, previous, current, elapsed, duration, limit):
    """How many seconds a client must wait, or None if this request may go on.

    A sliding window counter: ``current`` requests (this one included) in the fixed
    window that began ``elapsed`` seconds ago, plus the ``previous`` window's count
    weighted by the share of it still inside the last ``duration`` seconds. A burst
    at the edge of two windows cannot double the limit, as it could with fixed
    windows alone, and a client costs two counters, not a list of timestamps.

    The wait is until the next request would be let through, assuming the refused
    one is not counted (see SlidingWindowMixin) and nothing else arrives meanwhile.
    """
    if previous * (1 - elapsed / duration) + current <= limit:
        return None
    counted = current - 1  # this request is refused, so it will not count
    if counted < limit:
        # Still in this window, once enough of the previous one has slid out:
        # previous * (1 - (elapsed + wait) / duration) + counted + 1 <= limit.
        # (previous > 0 here: otherwise this request would have been let through.)
        wait = duration * (1 - (limit - counted - 1) / previous) - elapsed
        if elapsed + wait < duration:
            return wait
    # In the next window, where this one is the previous: counted * (1 - s / duration)
    # + 1 <= limit, s seconds after it begins.
    into_next = max(0.0, duration * (1 - (limit - 1) / counted)) if counted else 0.0
    return duration - elapsed + into_next


class SlidingWindowMixin:
    """DRF's rate limits, counted atomically and in a sliding window (refused_for).

    DRF's own SimpleRateThrottle reads the list of past requests and writes it back
    later: parallel requests all read the same list, and a burst gets well past the
    limit (13 of 40 logins at once got through a limit of 10). Here each request takes
    a number from an atomic counter (INCR in Redis), so no more than the limit can.

    As in DRF, only the requests let through are counted: a client that stops is free
    again when its requests slide out of the window, however many were refused.
    """

    def allow_request(self, request, view):
        if self.rate is None:
            return True
        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return True

        window, elapsed = divmod(self.timer(), self.duration)
        current_key = f"{self.key}:{int(window)}"
        # Kept for two windows: the next one still weighs it. Never expires between
        # add() and incr(), which raises for a missing key (Redis does not evict here).
        self.cache.add(current_key, 0, timeout=2 * self.duration)
        current = self.cache.incr(current_key)
        previous = self.cache.get(f"{self.key}:{int(window) - 1}", 0)

        self._wait = refused_for(
            previous=previous,
            current=current,
            elapsed=elapsed,
            duration=self.duration,
            limit=self.num_requests,
        )
        if self._wait is None:
            return True
        self.cache.decr(current_key)
        return False

    def wait(self):
        return self._wait


def client_network(ident):
    """An IPv4 address as it is; an IPv6 one as its /64, the block one customer
    usually gets: counting each of its addresses apart would give them countless
    counters."""
    try:
        address = ipaddress.ip_address(ident)
    except ValueError:
        return ident
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return ident


class IPRateThrottle(SlidingWindowMixin, SimpleRateThrottle):
    """Counts by the client's IP: the last address in X-Forwarded-For, the one nginx
    appended (NUM_PROXIES = 1), so a client cannot reset it with a header of its own.
    That holds only while nginx is the one way in: Django's port is not public."""

    def get_cache_key(self, request, view):
        ident = client_network(self.get_ident(request))
        return self.cache_format % {"scope": self.scope, "ident": ident}


class LoginThrottle(IPRateThrottle):
    scope = "login"


class RegisterThrottle(IPRateThrottle):
    scope = "register"


class TokenRefreshThrottle(IPRateThrottle):
    scope = "token_refresh"


class LoginEmailThrottle(SlidingWindowMixin, SimpleRateThrottle):
    """Counts by the email being logged into, from any IP: a guess spread over many
    addresses still runs out. Softer than the IP limit, so a stranger cannot lock the
    owner out of their account for long."""

    scope = "login_email"

    def get_cache_key(self, request, view):
        email = request.data.get("email") if hasattr(request.data, "get") else None
        if not isinstance(email, str):
            # Not text, so no account's email: the login finds nobody by it, and
            # the IP limit still applies.
            return None
        # Counted by exactly what the login looks the account up by. Every check
        # is made on that normalised value, never on the raw one: an email padded
        # with spaces or typed in capitals is the same account, so the same counter.
        normalized = UserManager.normalize_email(email)
        if not normalized:
            return None  # a blank email is a 400 before any password is checked
        # An HMAC with SECRET_KEY, not a bare hash: the cache holds no email address,
        # and a dump of it cannot be checked against a list of known ones. Any length
        # is hashed: one skipped for being long would be a way round the limit.
        ident = salted_hmac(
            self.scope, normalized.encode("utf-8", "surrogatepass"), algorithm="sha256"
        ).hexdigest()
        return self.cache_format % {"scope": self.scope, "ident": ident}


class PasswordChangeThrottle(SlidingWindowMixin, UserRateThrottle):
    """Counts by the user: someone with a stolen access token guessing the current
    password gets a few tries an hour, whatever their IP."""

    scope = "password_change"
