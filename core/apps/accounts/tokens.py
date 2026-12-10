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

import jwt
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt import authentication, tokens
from rest_framework_simplejwt.backends import TokenBackend
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.settings import api_settings

from .keys import key_id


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
        token.outstand()
        return token


def token_pair(user):
    """``{"access", "refresh"}`` for ``user``, with claims from their current state."""
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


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
