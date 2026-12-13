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

import os

import pytest
from django.core.cache import cache
from django.core.cache.backends.redis import RedisCache
from redis import Redis
from rest_framework.test import APIClient

from apps.accounts.tokens import RefreshToken
from factories import make_admin, make_driver, make_passenger

# A real Redis for what LocMemCache cannot show (requests racing each other): DB 15,
# as in realtime's tests. The Compose network's by default (`make test`); CI sets it.
TEST_REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/15")
# realtime's tests may use DB 15 at the same time: only keys under this prefix are
# ever removed, never the whole DB.
TEST_KEY_PREFIX = "core-tests"
# Dev data of realtime (0) and Django's own cache (1).
DEV_REDIS_DBS = {0, 1}


def ensure_test_redis_db(url):
    """Fail the test instead of touching a Redis DB that holds dev data."""
    # No DB in the URL means DB 0.
    db = Redis.from_url(url).connection_pool.connection_kwargs.get("db") or 0
    if db in DEV_REDIS_DBS:
        pytest.fail(
            f"Tests must not use Redis DB {db} (REDIS_URL={url}): it holds dev data. "
            "Point REDIS_URL at DB 15."
        )


@pytest.fixture(autouse=True)
def _clear_cache():
    """An empty cache for every test: rate-limit counters left by one test must not
    refuse the requests of the next."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def redis_cache():
    """Django's RedisCache on a real Redis (TEST_REDIS_URL), as the app runs in
    production. Starts and ends with no keys of its own."""
    ensure_test_redis_db(TEST_REDIS_URL)
    client = Redis.from_url(TEST_REDIS_URL)
    real_cache = RedisCache(TEST_REDIS_URL, {"KEY_PREFIX": TEST_KEY_PREFIX})

    def remove_own_keys():
        for key in client.scan_iter(f"{TEST_KEY_PREFIX}:*"):
            client.delete(key)

    remove_own_keys()
    try:
        yield real_cache
    finally:
        remove_own_keys()
        client.close()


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
