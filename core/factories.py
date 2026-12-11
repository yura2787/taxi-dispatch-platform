"""Project-wide object builders for tests.

Plain ``make_<model>(...)`` functions (not fixtures) with keyword-only arguments and
sensible defaults, so a test spells out only what matters to it. A test that builds
several objects, or one in a specific state, calls these; an object that just has
to exist is a fixture in ``conftest.py``.

They sit next to the project-wide ``conftest.py`` because users are needed by the
tests of every app.
"""

import itertools

from apps.accounts.models import Role, User
from apps.accounts.services import register_driver, register_passenger
from apps.drivers.models import DriverStatus

# Strong enough for the password validators, so a builder can never fail on them.
DEFAULT_PASSWORD = "Secret-pass-123"

_email_numbers = itertools.count(1)


def _unique_email():
    return f"user{next(_email_numbers)}@example.com"


def make_user(
    *,
    email=None,
    password=DEFAULT_PASSWORD,
    role=Role.PASSENGER,
    first_name="Olena",
    last_name="Koval",
    **extra,
):
    """A user created through the manager, as the app creates them.

    ``email`` defaults to a fresh unique address. No profile is made: a passenger or
    a driver as the app has them comes from ``make_passenger`` / ``make_driver``.
    """
    return User.objects.create_user(
        email=email or _unique_email(),
        password=password,
        role=role,
        first_name=first_name,
        last_name=last_name,
        **extra,
    )


def make_passenger(
    *,
    email=None,
    password=DEFAULT_PASSWORD,
    first_name="Olena",
    last_name="Koval",
    phone="+380501234567",
):
    """A passenger with a profile, made by the registration service."""
    return register_passenger(
        email=email or _unique_email(),
        password=password,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
    )


def make_driver(
    *,
    email=None,
    password=DEFAULT_PASSWORD,
    first_name="Taras",
    last_name="Melnyk",
    phone="+380671234567",
    status=DriverStatus.PENDING,
):
    """A driver with a profile in ``status``, made by the registration service."""
    user = register_driver(
        email=email or _unique_email(),
        password=password,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
    )
    if status != DriverStatus.PENDING:
        # Approval belongs to driver onboarding; a test just needs the end state.
        profile = user.driver_profile
        profile.status = status
        profile.save(update_fields=["status", "updated_at"])
    return user


def make_dispatcher(**kwargs):
    """A dispatcher: sees the live map, cannot enter the Django admin."""
    return make_user(role=Role.DISPATCHER, **kwargs)


def make_admin(*, email=None, password=DEFAULT_PASSWORD, **extra):
    """A superuser made the way ``createsuperuser`` makes one (role admin, staff)."""
    return User.objects.create_superuser(email=email or _unique_email(), password=password, **extra)
