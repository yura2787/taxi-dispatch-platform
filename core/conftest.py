"""
Project-wide test fixtures.

Only universal fixtures live here: API clients, users and Redis.
Domain fixtures (orders, drivers, tariffs, ...) belong in each app's
``tests/conftest.py``.

An app-local fixture with the same name shadows the one defined here, so a test
that needs a specific user or a richer object just overrides it locally.

Objects a test builds several of, or at a specific moment, come from
``make_<model>(...)`` functions in ``factories.py`` rather than from fixtures.
"""

import pytest
from rest_framework.test import APIClient

from factories import make_admin, make_driver, make_passenger


@pytest.fixture
def api_client():
    """A DRF client without credentials."""
    return APIClient()


@pytest.fixture
def admin_user(db):
    """A superuser with role admin (shadows pytest-django's own ``admin_user``)."""
    return make_admin()


@pytest.fixture
def passenger(db):
    """A registered passenger with a profile."""
    return make_passenger()


@pytest.fixture
def driver(db):
    """A registered driver with a pending profile."""
    return make_driver()
