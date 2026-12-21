"""Django admin for users: who gets in, what admins see, and the role rules in its forms."""

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.accounts.models import Role, User
from factories import DEFAULT_PASSWORD, make_dispatcher, make_driver, make_passenger, make_user

LIST_URL = reverse("admin:accounts_user_changelist")
ADD_URL = reverse("admin:accounts_user_add")
LOGIN_URL = reverse("admin:login")
INDEX_URL = reverse("admin:index")


def change_url(user):
    return reverse("admin:accounts_user_change", args=[user.pk])


def form_errors(response):
    return response.context["adminform"].form.errors


def page_form(user, **overrides):
    """The change form of ``user`` as an admin would submit it unchanged."""
    return {
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "phone": user.phone,
        "is_active": "on",
        **({"is_staff": "on"} if user.is_staff else {}),
        **overrides,
    }


@pytest.fixture
def staff_client(client):
    """An admin with staff rights and user permissions, but not a superuser."""
    staff = make_user(role=Role.ADMIN, is_staff=True)
    staff.user_permissions.add(
        *Permission.objects.filter(
            codename__in=["view_user", "add_user", "change_user", "delete_user"]
        )
    )
    client.force_login(staff)
    client.staff = staff
    return client


@pytest.mark.django_db
class TestWhoGetsIn:
    def test_admin_logs_in_with_email_in_any_case(self, client, admin_user):
        response = client.post(
            LOGIN_URL,
            {"username": admin_user.email.upper(), "password": DEFAULT_PASSWORD},
        )

        assert response.status_code == 302
        assert client.get(INDEX_URL).status_code == 200

    @pytest.mark.parametrize("make", [make_dispatcher, make_passenger, make_driver])
    def test_non_admin_cannot_log_in(self, client, make):
        user = make()

        response = client.post(LOGIN_URL, {"username": user.email, "password": DEFAULT_PASSWORD})

        # The login form is shown again with an error instead of a redirect.
        assert response.status_code == 200
        assert response.context["form"].errors

    def test_dispatcher_with_a_session_is_still_sent_to_login(self, client):
        client.force_login(make_dispatcher())

        response = client.get(INDEX_URL)

        assert response.status_code == 302
        assert response.url.startswith(LOGIN_URL)


@pytest.mark.django_db
class TestUserList:
    def test_admin_sees_the_user_list(self, admin_client, passenger, driver):
        response = admin_client.get(LIST_URL)

        assert response.status_code == 200
        assert {passenger, driver} <= set(response.context["cl"].result_list)

    def test_users_are_found_by_phone(self, admin_client):
        wanted = make_passenger(phone="+380671112233")
        make_passenger(phone="+380501234567")

        response = admin_client.get(LIST_URL, {"q": "+380671112233"})

        assert list(response.context["cl"].result_list) == [wanted]

    def test_users_are_filtered_by_role(self, admin_client, passenger, driver):
        response = admin_client.get(LIST_URL, {"role__exact": Role.DRIVER})

        assert list(response.context["cl"].result_list) == [driver]


