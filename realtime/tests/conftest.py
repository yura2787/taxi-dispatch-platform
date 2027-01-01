"""
Service-wide test fixtures.

Only universal fixtures live here: an HTTP client for the app, a real Redis, a
controllable clock, a config read again from the environment, the key that signs access
tokens (accepted in every test) and a token that expires when the test says.
Domain fixtures (drivers, offers, ...) belong in the test module that needs them,
or in a ``conftest.py`` of a test subpackage once there is one.

A local fixture with the same name shadows the one defined here, so a test that
needs a differently configured object just overrides it locally.
"""

import importlib
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from redis.asyncio import Redis

from app import config
from app.auth import JwtAuthenticator, Principal, Role, set_jwt_authenticator
from app.clock import Clock
from app.keys import load_public_keys
from app.main import app
from app.ws import common


class FakeClock(Clock):
    """Server time that moves only when a test calls advance()."""

    def __init__(self):
        # Any realistic moment: 2026-01-01 00:00 UTC.
        self.wall_ms = 1_767_225_600_000
        self.mono = 1_000.0

    def now_ms(self) -> int:
        return self.wall_ms

    def monotonic(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.wall_ms += round(seconds * 1000)
        self.mono += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def reload_config(monkeypatch):
    """Re-imports config after the test changed the environment, then restores it."""
    yield lambda: importlib.reload(config)
    monkeypatch.undo()
    importlib.reload(config)


@pytest.fixture(scope="session")
def jwt_private_key() -> rsa.RSAPrivateKey:
    """The key that signs the access tokens of the tests, new on every run: the dev key
    in keys/ is never used. One for the whole run, as making a key is slow."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def jwt_public_key_path(jwt_private_key, tmp_path_factory) -> Path:
    """The PEM file of the public half, as the gateway gets it from Django's key pair."""
    path = tmp_path_factory.mktemp("jwt-keys") / "jwt_public.pem"
    path.write_bytes(
        jwt_private_key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    )
    return path


@pytest.fixture(autouse=True)
def accept_test_access_tokens(jwt_public_key_path) -> Iterator[None]:
    """The key of the tests in place of the configured one, which in the container is the
    dev key, and its tokens accepted without the lifespan, as after a startup."""
    # Not the shared `monkeypatch`: requested here, it would be set up before every other
    # fixture, and a test's patches would be undone only after the cleanup of them all.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config, "JWT_PUBLIC_KEY_PATHS", (str(jwt_public_key_path),))
        set_jwt_authenticator(JwtAuthenticator(load_public_keys(config.JWT_PUBLIC_KEY_PATHS)))
        yield
        set_jwt_authenticator(None)


@pytest.fixture
def token_lives(monkeypatch, clock):
    """Call it to make every token that of one user, expiring this many seconds from now.

    A stand-in for JwtAuthenticator, which reads the real clock and not FakeClock; it
    has its own tests (test_auth.py).
    """

    def set_lifetime(seconds: float, *, user_id: int = 1, role: Role = Role.DRIVER) -> None:
        principal = Principal(
            user_id=user_id, role=role, expires_at_ms=clock.now_ms() + round(seconds * 1000)
        )

        class ExpiringTokens:
            def authenticate(self, token: str) -> Principal:
                return principal

        monkeypatch.setattr(common, "get_authenticator", ExpiringTokens)

    return set_lifetime


@pytest.fixture
async def client():
    """HTTP client that calls the app in-process, without a server."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


def ensure_not_dev_db(client: Redis) -> None:
    """Fail the test instead of flushing DB 0, where the dev data lives."""
    # No DB in the URL means DB 0.
    db = client.connection_pool.connection_kwargs.get("db") or 0
    if db == 0:
        pytest.fail(
            f"Tests must not use Redis DB 0 (REDIS_URL={config.REDIS_URL}); "
            "run them with `make test`, which points them at DB 15."
        )


@pytest.fixture
async def redis():
    """Real Redis on REDIS_URL (DB 15), empty at the start and at the end of a test."""
    client = Redis.from_url(config.REDIS_URL)
    try:
        ensure_not_dev_db(client)
        await client.flushdb()
        yield client
        await client.flushdb()
    finally:
        await client.aclose()
