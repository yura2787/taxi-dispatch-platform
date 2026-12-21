"""The API error format: every DRF error becomes {"error": {"code", "message", "details"?}}
with its status and headers kept; other exceptions are left to Django."""

import json
import logging

import pytest
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404
from rest_framework import exceptions, serializers, status
from rest_framework.authentication import BaseAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError


class BearerChallenge(BaseAuthentication):
    """Authenticates nobody but names a scheme, so DRF answers 401 with a
    WWW-Authenticate header, as it will with JWT authentication."""

    def authenticate(self, request):
        return None

    def authenticate_header(self, request):
        return 'Bearer realm="api"'


class RaisingView(APIView):
    authentication_classes = [BearerChallenge]
    permission_classes = [AllowAny]
    raises = None

    def get(self, request):
        raise self.raises

    def post(self, request):
        return request.data  # parsing the body is what fails here


class Car(serializers.Serializer):
    plate = serializers.CharField()


class SignUp(serializers.Serializer):
    email = serializers.EmailField()
    name = serializers.CharField()
    car = Car(required=False)


class SerializerView(RaisingView):
    body = None

    def get(self, request):
        SignUp(data=self.body).is_valid(raise_exception=True)


def validate(body):
    """The response of a view that validates ``body`` with a serializer."""
    view = SerializerView.as_view(body=body)
    return view(APIRequestFactory().get("/"))


def get(exc):
    """The response of a GET to a view that raises ``exc``."""
    view = RaisingView.as_view(raises=exc)
    return view(APIRequestFactory().get("/"))


def post(body, content_type="application/json"):
    view = RaisingView.as_view()
    return view(APIRequestFactory().post("/", body, content_type=content_type))


# One row per line of the error table: what is raised, the status and the code.
# Lambdas, because DRF writes into the exception (status, header) as it handles it.
ERROR_TABLE = [
    (lambda: exceptions.ValidationError({"email": ["Bad."]}), 400, "validation_error"),
    (lambda: exceptions.NotAuthenticated(), 401, "not_authenticated"),
    (lambda: exceptions.AuthenticationFailed(), 401, "invalid_credentials"),
    (lambda: InvalidToken(), 401, "token_invalid"),
    # Not an APIException at all: simplejwt's token classes raise it.
    (lambda: TokenError("Token is blacklisted"), 401, "token_invalid"),
    (lambda: exceptions.PermissionDenied(), 403, "permission_denied"),
    (lambda: exceptions.NotFound(), 404, "not_found"),
    (lambda: exceptions.MethodNotAllowed("PUT"), 405, "method_not_allowed"),
    (lambda: exceptions.Throttled(wait=30), 429, "throttled"),
    (lambda: Http404(), 404, "not_found"),
    (lambda: DjangoPermissionDenied(), 403, "permission_denied"),
]


class TestErrorTable:
    @pytest.mark.parametrize(("make_exc", "status_code", "code"), ERROR_TABLE)
    def test_error_has_its_status_and_code(self, make_exc, status_code, code):
        response = get(make_exc())

        assert response.status_code == status_code
        assert response.data["error"]["code"] == code

    @pytest.mark.parametrize(("make_exc", "status_code", "code"), ERROR_TABLE)
    def test_error_body_is_only_the_error_object(self, make_exc, status_code, code):
        response = get(make_exc())

        error = response.data["error"]
        assert set(response.data) == {"error"}
        # details only for field errors: the other codes say all there is to say.
        expected_keys = {"code", "message"} | ({"details"} if code == "validation_error" else set())
        assert set(error) == expected_keys
        assert isinstance(error["message"], str) and error["message"]


class TestHeaders:
    def test_not_authenticated_keeps_the_www_authenticate_header(self):
        response = get(exceptions.NotAuthenticated())

        assert response["WWW-Authenticate"] == 'Bearer realm="api"'

    def test_throttled_keeps_retry_after_and_names_the_wait_in_the_message(self):
        response = get(exceptions.Throttled(wait=30))

        assert response["Retry-After"] == "30"
        assert "30 seconds" in response.data["error"]["message"]