@pytest.mark.django_db
class TestUserPage:
    @pytest.mark.parametrize("make", [make_passenger, make_driver, make_dispatcher])
    def test_admin_opens_the_page_of_every_kind_of_user(self, admin_client, make):
        response = admin_client.get(change_url(make()))

        assert response.status_code == 200

    def test_role_is_shown_but_not_editable(self, admin_client, passenger):
        response = admin_client.get(change_url(passenger))

        assert 'name="role"' not in response.content.decode()
        assert "Passenger" in response.content.decode()

    def test_passenger_page_shows_the_passenger_profile_only(self, admin_client, passenger):
        response = admin_client.get(change_url(passenger))

        content = response.content.decode()
        assert "Passenger profile" in content
        assert "Driver profile" not in content

    def test_driver_status_is_shown_read_only(self, admin_client, driver):
        response = admin_client.get(change_url(driver))

        content = response.content.decode()
        assert "Pending" in content
        # No form field for it: the status changes with driver onboarding.
        assert "driver_profile-0-status" not in content

    def test_changing_the_role_in_a_posted_form_is_ignored(self, admin_client):
        dispatcher = make_dispatcher(first_name="Iryna", last_name="Bondar")

        response = admin_client.post(
            change_url(dispatcher),
            {
                "email": dispatcher.email,
                "first_name": "Iryna",
                "last_name": "Bondar",
                "phone": "",
                "is_active": "on",
                "role": Role.ADMIN,
            },
        )

        assert response.status_code == 302
        dispatcher.refresh_from_db()
        assert dispatcher.role == Role.DISPATCHER

    def test_staff_rights_for_a_non_admin_are_refused_with_a_form_error(self, admin_client):
        dispatcher = make_dispatcher()

        response = admin_client.post(
            change_url(dispatcher),
            {
                "email": dispatcher.email,
                "first_name": "Iryna",
                "last_name": "Bondar",
                "phone": "",
                "is_active": "on",
                "is_staff": "on",
            },
        )

        assert response.status_code == 200
        assert set(form_errors(response)) == {"is_staff"}
        dispatcher.refresh_from_db()
        assert not dispatcher.is_staff

    def test_superuser_flag_for_a_non_admin_is_refused_with_a_form_error(self, admin_client):
        dispatcher = make_dispatcher()

        response = admin_client.post(
            change_url(dispatcher), page_form(dispatcher, is_superuser="on")
        )

        assert response.status_code == 200
        assert set(form_errors(response)) == {"is_superuser"}

    def test_email_of_another_user_in_another_case_shows_a_form_error(self, admin_client):
        make_user(email="taken@example.com")
        dispatcher = make_dispatcher()

        response = admin_client.post(
            change_url(dispatcher),
            {
                "email": "Taken@Example.com",
                "first_name": "Iryna",
                "last_name": "Bondar",
                "phone": "",
                "is_active": "on",
            },
        )

        assert response.status_code == 200
        assert set(form_errors(response)) == {"email"}

    def test_own_email_in_another_case_is_saved_normalised(self, admin_client):
        dispatcher = make_dispatcher(email="iryna@example.com")

        response = admin_client.post(
            change_url(dispatcher),
            {
                "email": "Iryna@Example.com",
                "first_name": "Iryna",
                "last_name": "Bondar",
                "phone": "",
                "is_active": "on",
            },
        )

        assert response.status_code == 302
        dispatcher.refresh_from_db()
        assert dispatcher.email == "iryna@example.com"


@pytest.mark.django_db
class TestAdminWithoutSuperuser:
    def test_superuser_only_fields_are_not_editable(self, staff_client):
        response = staff_client.get(change_url(staff_client.staff))

        content = response.content.decode()
        for field in ("is_superuser", "groups", "user_permissions"):
            assert f'name="{field}"' not in content

    def test_cannot_make_themselves_a_superuser(self, staff_client):
        staff = staff_client.staff

        response = staff_client.post(change_url(staff), page_form(staff, is_superuser="on"))

        assert response.status_code == 302
        staff.refresh_from_db()
        assert not staff.is_superuser

    def test_cannot_change_a_superuser(self, staff_client, admin_user):
        response = staff_client.post(
            change_url(admin_user), page_form(admin_user, email="mine@example.com")
        )

        assert response.status_code == 403
        admin_user.refresh_from_db()
        assert admin_user.email != "mine@example.com"

    def test_cannot_set_the_password_of_a_superuser(self, staff_client, admin_user):
        url = reverse("admin:auth_user_password_change", args=[admin_user.pk])

        response = staff_client.post(
            url, {"password1": "Another-pass-789", "password2": "Another-pass-789"}
        )

        assert response.status_code == 403
        admin_user.refresh_from_db()
        assert admin_user.check_password(DEFAULT_PASSWORD)

    def test_cannot_delete_a_superuser(self, staff_client, admin_user):
        url = reverse("admin:accounts_user_delete", args=[admin_user.pk])

        response = staff_client.post(url, {"post": "yes"})

        assert response.status_code == 403
        assert User.objects.filter(pk=admin_user.pk).exists()

    def test_can_still_change_an_ordinary_user(self, staff_client):
        dispatcher = make_dispatcher()

        response = staff_client.post(
            change_url(dispatcher), page_form(dispatcher, phone="+380631234567")
        )

        assert response.status_code == 302
        dispatcher.refresh_from_db()
        assert dispatcher.phone == "+380631234567"


