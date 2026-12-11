"""Rate limits of the auth endpoints, counted in the shared Redis cache.

Each view names its own; there are no global limits. The rates are in
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]. Over the limit: 429 throttled with
Retry-After.
"""

import ipaddress

from django.utils.crypto import salted_hmac
from rest_framework.throttling import SimpleRateThrottle, UserRateThrottle

# Longer than any email the login accepts: not worth hashing, the IP limit holds.
MAX_EMAIL_LENGTH = 254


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


class IPRateThrottle(SimpleRateThrottle):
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


class LoginEmailThrottle(SimpleRateThrottle):
    """Counts by the email being logged into, from any IP: a guess spread over many
    addresses still runs out. Softer than the IP limit, so a stranger cannot lock the
    owner out of their account for long."""

    scope = "login_email"

    def get_cache_key(self, request, view):
        email = request.data.get("email") if hasattr(request.data, "get") else None
        if not isinstance(email, str) or not email.strip() or len(email) > MAX_EMAIL_LENGTH:
            return None  # nothing to count by; the IP limit still applies
        # Case and spaces do not make another account (the manager normalizes them
        # the same way), so not another counter either.
        normalized = email.strip().lower().encode("utf-8", "surrogatepass")
        # An HMAC with SECRET_KEY, not a bare hash: the cache holds no email address,
        # and a dump of it cannot be checked against a list of known ones.
        ident = salted_hmac(self.scope, normalized, algorithm="sha256").hexdigest()
        return self.cache_format % {"scope": self.scope, "ident": ident}


class PasswordChangeThrottle(UserRateThrottle):
    """Counts by the user: someone with a stolen access token guessing the current
    password gets a few tries an hour, whatever their IP."""

    scope = "password_change"
