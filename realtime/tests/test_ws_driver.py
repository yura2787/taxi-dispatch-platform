"""Driver WebSocket endpoint end to end, through httpx-ws and a real Redis: handshake
and its close codes, real access tokens, the takeover by a second connection, disconnects,
every message type, limits, the token's expiry and renewal, Redis failures, a client
that stops reading and metrics.

The app runs in-process, in the test's event loop. Time that the checks depend on
comes from FakeClock; only the WebSocket timeouts are real, shortened to 0.05 s.
After every test the driver invariants (tests/invariants.py) must hold, and no task of a
connection may be left running.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import pytest
from httpx_ws import AsyncWebSocketSession, WebSocketDisconnect, aconnect_ws
from httpx_ws.transport import ASGIWebSocketTransport
from prometheus_client import REGISTRY
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.websockets import WebSocketDisconnect as StarletteWebSocketDisconnect
from starlette.websockets import WebSocketState

from app import config, redis_keys
from app.main import app
from app.schemas.ws import CloseCode
from app.services.drivers import DriverStore
from app.ws import driver
from app.ws.common import receive_raw
from app.ws.driver import DriverSession
from app.ws.manager import Connection, ConnectionRegistry
from tests.factories import make_access_token, make_driver_profile
from tests.invariants import assert_driver_invariants
from tests.waiting import tasks_left_since, until

DRIVER = 1
TOKEN = "dev:driver:1"
CENTRE = (48.2921, 25.9358)
KYIV = (50.4501, 30.5234)
# ~3 km north of the centre.
NORTH_3_KM = (48.3191, 25.9358)
SHORT_TIMEOUT_S = 0.05
# A token's life with room for the handshake and a few messages even on a slow machine.
ROOMY_LIFETIME_S = 0.5


@pytest.fixture(autouse=True)
def dev_auth(monkeypatch):
    monkeypatch.setattr(config, "DEV_AUTH", True)


@pytest.fixture
def store(redis) -> DriverStore:
    return DriverStore(redis)


@pytest.fixture
async def ws_app(redis, store, clock, monkeypatch) -> AsyncIterator[None]:
    """The app with its dependencies in app.state; the lifespan that would create them
    does not run under the test transport. At the end: no task of a connection still
    running, and the driver invariants hold."""
    dependencies = {
        "redis": redis,
        "drivers": store,
        "driver_connections": ConnectionRegistry(),
        "clock": clock,
    }
    for name, value in dependencies.items():
        monkeypatch.setattr(app.state, name, value, raising=False)
    tasks = asyncio.all_tasks()
    yield
    await until(lambda: not tasks_left_since(tasks))
    await assert_driver_invariants(redis)


@pytest.fixture
async def profile(redis) -> int:
    return await make_driver_profile(redis, driver_id=DRIVER)


@asynccontextmanager
async def connect() -> AsyncIterator[AsyncWebSocketSession]:
    """A driver WebSocket to the app in-process.

    Each connection gets its own transport, opened and closed inside the test: its
    task group cannot span a fixture's setup and teardown, which pytest-asyncio runs
    in different tasks. Leaving the block waits for the server-side handler to
    finish, cleanup included.
    """
    async with (
        ASGIWebSocketTransport(app=app) as transport,
        httpx.AsyncClient(transport=transport, base_url="http://test") as http,
        aconnect_ws("/rt/ws/driver", http) as ws,
    ):
        yield ws


async def receive(ws) -> dict:
    return await asyncio.wait_for(ws.receive_json(), timeout=2)


async def send(ws, message_type: str, **data) -> None:
    await ws.send_json({"type": message_type, "data": data})


async def auth(ws, token: str = TOKEN) -> dict:
    """Authenticate and return the state_snapshot data."""
    await send(ws, "auth", token=token)
    message = await receive(ws)
    assert message["type"] == "state_snapshot"
    return message["data"]


async def go_online(ws) -> dict:
    await send(ws, "go_online")
    message = await receive(ws)
    assert message["type"] == "state_snapshot"
    return message["data"]


async def send_location(ws, clock, place=CENTRE, **data) -> None:
    lat, lon = place
    fields = {"lat": lat, "lon": lon, "heading": 90.0, "speed": 10.0, "ts": clock.now_ms()}
    await send(ws, "location", **(fields | data))


async def sync(ws) -> None:
    """Ping and wait for the pong: every message sent before it has been handled."""
    await send(ws, "ping")
    assert await receive(ws) == {"type": "pong", "data": {}}


async def expect_error(ws, code: str) -> None:
    message = await receive(ws)
    assert message["type"] == "error", message
    assert message["data"]["code"] == code


async def expect_close(ws) -> int:
    with pytest.raises(WebSocketDisconnect) as exc_info:
        while True:
            await receive(ws)
    return exc_info.value.code


async def online_driver(ws, clock) -> None:
    """Authenticate, go online and send an accepted point in the centre."""
    await auth(ws)
    await go_online(ws)
    await send_location(ws, clock)
    await sync(ws)


async def drivers_near(redis, place=CENTRE, tariff="economy") -> list[int]:
    lat, lon = place
    found = await redis.geosearch(
        redis_keys.drivers_geo(tariff), longitude=lon, latitude=lat, radius=100, unit="m"
    )
    return [int(member) for member in found]


def sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def open_driver_connections() -> float:
    return sample("ws_connections", role="driver")


# ---------------------------------------------------------------------------
# Handshake
# ---------------------------------------------------------------------------


class TestHandshake:
    async def test_driver_goes_online_and_is_found_near_their_point(
        self, ws_app, redis, profile, clock
    ):
        async with connect() as ws:
            snapshot = await auth(ws)
            assert snapshot == {
                "status": "offline",
                "tariff": "economy",
                "in_zone": False,
                "position": None,
            }

            assert (await go_online(ws))["status"] == "available"
            await send_location(ws, clock)
            await sync(ws)

            assert await drivers_near(redis) == [DRIVER]

    async def test_reconnecting_driver_gets_their_last_position(self, ws_app, profile, clock):
        async with connect() as ws:
            await online_driver(ws, clock)

        async with connect() as ws:
            snapshot = await auth(ws)

        assert snapshot["status"] == "available"
        assert snapshot["in_zone"] is True
        assert snapshot["position"] == {
            "lat": CENTRE[0],
            "lon": CENTRE[1],
            "heading": 90.0,
            "speed": 10.0,
        }

    async def test_nothing_sent_in_time_closes_with_4408(self, ws_app, profile, monkeypatch):
        monkeypatch.setattr(config, "WS_AUTH_TIMEOUT_S", SHORT_TIMEOUT_S)

        async with connect() as ws:
            assert await expect_close(ws) == 4408

    @pytest.mark.parametrize(
        "first_message",
        [
            {"type": "ping", "data": {}},
            {"type": "auth", "data": {"token": "garbage"}},
            {"type": "auth", "data": {}},
        ],
        ids=["not-auth", "garbage-token", "no-token"],
    )
    async def test_bad_first_message_closes_with_4401(self, ws_app, profile, first_message):
        async with connect() as ws:
            await ws.send_json(first_message)

            assert await expect_close(ws) == 4401

    async def test_invalid_json_first_closes_with_4401(self, ws_app, profile):
        async with connect() as ws:
            await ws.send_text("{")

            assert await expect_close(ws) == 4401

    async def test_details_of_a_bad_auth_message_go_to_the_log_not_to_the_client(
        self, ws_app, profile, caplog
    ):
        # The client picks the field name; a close frame has no room for a long one.
        name = "x" * 200

        async with connect() as ws:
            await send(ws, "auth", token=TOKEN, **{name: 1})
            with pytest.raises(WebSocketDisconnect) as exc_info:
                await receive(ws)

        assert exc_info.value.code == 4401
        assert exc_info.value.reason == "invalid auth message"
        assert "invalid auth message: 'data.xxx" in caplog.text

    async def test_dev_tokens_are_refused_when_dev_auth_is_off(self, ws_app, profile, monkeypatch):
        monkeypatch.setattr(config, "DEV_AUTH", False)

        async with connect() as ws:
            await send(ws, "auth", token=TOKEN)

            assert await expect_close(ws) == 4401

    @pytest.mark.parametrize("role", ["passenger", "dispatcher", "admin"])
    async def test_other_roles_close_with_4403(self, ws_app, profile, role):
        # The id of a driver who may work: only the role is wrong.
        async with connect() as ws:
            await send(ws, "auth", token=f"dev:{role}:{DRIVER}")

            assert await expect_close(ws) == 4403

    async def test_driver_without_profile_closes_with_4403(self, ws_app):
        async with connect() as ws:
            await send(ws, "auth", token=TOKEN)

            assert await expect_close(ws) == 4403

    async def test_ineligible_driver_closes_with_4403(self, ws_app, redis):
        await make_driver_profile(redis, driver_id=DRIVER, eligible=False)

        async with connect() as ws:
            await send(ws, "auth", token=TOKEN)

            assert await expect_close(ws) == 4403

    async def test_closes_before_auth_are_counted_with_unknown_role(self, ws_app, profile):
        before = sample("ws_closes_total", role="unknown", code="4401")

        async with connect() as ws:
            await send(ws, "auth", token="garbage")
            await expect_close(ws)

        assert sample("ws_closes_total", role="unknown", code="4401") == before + 1

    async def test_open_connections_are_counted_after_auth(self, ws_app, profile):
        before = open_driver_connections()

        async with connect() as ws:
            await auth(ws)
            assert open_driver_connections() == before + 1

        assert open_driver_connections() == before


# ---------------------------------------------------------------------------
# Real access tokens
# ---------------------------------------------------------------------------


class TestDjangoTokens:
    """With DEV_AUTH off, as in production: only tokens signed by Django get in."""

    @pytest.fixture(autouse=True)
    def dev_auth(self, monkeypatch):
        monkeypatch.setattr(config, "DEV_AUTH", False)

    async def test_driver_goes_online(self, ws_app, profile, jwt_private_key):
        async with connect() as ws:
            await auth(ws, make_access_token(jwt_private_key, user_id=DRIVER))

            assert (await go_online(ws))["status"] == "available"

    @pytest.mark.parametrize("role", ["passenger", "dispatcher", "admin"])
    async def test_other_roles_close_with_4403(self, ws_app, profile, jwt_private_key, role):
        # The id of a driver who may work: only the role is wrong.
        token = make_access_token(jwt_private_key, user_id=DRIVER, role=role)

        async with connect() as ws:
            await send(ws, "auth", token=token)

            assert await expect_close(ws) == 4403

    async def test_longest_name_fits_the_message_limit(self, ws_app, profile, jwt_private_key):
        # 300 characters is the most Django allows, and an emoji takes the most bytes.
        token = make_access_token(jwt_private_key, user_id=DRIVER, name="\N{TAXI}" * 300)

        async with connect() as ws:
            await auth(ws, token)

    @pytest.mark.parametrize(
        ("claims", "code"),
        [
            ({"expires_in_s": -60}, 4410),
            ({"token_type": "refresh"}, 4401),
            ({"token_type": "refresh", "expires_in_s": -60}, 4401),
            ({"exp": 10**400}, 4401),
        ],
        ids=["expired", "refresh token", "expired refresh token", "exp out of range"],
    )
    async def test_unusable_token_closes_the_connection(
        self, ws_app, profile, jwt_private_key, claims, code
    ):
        async with connect() as ws:
            await send(
                ws, "auth", token=make_access_token(jwt_private_key, user_id=DRIVER, **claims)
            )

            assert await expect_close(ws) == code

    async def test_fresh_token_renews_the_connection(self, ws_app, profile, jwt_private_key):
        async with connect() as ws:
            await auth(ws, make_access_token(jwt_private_key, user_id=DRIVER))

            await send(ws, "auth", token=make_access_token(jwt_private_key, user_id=DRIVER))

            assert await receive(ws) == {"type": "auth_renewed", "data": {}}


# ---------------------------------------------------------------------------
# Second connection and disconnects
# ---------------------------------------------------------------------------


class TestConnectionLifecycle:
    async def test_second_connection_closes_the_first_with_4409(
        self, ws_app, redis, profile, clock
    ):
        first_online = asyncio.Event()

        async def first_phone() -> int:
            # A client of its own, as in reality: its transport lives in this task.
            async with connect() as first:
                await online_driver(first, clock)
                first_online.set()
                return await expect_close(first)

        first = asyncio.create_task(first_phone())
        await first_online.wait()

        async with connect() as second:
            await auth(second)

            # Leaving connect() waited for the first handler's cleanup, which ran with
            # a conn_id that is no longer the driver's: nothing was removed.
            assert await first == 4409
            assert await drivers_near(redis) == [DRIVER]

            clock.advance(2)
            await send_location(second, clock)
            await sync(second)
            assert await drivers_near(redis) == [DRIVER]

    async def test_messages_already_waiting_at_a_takeover_are_not_handled(
        self, ws_app, store, profile, monkeypatch
    ):
        go_online_now = store.go_online

        async def go_online_during_a_takeover(*args):
            app.state.driver_connections.register(DRIVER, Connection("newer"))
            return await go_online_now(*args)

        monkeypatch.setattr(store, "go_online", go_online_during_a_takeover)

        async with connect() as ws:
            await auth(ws)
            await send(ws, "go_online")
            # Already waiting when go_online is done.
            for _ in range(3):
                await send(ws, "ping")

            assert (await receive(ws))["data"]["status"] == "available"
            with pytest.raises(WebSocketDisconnect) as exc_info:
                await receive(ws)  # no pong
        assert exc_info.value.code == 4409

    async def test_disconnect_leaves_geo_but_keeps_the_driver_available(
        self, ws_app, redis, store, profile, clock
    ):
        before = open_driver_connections()
        async with connect() as ws:
            await online_driver(ws, clock)

        assert open_driver_connections() == before
        assert await drivers_near(redis) == []
        assert (await store.get_state(DRIVER)).status == "available"

    async def test_reconnect_and_a_point_return_the_driver_to_geo(
        self, ws_app, redis, profile, clock
    ):
        async with connect() as ws:
            await online_driver(ws, clock)
        clock.advance(5)

        async with connect() as ws:
            await auth(ws)
            await send_location(ws, clock)
            await sync(ws)

            assert await drivers_near(redis) == [DRIVER]

    @pytest.mark.parametrize("message_type", ["location", "go_online", "go_offline"])
    async def test_connection_taken_over_elsewhere_closes_with_4409(
        self, ws_app, redis, profile, clock, message_type
    ):
        # Another gateway instance bound the driver (stage 5 will tell this one directly).
        async with connect() as ws:
            await online_driver(ws, clock)
            await redis.hset(redis_keys.driver_state(DRIVER), "conn_id", "elsewhere")
            clock.advance(2)

            if message_type == "location":
                await send_location(ws, clock)
            else:
                await send(ws, message_type)

            assert await expect_close(ws) == 4409

    async def test_location_from_a_connection_taken_over_elsewhere_is_counted(
        self, ws_app, redis, profile, clock
    ):
        before = sample("location_updates_total", result="rejected_stale_connection")
        async with connect() as ws:
            await online_driver(ws, clock)
            await redis.hset(redis_keys.driver_state(DRIVER), "conn_id", "elsewhere")
            clock.advance(2)

            await send_location(ws, clock)
            await expect_close(ws)

        after = sample("location_updates_total", result="rejected_stale_connection")
        assert after == before + 1


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------


class TestMessages:
    async def test_ping_gets_pong(self, ws_app, profile):
        async with connect() as ws:
            await auth(ws)

            await sync(ws)

    async def test_binary_frame_is_handled_like_text(self, ws_app, profile):
        async with connect() as ws:
            await auth(ws)

            await ws.send_bytes(b'{"type": "ping", "data": {}}')

            assert (await receive(ws))["type"] == "pong"

    async def test_second_auth_is_an_error(self, ws_app, profile):
        async with connect() as ws:
            await auth(ws)

            await send(ws, "auth", token=TOKEN)

            await expect_error(ws, "already_authenticated")

    @pytest.mark.parametrize(
        ("raw", "code"),
        [
            ("{", "invalid_json"),
            ('{"type": "offer_response", "data": {}}', "unknown_type"),
            ('{"type": "ping", "data": {"x": 1}}', "invalid_message"),
        ],
    )
    async def test_bad_message_is_an_error_and_the_connection_lives(
        self, ws_app, profile, raw, code
    ):
        async with connect() as ws:
            await auth(ws)

            await ws.send_text(raw)

            await expect_error(ws, code)
            await sync(ws)

    async def test_go_offline_returns_a_snapshot(self, ws_app, redis, profile, clock):
        async with connect() as ws:
            await online_driver(ws, clock)

            await send(ws, "go_offline")

            assert (await receive(ws))["data"]["status"] == "offline"
            assert await drivers_near(redis) == []

    async def test_go_offline_while_offline_is_not_online_with_a_snapshot(self, ws_app, profile):
        async with connect() as ws:
            await auth(ws)

            await send(ws, "go_offline")

            await expect_error(ws, "not_online")
            assert (await receive(ws))["data"]["status"] == "offline"

    async def test_go_online_after_losing_eligibility_is_an_error(self, ws_app, redis, profile):
        async with connect() as ws:
            await auth(ws)
            await redis.hset(redis_keys.driver_profile(DRIVER), "eligible", 0)

            await send(ws, "go_online")

            await expect_error(ws, "not_eligible")

    @pytest.mark.parametrize("message_type", ["go_online", "go_offline"])
    async def test_status_change_during_a_trip_is_busy(
        self, ws_app, redis, profile, clock, message_type
    ):
        async with connect() as ws:
            await online_driver(ws, clock)
            # Stage 3 sets on_trip; until then it is written by hand.
            await redis.hset(redis_keys.driver_state(DRIVER), "status", "on_trip")
            await redis.zrem(redis_keys.drivers_geo("economy"), DRIVER)

            await send(ws, message_type)

            await expect_error(ws, "busy")


# ---------------------------------------------------------------------------
# Locations
# ---------------------------------------------------------------------------


class TestLocations:
    async def test_accepted_point_is_counted(self, ws_app, profile, clock):
        before = sample("location_updates_total", result="accepted")

        async with connect() as ws:
            await online_driver(ws, clock)

        assert sample("location_updates_total", result="accepted") == before + 1

    async def test_point_out_of_zone_is_accepted_but_not_offerable(
        self, ws_app, redis, store, profile, clock
    ):
        before = sample("location_updates_total", result="out_of_zone")
        async with connect() as ws:
            await online_driver(ws, clock)
            clock.advance(60)  # a long pause: no jump check

            await send_location(ws, clock, KYIV)
            await sync(ws)

            assert await drivers_near(redis) == []
            assert (await store.get_state(DRIVER)).in_zone is False
        assert sample("location_updates_total", result="out_of_zone") == before + 1

    async def test_point_from_offline_driver_is_not_online_with_a_snapshot(
        self, ws_app, profile, clock
    ):
        before = sample("location_updates_total", result="rejected_offline")
        async with connect() as ws:
            await auth(ws)

            await send_location(ws, clock)

            await expect_error(ws, "not_online")
            assert (await receive(ws))["type"] == "state_snapshot"
        assert sample("location_updates_total", result="rejected_offline") == before + 1

    async def test_driver_reaped_while_connected_learns_it_from_the_next_point(
        self, ws_app, store, profile, clock
    ):
        async with connect() as ws:
            await online_driver(ws, clock)
            clock.advance(config.DRIVER_SILENCE_S + 1)
            cutoff = clock.now_ms() - config.DRIVER_SILENCE_S * 1000
            assert await store.reap(DRIVER, cutoff) == "reaped"

            await send_location(ws, clock)

            await expect_error(ws, "not_online")
            assert (await receive(ws))["data"]["status"] == "offline"

    async def test_point_within_a_second_is_throttled_silently(self, ws_app, profile, clock):
        before = sample("location_updates_total", result="throttled")
        async with connect() as ws:
            await online_driver(ws, clock)
            clock.advance(0.5)

            await send_location(ws, clock)

            await sync(ws)  # the next reply is the pong: no error for a throttled point
        assert sample("location_updates_total", result="throttled") == before + 1

    @pytest.mark.parametrize(
        ("pause_s", "lag_ms", "place", "code", "result"),
        [
            # 3 km in 2 s.
            (2, 0, NORTH_3_KM, "location_jump", "rejected_jump"),
            # Recorded 20 s before it arrived.
            (30, 20_000, CENTRE, "location_stale", "rejected_stale"),
        ],
        ids=["jump", "stale"],
    )
    async def test_implausible_point_is_an_error_and_counted(
        self, ws_app, profile, clock, pause_s, lag_ms, place, code, result
    ):
        before = sample("location_updates_total", result=result)
        async with connect() as ws:
            await online_driver(ws, clock)
            clock.advance(pause_s)

            await send_location(ws, clock, place, ts=clock.now_ms() - lag_ms)

            await expect_error(ws, code)
        assert sample("location_updates_total", result=result) == before + 1

    async def test_point_older_than_the_previous_one_is_out_of_order(self, ws_app, profile, clock):
        async with connect() as ws:
            await online_driver(ws, clock)
            clock.advance(2)

            await send_location(ws, clock, ts=clock.now_ms() - 10_000)

            await expect_error(ws, "location_out_of_order")

    async def test_invalid_point_is_counted(self, ws_app, profile, clock):
        before = sample("location_updates_total", result="rejected_invalid")
        async with connect() as ws:
            await auth(ws)

            await send_location(ws, clock, heading=360)

            await expect_error(ws, "invalid_message")
        assert sample("location_updates_total", result="rejected_invalid") == before + 1

    async def test_point_without_heading_and_speed_is_accepted(self, ws_app, redis, profile, clock):
        async with connect() as ws:
            await auth(ws)
            await go_online(ws)

            await send_location(ws, clock, heading=None, speed=None)
            await sync(ws)

            assert await drivers_near(redis) == [DRIVER]


class TestLocationProcessingTime:
    """location_processing_seconds: only points that reached the Lua script count."""

    async def test_point_that_reached_redis_is_timed(
        self, ws_app, store, profile, clock, monkeypatch
    ):
        update_location = store.update_location

        async def slow_update_location(*args, **kwargs):
            clock.advance(0.004)  # Redis "takes" 4 ms
            return await update_location(*args, **kwargs)

        monkeypatch.setattr(store, "update_location", slow_update_location)
        count_before = sample("location_processing_seconds_count")
        sum_before = sample("location_processing_seconds_sum")

        async with connect() as ws:
            await online_driver(ws, clock)

        assert sample("location_processing_seconds_count") == count_before + 1
        assert sample("location_processing_seconds_sum") == pytest.approx(sum_before + 0.004)

    async def test_point_rejected_by_the_script_is_timed_too(self, ws_app, profile, clock):
        before = sample("location_processing_seconds_count")
        async with connect() as ws:
            await auth(ws)

            await send_location(ws, clock)  # offline: the script answers not_online

            await expect_error(ws, "not_online")
        assert sample("location_processing_seconds_count") == before + 1

    async def test_throttled_point_is_not_timed(self, ws_app, profile, clock):
        async with connect() as ws:
            await online_driver(ws, clock)
            before = sample("location_processing_seconds_count")
            assert before >= 1  # the point of online_driver was timed
            clock.advance(0.5)  # below the throttle interval: dropped before Redis

            await send_location(ws, clock)
            await sync(ws)

        assert sample("location_processing_seconds_count") == before

    async def test_point_rejected_by_the_filter_is_not_timed(self, ws_app, profile, clock):
        async with connect() as ws:
            await online_driver(ws, clock)
            before = sample("location_processing_seconds_count")
            assert before >= 1  # the point of online_driver was timed
            clock.advance(2)  # past the throttle, so the jump check stops the point

            await send_location(ws, clock, NORTH_3_KM)
            await expect_error(ws, "location_jump")

        assert sample("location_processing_seconds_count") == before

    async def test_point_lost_to_a_redis_error_is_not_timed(
        self, ws_app, store, profile, clock, monkeypatch
    ):
        # A failed script call closes with 1011 and is counted in ws_closes_total.
        before = sample("location_processing_seconds_count")
        async with connect() as ws:
            await auth(ws)
            monkeypatch.setattr(store, "update_location", redis_down)

            await send_location(ws, clock)

            assert await expect_close(ws) == 1011
        assert sample("location_processing_seconds_count") == before


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


class TestLimits:
    async def test_message_over_the_size_limit_closes_with_1009(self, ws_app, profile):
        async with connect() as ws:
            await auth(ws)

            await ws.send_text("x" * (config.WS_MAX_MESSAGE_BYTES + 1))

            assert await expect_close(ws) == 1009

    async def test_message_of_exactly_the_size_limit_is_read(self, ws_app, profile):
        async with connect() as ws:
            await auth(ws)
            padding = config.WS_MAX_MESSAGE_BYTES - len('{"type": "ping", "data": {}}')

            await ws.send_text('{"type": "ping", "data": {}}' + " " * padding)

            assert (await receive(ws))["type"] == "pong"

    async def test_flood_gets_one_rate_limited_error_then_1008(self, ws_app, profile):
        # FakeClock stands still, so no tokens come back during the flood.
        async with connect() as ws:
            await auth(ws)  # takes the first of WS_MSG_BURST tokens
            allowed = config.WS_MSG_BURST - 1
            for _ in range(allowed + config.WS_RATE_LIMIT_CLOSE_AFTER):
                await send(ws, "ping")

            replies = [(await receive(ws))["type"] for _ in range(allowed + 1)]

            assert replies == ["pong"] * allowed + ["error"]
            assert await expect_close(ws) == 1008

    async def test_idle_connection_closes_with_4000(self, ws_app, profile, monkeypatch):
        monkeypatch.setattr(config, "WS_IDLE_TIMEOUT_S", SHORT_TIMEOUT_S)

        async with connect() as ws:
            await auth(ws)

            assert await expect_close(ws) == 4000


# ---------------------------------------------------------------------------
# The token's expiry
# ---------------------------------------------------------------------------


class TestTokenExpiry:
    async def test_silent_connection_closes_with_4410(self, ws_app, profile, token_lives):
        token_lives(SHORT_TIMEOUT_S)

        async with connect() as ws:
            await auth(ws)

            assert await expect_close(ws) == 4410

    async def test_messages_do_not_put_the_expiry_off(self, ws_app, profile, token_lives):
        token_lives(SHORT_TIMEOUT_S)

        async def ping_forever(ws) -> None:
            while True:
                await send(ws, "ping")
                await asyncio.sleep(SHORT_TIMEOUT_S / 5)

        async with connect() as ws:
            await auth(ws)
            pings = asyncio.create_task(ping_forever(ws))

            code = await expect_close(ws)

            pings.cancel()
            # It may also have failed on the closed socket.
            await asyncio.gather(pings, return_exceptions=True)
        assert code == 4410

    async def test_idle_timeout_before_the_expiry_closes_with_4000(
        self, ws_app, profile, token_lives, monkeypatch
    ):
        token_lives(60)
        monkeypatch.setattr(config, "WS_IDLE_TIMEOUT_S", SHORT_TIMEOUT_S)

        async with connect() as ws:
            await auth(ws)

            assert await expect_close(ws) == 4000

    async def test_message_in_progress_is_finished_but_the_next_ones_are_not_handled(
        self, ws_app, store, profile, token_lives, monkeypatch
    ):
        token_lives(ROOMY_LIFETIME_S)
        go_online_now = store.go_online

        async def go_online_past_the_expiry(*args):
            await asyncio.sleep(ROOMY_LIFETIME_S)
            return await go_online_now(*args)

        monkeypatch.setattr(store, "go_online", go_online_past_the_expiry)

        async with connect() as ws:
            await auth(ws)
            await send(ws, "go_online")
            # Already waiting when the first one is done.
            for _ in range(3):
                await send(ws, "ping")

            assert (await receive(ws))["data"]["status"] == "available"
            with pytest.raises(WebSocketDisconnect) as exc_info:
                await receive(ws)  # no pong
        assert exc_info.value.code == 4410

    async def test_superseded_connection_with_an_expired_token_closes_with_4409(
        self, ws_app, store, profile, token_lives, monkeypatch
    ):
        # 4410 would make the old phone reconnect and push out the new one.
        token_lives(ROOMY_LIFETIME_S)
        go_online_now = store.go_online

        async def go_online_during_a_takeover(*args):
            await asyncio.sleep(ROOMY_LIFETIME_S)
            app.state.driver_connections.register(DRIVER, Connection("newer"))
            return await go_online_now(*args)

        monkeypatch.setattr(store, "go_online", go_online_during_a_takeover)

        async with connect() as ws:
            await auth(ws)
            await send(ws, "go_online")

            assert await expect_close(ws) == 4409

    async def test_expired_driver_leaves_geo_and_returns_with_a_new_token(
        self, ws_app, redis, store, profile, clock, token_lives
    ):
        token_lives(ROOMY_LIFETIME_S)
        async with connect() as ws:
            await online_driver(ws, clock)
            assert await drivers_near(redis) == [DRIVER]
            assert await expect_close(ws) == 4410

        assert await drivers_near(redis) == []
        assert (await store.get_state(DRIVER)).status == "available"

        clock.advance(5)
        token_lives(60)
        async with connect() as ws:
            assert (await auth(ws))["status"] == "available"
            await send_location(ws, clock)
            await sync(ws)
            assert await drivers_near(redis) == [DRIVER]


class TestTokenRenewal:
    async def test_renewed_connection_outlives_the_old_token(self, ws_app, profile, token_lives):
        token_lives(ROOMY_LIFETIME_S)
        async with connect() as ws:
            await auth(ws)
            token_lives(60)

            await send(ws, "auth", token="fresh")

            assert await receive(ws) == {"type": "auth_renewed", "data": {}}
            await asyncio.sleep(ROOMY_LIFETIME_S)
            await sync(ws)

    async def test_renewed_connection_closes_when_the_new_token_expires(
        self, ws_app, profile, token_lives
    ):
        token_lives(60)
        async with connect() as ws:
            await auth(ws)
            token_lives(SHORT_TIMEOUT_S)

            await send(ws, "auth", token="fresh")

            assert (await receive(ws))["type"] == "auth_renewed"
            assert await expect_close(ws) == 4410

    async def test_refused_token_is_an_error_and_the_old_expiry_stays(
        self, ws_app, profile, token_lives
    ):
        token_lives(ROOMY_LIFETIME_S)
        async with connect() as ws:
            await auth(ws)
            token_lives(60, user_id=DRIVER + 1)

            await send(ws, "auth", token="of another driver")

            assert await receive(ws) == {
                "type": "error",
                "data": {"code": "auth_failed", "message": "the token was not accepted"},
            }
            await sync(ws)
            assert await expect_close(ws) == 4410

    async def test_renewal_that_arrives_together_with_the_deadline_is_in_time(
        self, ws_app, profile, token_lives, monkeypatch
    ):
        async def receive_at_the_deadline(websocket):
            raw = await receive_raw(websocket)
            if '"auth"' in raw:
                # Block the event loop: the message and the timeout are ready at once.
                time.sleep(ROOMY_LIFETIME_S)
            return raw

        monkeypatch.setattr(driver, "receive_raw", receive_at_the_deadline)
        token_lives(ROOMY_LIFETIME_S)
        async with connect() as ws:
            await auth(ws)
            token_lives(60)

            await send(ws, "auth", token="fresh")

            assert (await receive(ws))["type"] == "auth_renewed"
            await sync(ws)

    async def test_renewal_changes_nothing_in_redis(
        self, ws_app, redis, profile, clock, token_lives
    ):
        token_lives(60)
        async with connect() as ws:
            await online_driver(ws, clock)
            state = await redis.hgetall(redis_keys.driver_state(DRIVER))

            await send(ws, "auth", token="fresh")

            assert (await receive(ws))["type"] == "auth_renewed"
            assert await redis.hgetall(redis_keys.driver_state(DRIVER)) == state
            assert await drivers_near(redis) == [DRIVER]


# ---------------------------------------------------------------------------
# Redis failures
# ---------------------------------------------------------------------------


async def redis_down(*args, **kwargs):
    raise RedisConnectionError("Redis is down")


class TestRedisFailures:
    async def test_redis_error_while_handling_a_message_closes_with_1011(
        self, ws_app, store, profile, monkeypatch, caplog
    ):
        async with connect() as ws:
            await auth(ws)
            monkeypatch.setattr(store, "go_online", redis_down)

            await send(ws, "go_online")

            with pytest.raises(WebSocketDisconnect) as exc_info:
                await receive(ws)

        assert exc_info.value.code == 1011
        # What went wrong inside is for our log, not for the client.
        assert exc_info.value.reason == "internal error"
        assert "Redis is down" in caplog.text

    async def test_redis_error_during_cleanup_is_only_logged(
        self, ws_app, store, profile, clock, monkeypatch, caplog
    ):
        before = open_driver_connections()
        async with connect() as ws:
            await auth(ws)
            monkeypatch.setattr(store, "disconnect", redis_down)

        assert open_driver_connections() == before
        assert "disconnect not recorded" in caplog.text


# ---------------------------------------------------------------------------
# A client that says nothing
# ---------------------------------------------------------------------------


class SilentSocket:
    """A driver on a stand-in socket: authenticates, then says nothing. Nothing ever
    arrives, not even a disconnect, so a receive left waiting would wait forever."""

    application_state = WebSocketState.CONNECTED
    client_state = WebSocketState.CONNECTED

    def __init__(self):
        self._frames = [json.dumps({"type": "auth", "data": {"token": TOKEN}})]
        self._never = asyncio.Event()
        self.waiting = asyncio.Event()
        self.closed_with: int | None = None

    async def accept(self) -> None:
        pass

    async def receive(self) -> dict:
        if not self._frames:
            self.waiting.set()
            await self._never.wait()
        return {"type": "websocket.receive", "text": self._frames.pop(0)}

    async def send_text(self, text: str) -> None:
        pass

    async def close(self, code: int, reason: str) -> None:
        self.closed_with = code


@pytest.mark.usefixtures("ws_app", "profile")
class TestTasksOfAConnection:
    """However a connection ends while waiting for a message, its receive and its wait
    for a takeover end with it."""

    async def run_session(self, store, clock, *, taken_over: bool = False) -> int | None:
        """Serve a silent driver until the session ends; returns the close code."""
        registry = app.state.driver_connections
        # Kept until the check: a task left waiting on something that nobody else holds
        # could be garbage collected first, and go unnoticed.
        socket = SilentSocket()
        session = DriverSession(socket, store, registry, clock)
        tasks = asyncio.all_tasks()
        run = asyncio.create_task(session.run())
        async with asyncio.timeout(2):
            if taken_over:
                await socket.waiting.wait()
                registry.register(DRIVER, Connection("newer"))
            await run
        await until(lambda: not tasks_left_since(tasks))
        return socket.closed_with

    async def test_end_after_an_idle_timeout(self, store, clock, monkeypatch):
        monkeypatch.setattr(config, "WS_IDLE_TIMEOUT_S", SHORT_TIMEOUT_S)

        assert await self.run_session(store, clock) == 4000

    async def test_end_when_the_token_expires(self, store, clock, token_lives):
        token_lives(ROOMY_LIFETIME_S)

        assert await self.run_session(store, clock) == 4410

    async def test_end_after_a_takeover(self, store, clock):
        assert await self.run_session(store, clock, taken_over=True) == 4409


# ---------------------------------------------------------------------------
# A client that stops reading
# ---------------------------------------------------------------------------


class StalledSocket:
    """A driver on a stand-in socket: authenticates, goes online, sends a point in the
    centre and a ping. Takes both snapshots, but not the pong: that send waits forever,
    as on a real link whose client stopped reading. So does the close frame, if
    `close_hangs`."""

    application_state = WebSocketState.CONNECTED
    client_state = WebSocketState.CONNECTED

    def __init__(self, clock, *, close_hangs: bool = False):
        lat, lon = CENTRE
        point = {"lat": lat, "lon": lon, "heading": 90.0, "speed": 10.0, "ts": clock.now_ms()}
        self._frames = [
            json.dumps({"type": message_type, "data": data})
            for message_type, data in [
                ("auth", {"token": TOKEN}),
                ("go_online", {}),
                ("location", point),
                ("ping", {}),
            ]
        ]
        self._close_hangs = close_hangs
        self.stalled = asyncio.Event()
        self.closed_with: int | None = None

    async def accept(self) -> None:
        pass

    async def receive(self) -> dict:
        return {"type": "websocket.receive", "text": self._frames.pop(0)}

    async def send_text(self, text: str) -> None:
        if json.loads(text)["type"] == "pong":
            self.stalled.set()
            await asyncio.Event().wait()

    async def close(self, code: int, reason: str) -> None:
        self.closed_with = code
        if self._close_hangs:
            await asyncio.Event().wait()


@pytest.fixture
def short_send_timeouts(monkeypatch):
    monkeypatch.setattr(config, "WS_SEND_TIMEOUT_S", SHORT_TIMEOUT_S)
    monkeypatch.setattr(config, "WS_CLOSE_TIMEOUT_S", SHORT_TIMEOUT_S)


@pytest.mark.usefixtures("ws_app", "profile", "short_send_timeouts")
class TestClientThatStopsReading:
    @pytest.mark.parametrize("close_hangs", [False, True], ids=["takes the close", "takes nothing"])
    async def test_is_closed_with_1013_and_leaves_nothing_behind(
        self, redis, store, clock, caplog, close_hangs
    ):
        registry = app.state.driver_connections
        connections = open_driver_connections()
        accepted = sample("location_updates_total", result="accepted")
        closes = sample("ws_closes_total", role="driver", code="1013")
        socket = StalledSocket(clock, close_hangs=close_hangs)

        async with asyncio.timeout(1):
            await DriverSession(socket, store, registry, clock).run()

        assert socket.closed_with == 1013
        assert sample("ws_closes_total", role="driver", code="1013") == closes + 1
        assert ("did not take the close frame in time" in caplog.text) is close_hangs
        # The point was accepted, so the driver was in the GEO set and had to leave it.
        assert sample("location_updates_total", result="accepted") == accepted + 1
        assert await drivers_near(redis) == []
        assert (await store.get_state(DRIVER)).status == "available"
        assert len(registry) == 0
        assert open_driver_connections() == connections

    async def test_is_closed_with_4409_if_taken_over_meanwhile(self, store, clock):
        # On 1013 the old client would reconnect and push out the newer connection.
        registry = app.state.driver_connections
        socket = StalledSocket(clock)
        session = asyncio.create_task(DriverSession(socket, store, registry, clock).run())
        newer = Connection("newer")

        async with asyncio.timeout(1):
            await socket.stalled.wait()
            registry.register(DRIVER, newer)
            await session

        assert socket.closed_with == 4409
        assert registry.get(DRIVER) is newer


# ---------------------------------------------------------------------------
# Closing
# ---------------------------------------------------------------------------


class ClientGoneWebSocket:
    """A socket whose client vanished just before the server's close frame."""

    application_state = WebSocketState.CONNECTED
    client_state = WebSocketState.CONNECTED

    async def close(self, code: int, reason: str) -> None:
        raise StarletteWebSocketDisconnect(1006)


async def test_close_tolerates_a_client_that_left_at_the_same_moment(store, clock):
    session = DriverSession(ClientGoneWebSocket(), store, ConnectionRegistry(), clock)

    await session._close(CloseCode.IDLE, "no messages for too long")


class ClientDisconnectedWebSocket:
    """A socket whose client is already gone: there is nobody to send a close frame to."""

    application_state = WebSocketState.CONNECTED
    client_state = WebSocketState.DISCONNECTED

    async def close(self, code: int, reason: str) -> None:
        raise AssertionError("close frame sent to a client that has already left")


async def test_close_after_the_client_left_only_counts_and_logs(store, clock, caplog):
    session = DriverSession(ClientDisconnectedWebSocket(), store, ConnectionRegistry(), clock)
    before = sample("ws_closes_total", role="unknown", code="4000")

    await session._close(CloseCode.IDLE, "no messages for too long")

    assert sample("ws_closes_total", role="unknown", code="4000") == before + 1
    assert "Closing driver WebSocket with 4000" in caplog.text