def new_user_form(**overrides):
    return {
        "email": "iryna@example.com",
        "role": Role.DISPATCHER,
        "first_name": "Iryna",
        "last_name": "Bondar",
        "phone": "+380631234567",
        "usable_password": "true",
        "password1": DEFAULT_PASSWORD,
        "password2": DEFAULT_PASSWORD,
        **overrides,
    }


@pytest.mark.django_db
class TestAddUser:
    def test_admin_creates_a_dispatcher_without_admin_rights(self, admin_client):
        response = admin_client.post(ADD_URL, new_user_form())

        assert response.status_code == 302
        user = User.objects.get(email="iryna@example.com")
        assert user.role == Role.DISPATCHER
        assert not user.is_staff
        assert user.check_password(DEFAULT_PASSWORD)

    def test_admin_creates_another_admin_with_staff_rights(self, admin_client):
        response = admin_client.post(ADD_URL, new_user_form(role=Role.ADMIN, is_staff="on"))

        assert response.status_code == 302
        user = User.objects.get(email="iryna@example.com")
        assert (user.role, user.is_staff) == (Role.ADMIN, True)

    def test_staff_rights_with_another_role_show_a_form_error(self, admin_client):
        response = admin_client.post(ADD_URL, new_user_form(is_staff="on"))

        assert response.status_code == 200
        assert set(form_errors(response)) == {"is_staff"}
        assert not User.objects.filter(email="iryna@example.com").exists()

    @pytest.mark.parametrize("role", [Role.PASSENGER, Role.DRIVER])
    def test_passengers_and_drivers_cannot_be_created_here(self, admin_client, role):
        # They register through the API, which also makes their profile.
        response = admin_client.post(ADD_URL, new_user_form(role=role))

        assert response.status_code == 200
        assert set(form_errors(response)) == {"role"}
        assert not User.objects.filter(email="iryna@example.com").exists()

    def test_add_form_offers_only_dispatcher_and_admin(self, admin_client):
        response = admin_client.get(ADD_URL)

        choices = response.context["adminform"].form.fields["role"].choices
        assert [value for value, _ in choices] == [Role.DISPATCHER, Role.ADMIN]

    def test_different_passwords_show_a_form_error(self, admin_client):
        response = admin_client.post(ADD_URL, new_user_form(password2="Other-pass-456"))

        assert response.status_code == 200
        assert set(form_errors(response)) == {"password2"}

    def test_user_without_a_password_can_be_created(self, admin_client):
        form = new_user_form(usable_password="false", password1="", password2="")

        response = admin_client.post(ADD_URL, form)

        assert response.status_code == 302
        assert not User.objects.get(email="iryna@example.com").has_usable_password()

    def test_email_too_long_once_in_lower_case_shows_a_form_error(
        self, admin_client, email_too_long_in_lower_case
    ):
        response = admin_client.post(ADD_URL, new_user_form(email=email_too_long_in_lower_case))

        assert response.status_code == 200
        assert set(form_errors(response)) == {"email"}
        assert not User.objects.filter(role=Role.DISPATCHER).exists()

    def test_email_taken_in_another_case_shows_a_form_error(self, admin_client):
        make_user(email="iryna@example.com")

        response = admin_client.post(ADD_URL, new_user_form(email="Iryna@Example.com"))

        assert response.status_code == 200
        assert set(form_errors(response)) == {"email"}
        assert User.objects.filter(email="iryna@example.com").count() == 1
