"""JWTs: the contract realtime relies on, and the API's own Bearer authentication.

The contract is checked the way realtime will check it: PyJWT with the public key
only (``decode_as_realtime``), never through simplejwt.
"""

import base64
import hashlib
import hmac
import json
from datetime import timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.urls import path
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from apps.accounts.keys import key_id
from apps.accounts.models import Role
from apps.accounts.tokens import RefreshToken
from factories import make_admin, make_dispatcher, make_driver, make_passenger

ACCESS_CLAIMS = {"token_type", "exp", "iat", "jti", "user_id", "role", "name", "iss", "aud"}


class WhoAmI(APIView):
    """A view behind the default authentication and IsAuthenticated."""

    def get(self, request):
        return Response({"user_id": request.user.pk, "role": request.user.role})


urlpatterns = [path("whoami/", WhoAmI.as_view())]
WHOAMI_URL = "/whoami/"


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign(claims, **overrides):
    """A token over ``claims`` (plus ``overrides``) with the real private key and kid."""
    return jwt.encode(
        {**claims, **overrides},
        settings.SIMPLE_JWT["SIGNING_KEY"],
        algorithm="RS256",
        headers={"kid": settings.JWT_KEY_ID},
    )


def claims_of(token):
    return jwt.decode(str(token), options={"verify_signature": False})


@pytest.fixture
def access(passenger):
    return RefreshToken.for_user(passenger).access_token


@pytest.mark.django_db
class TestAccessTokenContract:
    def test_access_has_exactly_the_agreed_claims(self, passenger, access, decode_as_realtime):
        claims = decode_as_realtime(access)

        assert set(claims) == ACCESS_CLAIMS
        assert claims["token_type"] == "access"
        assert claims["user_id"] == passenger.pk
        assert claims["role"] == "passenger"
        assert claims["name"] == "Olena Koval"
        assert claims["iss"] == "rideflow-core"
        assert claims["aud"] == "rideflow"

    def test_header_names_rs256_and_the_key(self, access, public_key):
        header = jwt.get_unverified_header(str(access))

        assert header == {"alg": "RS256", "typ": "JWT", "kid": key_id(public_key)}

    def test_access_lives_15_minutes(self, access, decode_as_realtime):
        claims = decode_as_realtime(access)

        assert claims["exp"] - claims["iat"] == 15 * 60

    def test_refresh_lives_7_days_and_carries_the_same_claims(self, passenger, decode_as_realtime):
        claims = decode_as_realtime(RefreshToken.for_user(passenger))

        assert claims["exp"] - claims["iat"] == 7 * 24 * 60 * 60
        assert claims["token_type"] == "refresh"
        assert set(claims) == ACCESS_CLAIMS

    def test_refresh_is_recorded_exactly_as_issued(self, passenger):
        refresh = RefreshToken.for_user(passenger)

        outstanding = OutstandingToken.objects.get(jti=refresh["jti"])
        assert outstanding.user == passenger
        assert outstanding.token == str(refresh)

    def test_blacklisted_refresh_is_refused(self, passenger):
        refresh = RefreshToken.for_user(passenger)
        refresh.blacklist()

        with pytest.raises(TokenError):
            RefreshToken(str(refresh))

    def test_kid_is_the_one_in_the_settings(self, access):
        assert jwt.get_unverified_header(str(access))["kid"] == settings.JWT_KEY_ID

    @pytest.mark.parametrize(
        ("make", "role"),
        [
            (make_passenger, Role.PASSENGER),
            (make_driver, Role.DRIVER),
            (make_dispatcher, Role.DISPATCHER),
            (make_admin, Role.ADMIN),
        ],
    )
    def test_role_claim_is_the_users_role(self, make, role, decode_as_realtime):
        user = make()

        claims = decode_as_realtime(RefreshToken.for_user(user).access_token)

        assert claims["role"] == role

    def test_name_without_a_last_name_has_no_trailing_space(self, decode_as_realtime):
        user = make_passenger(last_name="")

        claims = decode_as_realtime(RefreshToken.for_user(user).access_token)

        assert claims["name"] == "Olena"


