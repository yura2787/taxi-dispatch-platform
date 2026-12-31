"""Authentication of WebSocket clients: dev token parsing and the DEV_AUTH guard, the
check of Django's access tokens (the signature and its key, every claim, the lifetime),
and which of the two checks a token gets.

Tokens are checked against the real clock, not FakeClock, so the times in the tests
are seconds away from a limit, never at it.
"""

import base64
import hashlib
import hmac
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from app import config
from app.auth import (
    AuthError,
    DevAuthenticator,
    JwtAuthenticator,
    Principal,
    Role,
    TokenExpired,
    get_authenticator,
    set_jwt_authenticator,
    warn_if_dev_auth,
)
from app.keys import key_id
from tests.factories import make_access_token


@pytest.fixture
def dev_auth(monkeypatch):
    monkeypatch.setattr(config, "DEV_AUTH", True)


class TestDevAuthenticator:
    @pytest.mark.parametrize("role", list(Role))
    def test_token_gives_user_id_and_role(self, dev_auth, role):
        principal = DevAuthenticator().authenticate(f"dev:{role}:42")

        assert principal == Principal(user_id=42, role=role)

    def test_largest_user_id_fits_a_64_bit_integer(self, dev_auth):
        principal = DevAuthenticator().authenticate("dev:driver:" + "9" * 18)

        assert principal.user_id < 2**63

    @pytest.mark.parametrize(
        "token",
        [
            "",
            "garbage",
            "header.payload.signature",
            "dev:driver",
            "dev:driver:",
            "dev:driver:42:extra",
            "dev:root:1",
            "dev:Driver:1",
            "dev:driver:0",
            "dev:driver:042",
            "dev:driver:-1",
            "dev:driver:+1",
            "dev:driver:4.2",
            "dev:driver:" + "1" * 19,
            "dev:driver:٤٢",
            " dev:driver:42",
            "dev:driver:42 ",
            "dev:driver:42\n",
        ],
        ids=[
            "empty",
            "garbage",
            "jwt-like",
            "no-user-id",
            "empty-user-id",
            "extra-part",
            "unknown-role",
            "role-case",
            "zero-user-id",
            "leading-zero",
            "negative",
            "plus-sign",
            "fraction",
            "too-long",
            "non-ascii-digits",
            "leading-space",
            "trailing-space",
            "trailing-newline",
        ],
    )
    def test_malformed_token_is_rejected(self, dev_auth, token):
        with pytest.raises(AuthError, match="malformed"):
            DevAuthenticator().authenticate(token)

    def test_valid_token_is_rejected_when_dev_auth_is_off(self, monkeypatch):
        monkeypatch.setattr(config, "DEV_AUTH", False)

        with pytest.raises(AuthError, match="disabled"):
            DevAuthenticator().authenticate("dev:driver:42")


class TestDevAuthFlag:
    def test_is_on_only_for_exactly_one(self, monkeypatch, reload_config):
        monkeypatch.setenv("DEV_AUTH", "1")

        assert reload_config().DEV_AUTH is True

    @pytest.mark.parametrize("value", ["0", "", "true", "yes", " 1"])
    def test_is_off_for_any_other_value(self, monkeypatch, reload_config, value):
        monkeypatch.setenv("DEV_AUTH", value)

        assert reload_config().DEV_AUTH is False

    def test_is_off_when_not_set(self, monkeypatch, reload_config):
        monkeypatch.delenv("DEV_AUTH", raising=False)

        assert reload_config().DEV_AUTH is False


class TestStartupWarning:
    def test_dev_auth_on_is_logged_as_a_warning(self, dev_auth, caplog):
        warn_if_dev_auth()

        assert [record.levelname for record in caplog.records] == ["WARNING"]
        assert "DEV_AUTH is on" in caplog.text

    def test_nothing_is_logged_when_dev_auth_is_off(self, monkeypatch, caplog):
        monkeypatch.setattr(config, "DEV_AUTH", False)

        warn_if_dev_auth()

        assert caplog.records == []


# ---------------------------------------------------------------------------
# Access tokens signed by Django
# ---------------------------------------------------------------------------

CLAIMS = ["token_type", "exp", "iat", "jti", "user_id", "role", "name", "iss", "aud"]


