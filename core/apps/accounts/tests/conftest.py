"""Fixtures of the accounts tests: reading tokens the way realtime will."""

import jwt
import pytest
from django.conf import settings


@pytest.fixture
def public_key():
    """The public key tokens are checked with, as PEM: all realtime will have."""
    return settings.SIMPLE_JWT["VERIFYING_KEY"]


@pytest.fixture
def decode_as_realtime(public_key):
    """``decode_as_realtime(token)``: the claims, checked as realtime will check them.

    The public key only, a fixed algorithm, the issuer and the audience; raises a
    ``jwt.InvalidTokenError`` for a token realtime must refuse.
    """

    def decode(token):
        return jwt.decode(
            str(token),
            public_key,
            algorithms=["RS256"],
            audience="rideflow",
            issuer="rideflow-core",
            options={"require": ["exp", "iat", "jti", "iss", "aud"]},
        )

    return decode
