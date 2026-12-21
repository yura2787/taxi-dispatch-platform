"""JWTs: RS256 with the key's ``kid`` in the header and the role in the claims.

The contract with every reader of the access token (realtime, ТЗ 12):

    header  {"alg": "RS256", "typ": "JWT", "kid": "<RFC 7638 thumbprint>"}
    claims  token_type, exp, iat, jti, user_id (int), role, name, iss, aud

A reader must:
- decode with a fixed ``algorithms=["RS256"]``, never the algorithm from the header
  (otherwise a token "signed" with HS256 and the public key as the secret passes);
- require and check every claim above (PyJWT: ``options={"require": [...]}``, as
  it requires none by default), with ``iss`` = "rideflow-core", ``aud`` = "rideflow"
  and a few seconds of leeway for clocks that drift apart;
- accept only ``token_type`` = "access" (a refresh token is not a pass);
- pick the public key by ``kid`` from keys it already has, refuse an unknown kid,
  and never fetch a key named by the token (``jku``, ``x5u``, ``jwk`` headers).

An access token cannot be revoked: a deactivated user or a changed role keeps the
old one for up to its 15 minutes. Neither keys nor tokens are ever written to logs.
"""

import logging

import jwt
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt import authentication, tokens
from rest_framework_simplejwt.backends import TokenBackend
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.utils import datetime_from_epoch

from .keys import key_id

logger = logging.getLogger(__name__)


class ReusedToken(TokenError):
    """A refresh token that was already used: rotated, raced or logged out.

    ``claims`` are those of the token, its signature already checked.
    """

    def __init__(self, message, claims):
        super().__init__(message)
        self.claims = claims