@pytest.fixture(scope="module")
def other_key() -> rsa.RSAPrivateKey:
    """A second key: that of an attacker, or the new one during a rotation."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def authenticator(jwt_private_key) -> JwtAuthenticator:
    public_key = jwt_private_key.public_key()
    return JwtAuthenticator({key_id(public_key): public_key})


def claims_of(token: str) -> dict:
    return jwt.decode(token, options={"verify_signature": False})


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unsigned_part(header: dict, claims: dict) -> str:
    """`header.payload` by hand, for tokens PyJWT refuses to make."""
    return ".".join(b64url(json.dumps(part).encode()) for part in (header, claims))


def refusal(authenticator: JwtAuthenticator, token: str) -> AuthError:
    """The error the token is refused with, which must not quote the token."""
    with pytest.raises(AuthError) as exc_info:
        authenticator.authenticate(token)
    error = exc_info.value
    # Parts of a few letters ("a.b.c") are in any text by chance.
    assert not any(part in str(error) for part in token.split(".") if len(part) > 8)
    return error


def assert_invalid(authenticator: JwtAuthenticator, token: str, match: str) -> None:
    """Refused as a bad token, not as one that merely expired, and for this reason."""
    error = refusal(authenticator, token)
    assert not isinstance(error, TokenExpired)
    assert match in str(error)


class TestJwtAuthenticator:
    @pytest.mark.parametrize("role", list(Role))
    def test_valid_token_gives_the_user_the_role_and_the_expiry(
        self, authenticator, jwt_private_key, role
    ):
        token = make_access_token(jwt_private_key, user_id=42, role=role)

        principal = authenticator.authenticate(token)

        expires_at_ms = (claims_of(token)["exp"] + 10) * 1000  # 10 s of leeway
        assert principal == Principal(user_id=42, role=role, expires_at_ms=expires_at_ms)

    def test_largest_user_id_is_accepted(self, authenticator, jwt_private_key):
        token = make_access_token(jwt_private_key, user_id=2**63 - 1)

        assert authenticator.authenticate(token).user_id == 2**63 - 1

    def test_tokens_of_both_keys_are_accepted_during_a_rotation(self, jwt_private_key, other_key):
        public_keys = [key.public_key() for key in (jwt_private_key, other_key)]
        authenticator = JwtAuthenticator({key_id(key): key for key in public_keys})

        for user_id, key in enumerate([jwt_private_key, other_key], start=1):
            token = make_access_token(key, user_id=user_id)
            assert authenticator.authenticate(token).user_id == user_id


class TestJwtSignature:
    def test_foreign_key_under_our_kid_is_refused(self, authenticator, jwt_private_key, other_key):
        token = make_access_token(other_key, kid=key_id(jwt_private_key.public_key()))

        assert_invalid(authenticator, token, "Signature verification failed")

    def test_unknown_kid_is_refused(self, authenticator, other_key):
        assert_invalid(authenticator, make_access_token(other_key), "no known kid")

    def test_missing_kid_is_refused(self, authenticator, jwt_private_key):
        token = make_access_token(jwt_private_key, headers={"kid": None})

        assert_invalid(authenticator, token, "no known kid")

    def test_key_offered_by_the_token_itself_is_ignored(
        self, authenticator, jwt_private_key, other_key
    ):
        # The attacker signs with their own key and points at it in every way there is.
        own_key = {
            "jwk": json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(other_key.public_key())),
            "jku": "https://attacker.example/jwks.json",
            "x5u": "https://attacker.example/cert.pem",
        }
        our_kid = key_id(jwt_private_key.public_key())

        under_our_kid = make_access_token(other_key, kid=our_kid, headers=own_key)
        under_own_kid = make_access_token(other_key, headers=own_key)

        assert_invalid(authenticator, under_our_kid, "Signature verification failed")
        assert_invalid(authenticator, under_own_kid, "no known kid")

    def test_hs256_with_the_public_key_as_the_secret_is_refused(
        self, authenticator, jwt_private_key
    ):
        # The public key is no secret: if the alg of the header were obeyed, anyone
        # could sign with it.
        public_key = jwt_private_key.public_key()
        secret = public_key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        header = {"alg": "HS256", "typ": "JWT", "kid": key_id(public_key)}
        content = unsigned_part(header, claims_of(make_access_token(jwt_private_key)))
        signature = hmac.new(secret, content.encode(), hashlib.sha256).digest()

        assert_invalid(authenticator, f"{content}.{b64url(signature)}", "alg value is not allowed")

    def test_alg_none_is_refused(self, authenticator, jwt_private_key):
        header = {"alg": "none", "typ": "JWT", "kid": key_id(jwt_private_key.public_key())}
        content = unsigned_part(header, claims_of(make_access_token(jwt_private_key)))

        assert_invalid(authenticator, f"{content}.", "alg value is not allowed")

    def test_changed_payload_is_refused(self, authenticator, jwt_private_key):
        token = make_access_token(jwt_private_key, role="passenger")
        header, _, signature = token.split(".")
        payload = b64url(json.dumps(claims_of(token) | {"role": "admin"}).encode())

        assert_invalid(
            authenticator, f"{header}.{payload}.{signature}", "Signature verification failed"
        )

    @pytest.mark.parametrize(
        "token",
        [
            "",
            "garbage",
            "a.b.c",
            "....",
            "\ud800.a.b",
            "٤٢.a.b",
            b64url(b"[]") + ".e30.AAAA",
            b64url(b"[" * 6000) + ".e30.AAAA",
            b64url(b'{"alg":"RS256","kid":["a"]}') + ".e30.AAAA",
            b64url(b'{"alg":"RS256","kid":"a","crit":["SECRET"]}') + ".e30.AAAA",
        ],
        ids=[
            "empty",
            "garbage",
            "three parts",
            "dots",
            "lone surrogate",
            "not ascii",
            "header is a list",
            "deep header",
            "kid is a list",
            "crit",
        ],
    )
    def test_malformed_token_is_refused_without_quoting_it(self, authenticator, token):
        assert str(refusal(authenticator, token)) == "malformed token header"


class TestJwtClaims:
    @pytest.mark.parametrize("claim", CLAIMS)
    def test_missing_claim_is_refused(self, authenticator, jwt_private_key, claim):
        token = make_access_token(jwt_private_key, without={claim})

        assert_invalid(authenticator, token, f'missing the "{claim}" claim')

    @pytest.mark.parametrize("claim", ["token_type", "exp", "user_id", "role"])
    def test_null_claim_counts_as_missing(self, authenticator, jwt_private_key, claim):
        token = make_access_token(jwt_private_key, **{claim: None})

        assert_invalid(authenticator, token, f'missing the "{claim}" claim')

    @pytest.mark.parametrize(
        ("claim", "value", "reason"),
        [
            ("iss", "someone-else", "Invalid issuer"),
            ("aud", "another-service", "Audience doesn't match"),
            ("token_type", "refresh", "not an access token"),
        ],
    )
    def test_token_meant_for_something_else_is_refused(
        self, authenticator, jwt_private_key, claim, value, reason
    ):
        token = make_access_token(jwt_private_key, **{claim: value})

        assert_invalid(authenticator, token, reason)

    @pytest.mark.parametrize("user_id", [True, "42", 4.2, 0, -1, 2**63, [42]])
    def test_user_id_that_is_not_a_positive_64_bit_integer_is_refused(
        self, authenticator, jwt_private_key, user_id
    ):
        token = make_access_token(jwt_private_key, user_id=user_id)

        assert_invalid(authenticator, token, "user_id claim")

    @pytest.mark.parametrize("role", ["root", "Driver", "", ["driver"], {"driver": 1}, 1])
    def test_unknown_role_is_refused(self, authenticator, jwt_private_key, role):
        token = make_access_token(jwt_private_key, role=role)

        assert_invalid(authenticator, token, "unknown role")

    def test_largest_exp_is_accepted(self, authenticator, jwt_private_key):
        token = make_access_token(jwt_private_key, exp=2**63 - 1)

        assert authenticator.authenticate(token).expires_at_ms == (2**63 - 1 + 10) * 1000

    @pytest.mark.parametrize("make_exp", [str, float], ids=["string", "fraction"])
    def test_exp_that_is_not_an_integer_is_refused(self, authenticator, jwt_private_key, make_exp):
        token = make_access_token(jwt_private_key, exp=make_exp(int(time.time()) + 900))

        assert_invalid(authenticator, token, "exp claim")

    @pytest.mark.parametrize(
        "exp", [0, -1, 2**63, 10**400], ids=["zero", "negative", "over 64 bits", "over a float"]
    )
    def test_exp_that_is_not_a_positive_64_bit_integer_is_refused(
        self, authenticator, jwt_private_key, exp
    ):
        token = make_access_token(jwt_private_key, exp=exp)

        assert_invalid(authenticator, token, "exp claim")


class TestJwtLifetime:
    def test_token_that_expired_within_the_leeway_is_accepted(self, authenticator, jwt_private_key):
        token = make_access_token(jwt_private_key, expires_in_s=-5)

        assert authenticator.authenticate(token).user_id == 1

    def test_token_that_expired_before_the_leeway_is_reported_as_expired(
        self, authenticator, jwt_private_key
    ):
        token = make_access_token(jwt_private_key, expires_in_s=-15)

        assert isinstance(refusal(authenticator, token), TokenExpired)

    def test_expired_token_of_a_foreign_key_is_invalid_not_expired(
        self, authenticator, jwt_private_key, other_key
    ):
        # "Expired" tells the client to refresh; a forged token must not get that far.
        kid = key_id(jwt_private_key.public_key())
        token = make_access_token(other_key, kid=kid, expires_in_s=-15)

        assert_invalid(authenticator, token, "Signature verification failed")

    @pytest.mark.parametrize(
        ("claim", "value", "reason"),
        [
            ("token_type", "refresh", "not an access token"),
            ("iss", "someone-else", "Invalid issuer"),
            ("aud", "another-service", "Audience doesn't match"),
            ("user_id", "42", "user_id claim"),
            ("role", "root", "unknown role"),
        ],
    )
    def test_expired_token_that_is_wrong_in_another_way_is_invalid_not_expired(
        self, authenticator, jwt_private_key, claim, value, reason
    ):
        # A fresh token of the same kind would be refused too: no use in a refresh.
        token = make_access_token(jwt_private_key, expires_in_s=-15, **{claim: value})

        assert_invalid(authenticator, token, reason)

    def test_token_issued_by_a_clock_slightly_ahead_is_accepted(
        self, authenticator, jwt_private_key
    ):
        token = make_access_token(jwt_private_key, iat=int(time.time()) + 5)

        assert authenticator.authenticate(token).user_id == 1

    def test_token_from_the_future_is_refused(self, authenticator, jwt_private_key):
        token = make_access_token(jwt_private_key, iat=int(time.time()) + 15)

        assert_invalid(authenticator, token, "not yet valid")


# ---------------------------------------------------------------------------
# Which check a token gets
# ---------------------------------------------------------------------------


class TestGetAuthenticator:
    def test_both_kinds_of_tokens_are_accepted_while_dev_auth_is_on(
        self, dev_auth, jwt_private_key
    ):
        token = make_access_token(jwt_private_key, user_id=7, role="admin")

        assert get_authenticator().authenticate("dev:driver:42").user_id == 42
        assert get_authenticator().authenticate(token).user_id == 7

    def test_only_access_tokens_are_accepted_while_dev_auth_is_off(
        self, monkeypatch, jwt_private_key
    ):
        monkeypatch.setattr(config, "DEV_AUTH", False)
        token = make_access_token(jwt_private_key, user_id=7)

        assert get_authenticator().authenticate(token).user_id == 7
        with pytest.raises(AuthError):
            get_authenticator().authenticate("dev:driver:42")

    def test_flag_is_read_on_every_call(self, monkeypatch, dev_auth):
        authenticator = get_authenticator()
        assert authenticator.authenticate("dev:driver:42").user_id == 42

        monkeypatch.setattr(config, "DEV_AUTH", False)

        with pytest.raises(AuthError):
            authenticator.authenticate("dev:driver:42")

    def test_malformed_dev_token_is_not_tried_as_an_access_token(self, dev_auth):
        with pytest.raises(AuthError, match="malformed dev token"):
            get_authenticator().authenticate("dev:root:1")

    def test_access_token_is_refused_until_the_keys_are_loaded(self, dev_auth, jwt_private_key):
        set_jwt_authenticator(None)

        with pytest.raises(AuthError, match="not set up"):
            get_authenticator().authenticate(make_access_token(jwt_private_key))
        # Dev tokens need no keys.
        assert get_authenticator().authenticate("dev:driver:42").user_id == 42
