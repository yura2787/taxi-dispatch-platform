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
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.accounts.tokens import RefreshToken
from factories import make_admin, make_driver, make_passenger


@pytest.fixture(autouse=True)
def _clear_cache():
    """An empty cache for every test: rate-limit counters left by one test must not
    refuse the requests of the next."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def api_client():
    """A DRF client without credentials."""
    return APIClient()


@pytest.fixture
def auth_client():
    """``auth_client(user)``: a DRF client with a real access token of ``user``.

    A real Bearer token rather than force_authenticate, so every test through it also
    exercises the token and the authentication.
    """

    def make_client(user):
        client = APIClient()
        access = RefreshToken.for_user(user).access_token
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        return client

    return make_client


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
