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

    ``email`` defaults to a fresh unique address. No profile is made: passengers and
    drivers with their profiles come from the registration builders.
    """
    return User.objects.create_user(
        email=email or _unique_email(),
        password=password,
        role=role,
        first_name=first_name,
        last_name=last_name,
        **extra,
    )


def make_dispatcher(**kwargs):
    """A dispatcher: sees the live map, cannot enter the Django admin."""
    return make_user(role=Role.DISPATCHER, **kwargs)


def make_admin(*, email=None, password=DEFAULT_PASSWORD, **extra):
    """A superuser made the way ``createsuperuser`` makes one (role admin, staff)."""
    return User.objects.create_superuser(email=email or _unique_email(), password=password, **extra)
