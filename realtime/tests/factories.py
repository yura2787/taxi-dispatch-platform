"""Builders of test data: ``make_<thing>(...)`` with keyword-only arguments and
sensible defaults, so a test spells out only what matters to it."""

import time
import uuid
from collections.abc import Container

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from redis.asyncio import Redis

from app import redis_keys
from app.keys import key_id
from app.services.drivers import DriverStore, LocationUpdate, Outcome
from app.services.locations import AcceptedPoint, in_service_area

# Central Square, Chernivtsi.
CENTRE = (48.2921, 25.9358)
# 2026-01-01 00:00 UTC, the start of FakeClock.
NOW_MS = 1_767_225_600_000


async def make_driver_profile(
    redis: Redis,
    *,
    driver_id: int = 1,
    eligible: bool = True,
    tariff: str = "economy",
    name: str = "Taras Melnyk",
    car: str = "Skoda Octavia",
    color: str = "white",
    plate: str = "CE 1234 AA",
    rating: float = 4.9,
) -> int:
    """Write a driver profile the way Django will (stage 2); returns the driver id."""
    await redis.hset(
        redis_keys.driver_profile(driver_id),
        mapping={
            "eligible": int(eligible),
            "tariff": tariff,
            "name": name,
            "car": car,
            "color": color,
            "plate": plate,
            "rating": rating,
        },
    )
    return driver_id


async def make_live_driver(
    redis: Redis,
    store: DriverStore,
    *,
    driver_id: int = 1,
    place: tuple[float, float] | None = CENTRE,
    tariff: str = "economy",
    heading: float | None = 90.0,
    connected: bool = True,
    now_ms: int = NOW_MS,
) -> int:
    """An online driver, put into that state by the real scripts (connect, go_online,
    a point, and a disconnect if not connected), so the data is always what the
    gateway writes. place=None: online without a point yet. Returns the driver id."""
    await make_driver_profile(redis, driver_id=driver_id, tariff=tariff)
    conn_id = f"conn-{driver_id}"
    await store.connect(driver_id, conn_id)
    assert await store.go_online(driver_id, conn_id, now_ms) is Outcome.OK
    if place is not None:
        lat, lon = place
        point = AcceptedPoint(lat=lat, lon=lon, ts=now_ms, server_ms=now_ms)
        update = LocationUpdate(
            point=point, heading=heading, speed=None, in_zone=in_service_area(point)
        )
        assert await store.update_location(driver_id, conn_id, update) is Outcome.OK
    if not connected:
        assert await store.disconnect(driver_id, conn_id) is Outcome.OK
    return driver_id


def make_access_token(
    private_key: RSAPrivateKey,
    *,
    user_id: object = 1,
    role: object = "driver",
    expires_in_s: int = 900,
    kid: str | None = None,
    headers: dict | None = None,
    without: Container[str] = (),
    **claims: object,
) -> str:
    """An access token exactly as Django issues it (core/apps/accounts/tokens.py).

    `kid` defaults to that of the key; `headers` and `claims` add to or replace the
    usual ones, a header of None is left out, and so are the claims in `without`. Times
    are real, not FakeClock's: the check of a token reads the system clock.
    """
    now = int(time.time())
    payload = {
        "token_type": "access",
        "exp": now + expires_in_s,
        "iat": now,
        "jti": uuid.uuid4().hex,
        "user_id": user_id,
        "role": role,
        "name": "Taras Melnyk",
        "iss": "rideflow-core",
        "aud": "rideflow",
        **claims,
    }
    if kid is None:
        kid = key_id(private_key.public_key())
    header = {"kid": kid, **(headers or {})}
    return jwt.encode(
        {name: value for name, value in payload.items() if name not in without},
        private_key,
        algorithm="RS256",
        headers={name: value for name, value in header.items() if value is not None},
    )