class TestValidationDetails:
    def test_field_errors_carry_a_code_and_a_message_each(self):
        response = validate({"email": "not-an-email"})

        details = response.data["error"]["details"]
        assert details["email"] == [{"code": "invalid", "message": "Enter a valid email address."}]
        assert details["name"] == [{"code": "required", "message": "This field is required."}]

    def test_nested_serializer_errors_keep_their_nesting(self):
        response = validate({"email": "olena@example.com", "name": "Olena", "car": {}})

        assert response.data["error"]["details"] == {
            "car": {"plate": [{"code": "required", "message": "This field is required."}]}
        }

    def test_error_not_about_one_field_goes_under_non_field_errors(self):
        response = get(exceptions.ValidationError("Passwords differ.", code="mismatch"))

        assert response.data["error"]["details"] == {
            "non_field_errors": [{"code": "mismatch", "message": "Passwords differ."}]
        }

    def test_message_is_a_summary_not_the_first_field_error(self):
        response = get(exceptions.ValidationError({"email": ["Bad."]}))

        assert response.data["error"]["message"] == "Some fields are invalid."

    def test_throttled_without_a_known_wait_has_no_retry_after(self):
        response = get(exceptions.Throttled())

        assert "Retry-After" not in response


class TestTokenErrors:
    def test_why_a_token_was_refused_stays_out_of_the_response(self):
        exc = InvalidToken(
            {"detail": "Given token not valid", "messages": [{"message": "Token is expired"}]}
        )

        response = get(exc)

        assert response.data["error"] == {
            "code": "token_invalid",
            "message": "The token is invalid or expired.",
        }

    def test_token_error_raised_in_a_view_carries_the_bearer_challenge(self):
        response = get(TokenError("Token is blacklisted"))

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response["WWW-Authenticate"] == 'Bearer realm="api"'

    def test_why_a_token_was_refused_goes_to_the_log(self, caplog):
        with caplog.at_level(logging.INFO, logger="apps.accounts.exceptions"):
            get(TokenError("Token is blacklisted"))

        assert "Token is blacklisted" in caplog.text


class TestMessages:
    def test_message_chosen_by_the_view_is_kept(self):
        response = get(exceptions.AuthenticationFailed("Invalid email or password."))

        assert response.data["error"]["message"] == "Invalid email or password."

    def test_text_of_a_django_404_does_not_reach_the_client(self):
        # get_object_or_404 and the like put internals into Http404's text.
        response = get(Http404("No User matches the given query: id=42"))

        assert response.data["error"]["message"] == "Not found."

    def test_structured_detail_falls_back_to_the_default_sentence(self):
        response = get(exceptions.PermissionDenied({"reason": "not yours"}))

        assert response.data["error"]["message"] == (
            "You do not have permission to perform this action."
        )


class TestRequestBody:
    def test_broken_json_is_invalid_json_without_parser_internals(self):
        response = post('{"email": ', content_type="application/json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.data["error"] == {
            "code": "invalid_json",
            "message": "The request body is not valid JSON.",
        }

    def test_form_encoded_body_is_an_unsupported_media_type(self):
        response = post("email=x", content_type="application/x-www-form-urlencoded")

        assert response.status_code == status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
        assert response.data["error"] == {
            "code": "unsupported_media_type",
            "message": "The request body must be JSON.",
        }

    def test_method_the_view_does_not_have_is_method_not_allowed(self):
        view = RaisingView.as_view()

        response = view(APIRequestFactory().delete("/"))

        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        assert response.data["error"]["code"] == "method_not_allowed"


def test_error_is_rendered_as_json():
    response = get(exceptions.NotFound())

    response.render()
    assert response["Content-Type"] == "application/json"
    assert json.loads(response.content) == {"error": {"code": "not_found", "message": "Not found."}}


def test_exception_outside_drf_is_left_to_django():
    # No error body for a bug: it must surface as a 500 (and in the logs).
    with pytest.raises(ValueError):
        get(ValueError("boom"))