@pytest.mark.django_db
class TestRealtimeRefusesForgedTokens:
    def test_token_signed_by_another_rsa_key_is_refused(self, access, decode_as_realtime):
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        forged = jwt.encode(claims_of(access), other_key, algorithm="RS256")

        with pytest.raises(jwt.InvalidSignatureError):
            decode_as_realtime(forged)

    def test_token_with_a_changed_body_is_refused(self, access, decode_as_realtime):
        header, _, signature = str(access).split(".")
        body = b64url(json.dumps({**claims_of(access), "role": "admin"}).encode())

        with pytest.raises(jwt.InvalidSignatureError):
            decode_as_realtime(f"{header}.{body}.{signature}")

    def test_hs256_token_signed_with_the_public_key_is_refused(
        self, access, public_key, decode_as_realtime
    ):
        # The algorithm confusion attack: the public key is no secret, so a reader
        # that trusts "alg" from the header would accept this as a valid HMAC.
        header = b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
        body = b64url(json.dumps(claims_of(access)).encode())
        mac = hmac.new(public_key.encode(), f"{header}.{body}".encode(), hashlib.sha256)
        forged = f"{header}.{body}.{b64url(mac.digest())}"

        with pytest.raises(jwt.InvalidAlgorithmError):
            decode_as_realtime(forged)

    @pytest.mark.parametrize(
        ("claim", "value", "error"),
        [
            ("aud", "another-service", jwt.InvalidAudienceError),
            ("iss", "evil", jwt.InvalidIssuerError),
        ],
    )
    def test_token_for_another_audience_or_issuer_is_refused(
        self, access, decode_as_realtime, claim, value, error
    ):
        with pytest.raises(error):
            decode_as_realtime(sign(claims_of(access), **{claim: value}))


@pytest.mark.django_db
@pytest.mark.urls(__name__)
class TestBearerAuthentication:
    def test_valid_access_token_authenticates_its_user(self, passenger, auth_client):
        response = auth_client(passenger).get(WHOAMI_URL)

        assert response.status_code == status.HTTP_200_OK
        assert response.json() == {"user_id": passenger.pk, "role": "passenger"}

    def test_no_token_is_not_authenticated_with_a_bearer_challenge(self, api_client):
        response = api_client.get(WHOAMI_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "not_authenticated"
        assert response["WWW-Authenticate"] == 'Bearer realm="api"'

    def test_refusal_says_nothing_about_why(self, api_client, access):
        expired = sign(claims_of(access), exp=claims_of(access)["iat"] - 1)
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {expired}")

        response = api_client.get(WHOAMI_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json() == {
            "error": {"code": "token_invalid", "message": "The token is invalid or expired."}
        }

    def test_refresh_token_is_not_a_pass(self, api_client, passenger):
        refresh = RefreshToken.for_user(passenger)
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {refresh}")

        response = api_client.get(WHOAMI_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "token_invalid"

    def test_expired_access_token_is_refused(self, api_client, access):
        access.set_exp(lifetime=timedelta(seconds=-1))
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

        response = api_client.get(WHOAMI_URL)

        assert response.json()["error"]["code"] == "token_invalid"

    @pytest.mark.parametrize(
        "forge",
        [
            pytest.param(
                lambda claims: sign(claims, role="admin")[:-4] + "AAAA", id="bad-signature"
            ),
            pytest.param(lambda claims: sign(claims, aud="another-service"), id="foreign-aud"),
            pytest.param(lambda claims: sign(claims, iss="evil"), id="foreign-iss"),
            pytest.param(
                lambda claims: jwt.encode(
                    claims, "a-shared-secret-of-at-least-32-bytes", algorithm="HS256"
                ),
                id="hs256",
            ),
            pytest.param(lambda claims: jwt.encode(claims, None, algorithm="none"), id="alg-none"),
            pytest.param(
                lambda claims: sign({k: v for k, v in claims.items() if k != "user_id"}),
                id="no-user-id",
            ),
        ],
    )
    def test_forged_token_is_refused(self, api_client, access, forge):
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {forge(claims_of(access))}")

        response = api_client.get(WHOAMI_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "token_invalid"

    @pytest.mark.parametrize("header", ["Bearer", "Bearer one two", "Bearer garbage"])
    def test_malformed_header_is_token_invalid_not_invalid_credentials(self, api_client, header):
        api_client.credentials(HTTP_AUTHORIZATION=header)

        response = api_client.get(WHOAMI_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "token_invalid"

    def test_token_of_a_deleted_user_is_refused(self, api_client, passenger, access):
        passenger.delete()
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

        response = api_client.get(WHOAMI_URL)

        assert response.json()["error"]["code"] == "token_invalid"

    def test_token_of_a_deactivated_user_is_refused(self, api_client, passenger, access):
        passenger.is_active = False
        passenger.save(update_fields=["is_active"])
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

        response = api_client.get(WHOAMI_URL)

        assert response.json()["error"]["code"] == "token_invalid"