class KidTokenBackend(TokenBackend):
    """simplejwt's backend that also names the signing key in the header."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # From the key tokens are checked with, so the two can never disagree.
        self.kid = key_id(self.verifying_key)

    def encode(self, payload):
        jwt_payload = payload.copy()
        if self.audience is not None:
            jwt_payload["aud"] = self.audience
        if self.issuer is not None:
            jwt_payload["iss"] = self.issuer
        return jwt.encode(
            jwt_payload,
            self.prepared_signing_key,
            algorithm=self.algorithm,
            headers={"kid": self.kid},
            json_encoder=self.json_encoder,
        )


# Built from the same settings as simplejwt's own backend in rest_framework_simplejwt.state,
# once at import: override_settings(SIMPLE_JWT=...) does not reach it.
token_backend = KidTokenBackend(
    api_settings.ALGORITHM,
    api_settings.SIGNING_KEY,
    api_settings.VERIFYING_KEY,
    api_settings.AUDIENCE,
    api_settings.ISSUER,
    api_settings.JWK_URL,
    api_settings.LEEWAY,
    api_settings.JSON_ENCODER,
)


class AccessToken(tokens.AccessToken):
    def get_token_backend(self):
        return token_backend


class RefreshToken(tokens.RefreshToken):
    access_token_class = AccessToken

    def check_blacklist(self):
        # simplejwt's own check, with its own error: a reused refresh token can be
        # someone else's stolen copy, so it is worth telling apart in the log. Runs
        # after the signature check, so jti and user_id are genuine.
        jti = self.payload[api_settings.JTI_CLAIM]
        if BlacklistedToken.objects.filter(token__jti=jti).exists():
            raise ReusedToken("Token is blacklisted", self.payload)

    def get_token_backend(self):
        return token_backend

    @classmethod
    def for_user(cls, user):
        """A refresh token for ``user``; its access tokens inherit ``role`` and ``name``.

        Only what a reader needs to act without the database. Not the email, the
        phone, is_staff or the driver's approval status: those change, and a change
        must take effect without logging in again.
        """
        # Token.for_user, not the blacklist mixin's: that one records the token in
        # OutstandingToken before our claims are in, and the row would hold a token
        # that was never issued.
        token = tokens.Token.for_user.__func__(cls, user)
        # simplejwt writes the id as a string; the contract says a number.
        token[api_settings.USER_ID_CLAIM] = user.pk
        token["role"] = user.role
        token["name"] = user.full_name
        # Recorded with the user at hand: outstand() would look them up again by id.
        OutstandingToken.objects.create(
            user=user,
            jti=token[api_settings.JTI_CLAIM],
            token=str(token),
            created_at=token.current_time,
            expires_at=datetime_from_epoch(token["exp"]),
        )
        return token


def token_pair(user):
    """``{"access", "refresh"}`` for ``user``, with claims from their current state."""
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def rotate_refresh(raw_refresh):
    """A new pair for a refresh token, which is blacklisted: each one works once.

    Not simplejwt's refresh serializer, which copies role and name from the old token
    (a role changed by an admin would live on for 7 days), fails with a 500 for a
    deleted user and lets two simultaneous refreshes with one token both succeed.
    Raises InvalidToken (401 token_invalid) for anything but a live refresh token of
    an active user.
    """
    # A refresh token used again may be a stolen copy: worth a line in the log.
    refresh = _parse_refresh(raw_refresh, log_reuse=True)

    with transaction.atomic():
        # Locks the user's row, as the UPDATE of a new password does (User.save): a
        # change made while this runs either sees the new token and revokes it, or
        # makes this wait and fail.
        user = _active_user(refresh.get(api_settings.USER_ID_CLAIM))
        if user is None:
            raise InvalidToken("The user of the token is deleted or deactivated.")
        _blacklist_once(refresh, log_reuse=True)
        # Claims from the user as they are now, not copied from the old token. If
        # this fails, the blacklisting above is rolled back with it.
        return token_pair(user)


def revoke_refresh(raw_refresh):
    """Blacklists a refresh token: the logout. Raises InvalidToken for anything but a
    live refresh token, the already revoked included.

    The access token is not revoked: realtime does not ask the database, so it stays
    valid until its exp, at most 15 minutes.
    """
    # A second logout with one token is a client retrying, not worth a warning.
    refresh = _parse_refresh(raw_refresh, log_reuse=False)
    # The outstanding row and the blacklist row together, or neither.
    with transaction.atomic():
        _blacklist_once(refresh, log_reuse=False)


def _parse_refresh(raw_refresh, *, log_reuse):
    try:
        # Checks the signature, exp, iss, aud, the type and the blacklist.
        return RefreshToken(raw_refresh)
    except ReusedToken as exc:
        if log_reuse:
            _log_reuse(exc.claims)
        raise InvalidToken(str(exc)) from exc
    except TokenError as exc:
        raise InvalidToken(str(exc)) from exc


def _blacklist_once(refresh, *, log_reuse):
    """Blacklists ``refresh`` inside the caller's transaction, or raises InvalidToken
    if a simultaneous request has just done it."""
    outstanding, _ = refresh.outstand()
    try:
        with transaction.atomic():
            # create, not get_or_create: of two requests that both got past the
            # blacklist check, the second one breaks the unique token_id here.
            BlacklistedToken.objects.create(token=outstanding)
    except IntegrityError as exc:
        if log_reuse:
            _log_reuse(refresh.payload)
        raise InvalidToken("Token is blacklisted") from exc


def _active_user(user_id):
    # Locks the row (select_for_update), so it must be called inside an atomic block.
    # The claim is signed by us, so a bad one is a bug, but still a 401, not a 500.
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return None
    users = get_user_model()._default_manager.select_for_update()
    return users.filter(pk=user_id, is_active=True).first()


def _log_reuse(claims):
    # Claims of a token whose signature was checked; its ids, never the token itself.
    logger.warning(
        "Reused refresh token: jti=%s user_id=%s",
        claims.get(api_settings.JTI_CLAIM),
        claims.get(api_settings.USER_ID_CLAIM),
    )


class JWTAuthentication(authentication.JWTAuthentication):
    """simplejwt's authentication where every failure is an invalid token.

    simplejwt answers a malformed header, a deleted user or an inactive one with a
    plain AuthenticationFailed, which the API reserves for a failed login. To the
    client they are all the same: this token does not let you in.
    """

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except InvalidToken:
            raise
        except AuthenticationFailed as exc:
            raise InvalidToken(exc.detail) from exc
