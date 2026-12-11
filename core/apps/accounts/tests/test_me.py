"""/api/me/: a user reads their profile and changes their names and phone."""

import pytest
from django.urls import reverse
from rest_framework import status

from apps.accounts.models import Role
from apps.accounts.tokens import RefreshToken
from factories import make_admin, make_dispatcher, make_driver, make_user

ME_URL = reverse("accounts:me")
REFRESH_URL = reverse("accounts:token-refresh")


@pytest.mark.django_db
class TestReadProfile:
    def test_without_a_token_is_not_authenticated(self, api_client):
        response = api_client.get(ME_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "not_authenticated"
        assert response["WWW-Authenticate"] == 'Bearer realm="api"'

    def test_refresh_token_as_bearer_is_token_invalid(self, api_client, passenger):
        refresh = RefreshToken.for_user(passenger)
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {refresh}")

        response = api_client.get(ME_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "token_invalid"

    def test_passenger_sees_their_profile(self, auth_client, passenger):
        response = auth_client(passenger).get(ME_URL)

        assert response.status_code == status.HTTP_200_OK
        body = response.json()
        assert body == {
            "id": passenger.pk,
            "email": passenger.email,
            "phone": passenger.phone,
            "first_name": "Olena",
            "last_name": "Koval",
            "role": "passenger",
            "created_at": body["created_at"],
            "passenger": {
                "rating_avg": "5.00",
                "rating_count": 0,
                "default_payment_method": "cash",
            },
            "driver": None,
        }

    def test_driver_sees_their_driver_profile(self, auth_client):
        driver = make_driver()

        body = auth_client(driver).get(ME_URL).json()

        assert (body["role"], body["driver"], body["passenger"]) == (
            "driver",
            {"status": "pending"},
            None,
        )

    @pytest.mark.parametrize(
        ("make", "role"), [(make_dispatcher, Role.DISPATCHER), (make_admin, Role.ADMIN)]
    )
    def test_staff_roles_have_no_profile(self, auth_client, make, role):
        body = auth_client(make()).get(ME_URL).json()

        assert (body["role"], body["passenger"], body["driver"]) == (role, None, None)

    def test_token_of_a_deactivated_user_is_refused(self, auth_client, passenger):
        client = auth_client(passenger)
        passenger.is_active = False
        passenger.save(update_fields=["is_active"])

        response = client.get(ME_URL)

        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.json()["error"]["code"] == "token_invalid"

    @pytest.mark.parametrize(("make", "queries"), [(make_driver, 2), (make_dispatcher, 1)])
    def test_only_the_roles_own_profile_is_looked_up(
        self, auth_client, django_assert_num_queries, make, queries
    ):
        client = auth_client(make())

        # The user (authentication), then the profile of the user's role, if any.
        with django_assert_num_queries(queries):
            client.get(ME_URL)

    def test_passenger_whose_profile_is_missing_gets_null_not_500(self, auth_client):
        user = make_user(role=Role.PASSENGER)  # no profile, unlike a real registration

        body = auth_client(user).get(ME_URL).json()

        assert body["passenger"] is None

    def test_profile_never_shows_the_password_or_admin_flags(self, auth_client, passenger):
        body = auth_client(passenger).get(ME_URL).json()

        assert not {"password", "is_staff", "is_superuser", "is_active"} & set(body)


@pytest.mark.django_db
class TestUpdateProfile:
    @pytest.fixture
    def client(self, auth_client, passenger):
        return auth_client(passenger)

    def test_names_and_phone_are_changed(self, client, passenger):
        body = {"first_name": "Oksana", "last_name": "Melnyk", "phone": "+380671112233"}

        response = client.patch(ME_URL, body, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert {key: response.json()[key] for key in body} == body
        passenger.refresh_from_db()
        assert (passenger.first_name, passenger.last_name, passenger.phone) == (
            "Oksana",
            "Melnyk",
            "+380671112233",
        )

    def test_fields_not_in_the_body_stay_as_they_were(self, client, passenger):
        client.patch(ME_URL, {"first_name": "Oksana"}, format="json")

        passenger.refresh_from_db()
        assert (passenger.first_name, passenger.last_name) == ("Oksana", "Koval")

    @pytest.mark.parametrize("name", ["Ol'ha", "Anna-Maria", "Олена", "José Luis"])
    def test_names_of_any_script_with_apostrophes_and_hyphens_are_fine(
        self, client, passenger, name
    ):
        response = client.patch(ME_URL, {"first_name": name}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["first_name"] == name

    def test_invalid_field_answers_in_the_error_format(self, client):
        response = client.patch(ME_URL, {"phone": "123"}, format="json")

        assert response.json() == {
            "error": {
                "code": "validation_error",
                "message": "Some fields are invalid.",
                "details": {
                    "phone": [
                        {
                            "message": "Enter a phone number in international format, "
                            "e.g. +380501234567.",
                            "code": "invalid_phone",
                        }
                    ]
                },
            }
        }

    def test_names_are_trimmed(self, client, passenger):
        client.patch(ME_URL, {"first_name": "  Oksana "}, format="json")

        passenger.refresh_from_db()
        assert passenger.first_name == "Oksana"

    def test_empty_body_changes_nothing(self, client, passenger):
        response = client.patch(ME_URL, {}, format="json")

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["first_name"] == "Olena"

    def test_email_role_and_admin_flags_cannot_be_changed(self, client, passenger):
        body = {
            "email": "other@example.com",
            "role": "admin",
            "is_staff": True,
            "is_superuser": True,
            "password": "New-secret-123",
        }

        response = client.patch(ME_URL, body, format="json")

        assert response.status_code == status.HTTP_200_OK
        passenger.refresh_from_db()
        assert passenger.email != "other@example.com"
        assert passenger.role == Role.PASSENGER
        assert not (passenger.is_staff or passenger.is_superuser)
        assert not passenger.check_password("New-secret-123")

    @pytest.mark.parametrize(
        ("field", "value", "code"),
        [
            ("first_name", "", "blank"),
            ("last_name", "   ", "blank"),
            ("phone", "", "blank"),
            ("phone", "0501234567", "invalid_phone"),
            ("first_name", "x" * 151, "max_length"),
            ("first_name", "Olena\nAdmin", "invalid_name"),
            # A right-to-left override that turns how the name reads around.
            ("last_name", "Koval\u202e", "invalid_name"),
        ],
    )
    def test_invalid_field_is_refused_and_nothing_is_saved(
        self, client, passenger, field, value, code
    ):
        response = client.patch(ME_URL, {"first_name": "Oksana", field: value}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert code in [error["code"] for error in response.json()["error"]["details"][field]]
        passenger.refresh_from_db()
        assert passenger.first_name == "Olena"

    def test_new_name_reaches_the_tokens_with_the_next_refresh(
        self, client, api_client, passenger, decode_as_realtime
    ):
        refresh = RefreshToken.for_user(passenger)
        client.patch(ME_URL, {"first_name": "Oksana"}, format="json")

        response = api_client.post(REFRESH_URL, {"refresh": str(refresh)}, format="json")

        assert decode_as_realtime(response.json()["access"])["name"] == "Oksana Koval"

    def test_without_a_token_is_not_authenticated(self, api_client):
        response = api_client.patch(ME_URL, {"first_name": "Oksana"}, format="json")

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("method", ["put", "post", "delete"])
    def test_other_methods_are_not_allowed(self, client, method):
        response = getattr(client, method)(ME_URL, {}, format="json")

        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
