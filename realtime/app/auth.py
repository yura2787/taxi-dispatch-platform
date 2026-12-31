"""Authentication of WebSocket clients: a token in, a Principal out.

The handshake that carries the token does not depend on its kind; there are two checks
behind one interface. DevAuthenticator takes unsigned dev tokens, only with DEV_AUTH=1.
JwtAuthenticator takes the access tokens that Django signs, with or without DEV_AUTH.
get_authenticator() gives the check that chooses between them by the token.

No error text here may contain a token or a part of one: the texts go to the log.
"""

import logging
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from app import config

logger = logging.getLogger(__name__)


class Role(StrEnum):
    DRIVER = "driver"
    PASSENGER = "passenger"
    DISPATCHER = "dispatcher"
    ADMIN = "admin"


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: int
    role: Role
    # When the token stops being accepted, the leeway included. None: a dev token, which
    # never expires.
    expires_at_ms: int | None = None


class AuthError(Exception):
    """The token is invalid, or tokens of this kind are not accepted."""


class TokenExpired(AuthError):
    """An access token of ours that is wrong only in that its time is over: the client
    needs a fresh one, not a new login."""


class Authenticator(Protocol):
    def authenticate(self, token: str) -> Principal: ...


# dev:<role>:<user_id>, e.g. dev:driver:42. [0-9], not \d: \d also matches other
# scripts' digits ("٤٢"), which int() would happily accept. No leading zeros, so one
# user has exactly one token; at most 18 digits, so the id fits a 64-bit integer.
_DEV_TOKEN = re.compile(rf"dev:({'|'.join(Role)}):([1-9][0-9]{{0,17}})")


class DevAuthenticator:
    """Accepts unsigned dev tokens: whoever has the format can be any user.

    Works only while DEV_AUTH is on. The flag is read on every call, not once at
    import, so turning it off takes effect without rebuilding the authenticator.
    """

    def authenticate(self, token: str) -> Principal:
        if not config.DEV_AUTH:
            raise AuthError("dev authentication is disabled")
        # fullmatch, not match with "$": "$" also matches before a trailing newline.
        match = _DEV_TOKEN.fullmatch(token)
        if match is None:
            raise AuthError("malformed dev token")
        role, user_id = match.groups()
        return Principal(user_id=int(user_id), role=Role(role))


# Every claim of an access token (the contract is in core/apps/accounts/tokens.py). PyJWT
# requires none by default: a token without exp would be valid forever.
_REQUIRED_CLAIMS = ("token_type", "exp", "iat", "jti", "user_id", "role", "name", "iss", "aud")


class JwtAuthenticator:
    """Accepts the RS256 access tokens that Django signs.

    `keys` are the public keys by kid (app.keys.load_public_keys). The check is
    synchronous, on the event loop: it takes well under 0.1 ms for an ordinary token and
    about 0.3 ms for the longest one (measured), not worth handing over to a thread.
    """

    def __init__(self, keys: Mapping[str, RSAPublicKey]):
        self._keys = keys

    def authenticate(self, token: str) -> Principal:
        try:
            claims = jwt.decode(
                token,
                self._key_for(token),
                # Fixed, never the alg of the header: otherwise a token "signed" with
                # HS256 and the public key as the secret would pass.
                algorithms=["RS256"],
                issuer=config.JWT_ISSUER,
                audience=config.JWT_AUDIENCE,
                leeway=config.JWT_LEEWAY_S,
                # The expiry is checked last, by _principal: PyJWT checks it before iss
                # and aud, and would report a token that is no good at all as expired.
                options={"require": list(_REQUIRED_CLAIMS), "verify_exp": False},
            )
        except jwt.InvalidTokenError as exc:
            raise AuthError(str(exc)) from None
        return _principal(claims)

    def _key_for(self, token: str) -> RSAPublicKey:
        """The key the token names. Only the kid of the header is used, to choose among
        the keys loaded at startup: a key named by an address in the header (jku, x5u)
        or put into it (jwk) would be the attacker's own."""
        try:
            kid = jwt.get_unverified_header(token).get("kid")
        except (jwt.InvalidTokenError, UnicodeEncodeError):
            # Own text: PyJWT's quotes the header. UnicodeEncodeError: a lone surrogate.
            raise AuthError("malformed token header") from None
        key = self._keys.get(kid) if kid is not None else None
        if key is None:
            raise AuthError("no known kid in the token header")
        return key


def _principal(claims: dict) -> Principal:
    """What PyJWT does not check: the kind of token, the types of our own claims and, once
    all the rest is right, the expiry."""
    if claims["token_type"] != "access":
        raise AuthError("not an access token")
    user_id = _positive_int64(claims, "user_id")
    exp = _positive_int64(claims, "exp")
    role = claims["role"]
    if not isinstance(role, str) or role not in Role:
        raise AuthError("unknown role in the role claim")
    expires_at_ms = (exp + config.JWT_LEEWAY_S) * 1000
    if expires_at_ms <= time.time() * 1000:
        raise TokenExpired("the token has expired")
    return Principal(user_id=user_id, role=Role(role), expires_at_ms=expires_at_ms)


def _positive_int64(claims: dict, name: str) -> int:
    """The claim, if it fits a 64-bit id or time: JSON puts no limit on an integer, and
    one too large for a float would fail later, when the deadline is computed."""
    value = claims[name]
    # type(), not isinstance: True is an int too.
    if type(value) is not int or not 0 < value < 2**63:
        raise AuthError(f"the {name} claim is not a positive 64-bit integer")
    return value


# The check of Django's tokens. None until startup: the keys are not read at import. Kept
# in the module, not in app.state, as the handshake does not depend on the app.
_jwt_authenticator: Authenticator | None = None


def set_jwt_authenticator(authenticator: Authenticator | None) -> None:
    """Called at startup with the check built on the loaded keys, with None at shutdown."""
    global _jwt_authenticator
    _jwt_authenticator = authenticator


class _AnyTokenAuthenticator:
    """Dev tokens to DevAuthenticator while DEV_AUTH is on, everything else to the check
    of Django's tokens. They cannot be mixed up: a JWT has no colon."""

    def authenticate(self, token: str) -> Principal:
        if config.DEV_AUTH and token.startswith("dev:"):
            return DevAuthenticator().authenticate(token)
        if _jwt_authenticator is None:
            raise AuthError("the check of access tokens is not set up")
        return _jwt_authenticator.authenticate(token)


def get_authenticator() -> Authenticator:
    return _AnyTokenAuthenticator()


def warn_if_dev_auth() -> None:
    """Call once at startup: dev tokens must never go unnoticed in the logs."""
    if config.DEV_AUTH:
        logger.warning("DEV_AUTH is on: unsigned dev tokens are accepted, anyone can be anyone")
