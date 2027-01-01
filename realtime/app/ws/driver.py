"""WebSocket endpoint of drivers: /rt/ws/driver.

Life of a connection:
1. accept, then wait WS_AUTH_TIMEOUT_S for {"type": "auth"} (4408 / 4401 / 4410 /
   4403);
2. bind the driver to this connection in Redis (driver_connect), then register it,
   which tells an older connection of the same driver to close with 4409;
3. send state_snapshot, then serve messages until the client leaves, goes idle
   (4000), floods (1008), sends a too big message (1009), does not take what is sent
   within WS_SEND_TIMEOUT_S (1013), is superseded (4409) or its token expires (4410);
   an auth message with a fresh token puts the expiry off;
4. on the way out, take the driver out of the GEO sets, if this connection still
   owns them (driver_disconnect).

Every message first passes the size check and the rate limit, then is parsed.
"""

import asyncio
import logging
import math
import uuid
from typing import NoReturn

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from redis.exceptions import RedisError

from app import config
from app.auth import Principal, Role
from app.clock import Clock
from app.metrics import (
    LOCATION_PROCESSING,
    LOCATION_UPDATES,
    WS_CONNECTIONS,
    LocationResult,
)
from app.schemas.ws import (
    AuthMessage,
    AuthRenewedMessage,
    CloseCode,
    ErrorCode,
    ErrorMessage,
    GoOfflineMessage,
    GoOnlineMessage,
    InvalidMessage,
    LocationData,
    LocationMessage,
    PingMessage,
    PongMessage,
    StateSnapshotMessage,
    parse_message,
)
from app.services.drivers import DriverProfile, DriverStore, LocationUpdate, Outcome
from app.services.locations import Location, LocationFilter, Verdict
from app.ws.common import (
    SHARED_ERROR_TEXT,
    RenewalRefused,
    WsClose,
    authenticate,
    close_socket,
    receive_raw,
    renewed_principal,
    send_text,
    token_deadline,
)
from app.ws.limits import RateVerdict, TokenBucket
from app.ws.manager import Connection, ConnectionRegistry

logger = logging.getLogger(__name__)

router = APIRouter()

_ALLOWED_ROLES = frozenset({Role.DRIVER})

_REJECTIONS = {
    Verdict.OUT_OF_ORDER: (LocationResult.REJECTED_OUT_OF_ORDER, ErrorCode.LOCATION_OUT_OF_ORDER),
    Verdict.STALE: (LocationResult.REJECTED_STALE, ErrorCode.LOCATION_STALE),
    Verdict.JUMP: (LocationResult.REJECTED_JUMP, ErrorCode.LOCATION_JUMP),
}

_ERROR_TEXT = {
    **SHARED_ERROR_TEXT,
    ErrorCode.NOT_ONLINE: "the driver is offline; send go_online first",
    ErrorCode.NOT_ELIGIBLE: "the driver may not go online",
    ErrorCode.BUSY: "not possible during an offer or a trip",
    ErrorCode.LOCATION_STALE: "the point is too old",
    ErrorCode.LOCATION_OUT_OF_ORDER: "the point is older than the previous one",
    ErrorCode.LOCATION_JUMP: "the point is too far from the previous one",
}


@router.websocket("/rt/ws/driver")
async def driver_websocket(websocket: WebSocket) -> None:
    state = websocket.app.state
    session = DriverSession(websocket, state.drivers, state.driver_connections, state.clock)
    await session.run()


class DriverSession:
    """One driver WebSocket connection, from accept to cleanup."""

    def __init__(
        self,
        websocket: WebSocket,
        store: DriverStore,
        registry: ConnectionRegistry,
        clock: Clock,
    ):
        self._websocket = websocket
        self._store = store
        self._registry = registry
        self._clock = clock
        self._rate = TokenBucket(clock)
        self._role = "unknown"
        # Set by a successful handshake.
        self._principal: Principal | None = None
        self._driver_id = 0
        self._profile: DriverProfile | None = None
        self._connection: Connection | None = None
        self._locations: LocationFilter | None = None
        self._token_deadline = math.inf

    async def run(self) -> None:
        await self._websocket.accept()
        try:
            await self._handshake()
            await self._serve()
        except WsClose as close:
            await self._close(close.code, close.reason, close.detail)
        except WebSocketDisconnect:
            pass  # the client left; nothing to tell it
        except RedisError as exc:
            # Without Redis the driver's state cannot be kept; the client reconnects.
            await self._close(CloseCode.INTERNAL_ERROR, "internal error", f"Redis error: {exc}")
        finally:
            await self._cleanup()

    # ------------------------------------------------------------------
    # Handshake
    # ------------------------------------------------------------------

    async def _handshake(self) -> None:
        principal = await authenticate(
            self._websocket, self._rate, roles=_ALLOWED_ROLES, parse=parse_message
        )
        self._set_principal(principal)

        driver_id = principal.user_id
        profile = await self._store.get_profile(driver_id)
        if profile is None or not profile.may_go_online:
            raise WsClose(CloseCode.FORBIDDEN, f"driver {driver_id} may not work")

        # Redis first, then the registry: the old connection's cleanup must already
        # see a foreign conn_id, or it would take the driver out of the GEO sets.
        connection = Connection(str(uuid.uuid4()))
        state = await self._store.connect(driver_id, connection.conn_id)
        self._registry.register(driver_id, connection)

        self._driver_id, self._profile, self._connection = driver_id, profile, connection
        self._role = Role.DRIVER
        WS_CONNECTIONS.labels(self._role).inc()
        # The last point in Redis: older buffered points and jumps are caught from the
        # very first point of this connection.
        last = state.position.as_accepted_point() if state.position else None
        self._locations = LocationFilter(self._clock, last=last)
        logger.info("Driver %d connected (%s)", driver_id, connection.conn_id)
        await self._send(StateSnapshotMessage.build(state, profile_tariff=profile.tariff))

    def _set_principal(self, principal: Principal) -> None:
        self._principal = principal
        self._token_deadline = token_deadline(principal, self._clock)

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------

    async def _serve(self) -> None:
        superseded = asyncio.create_task(self._connection.wait_superseded())
        try:
            while True:
                raw = await self._next_message(superseded)
                verdict = self._rate.take()
                if verdict is RateVerdict.ALLOW:
                    await self._handle(raw)
                elif verdict is RateVerdict.WARN:
                    await self._error(ErrorCode.RATE_LIMITED)
                elif verdict is RateVerdict.CLOSE:
                    raise WsClose(CloseCode.POLICY_VIOLATION, "too many messages")
        finally:
            superseded.cancel()

    async def _next_message(self, superseded: asyncio.Task) -> str | bytes:
        """The next message, or WsClose if the connection must end before it comes.

        A message being handled is never interrupted: a takeover and the token's expiry
        are noticed only here, between messages. If a takeover lands mid-message, the
        Lua scripts answer stale_connection anyway.
        """
        # Also before waiting: with a message always ready, the wait alone would never
        # end for another reason.
        remaining = self._token_deadline - asyncio.get_running_loop().time()
        if self._connection.superseded or remaining <= 0:
            self._raise_ended()

        receive = asyncio.create_task(self._receive())
        done, _ = await asyncio.wait(
            {receive, superseded},
            timeout=min(config.WS_IDLE_TIMEOUT_S, remaining),
            return_when=asyncio.FIRST_COMPLETED,
        )
        # A message that has arrived is handled first, even at the very deadline.
        if receive in done:
            return receive.result()
        receive.cancel()
        if self._connection.superseded or remaining <= config.WS_IDLE_TIMEOUT_S:
            self._raise_ended()
        raise WsClose(CloseCode.IDLE, "no messages for too long")

    def _raise_ended(self) -> NoReturn:
        """The connection was taken over or its token expired, or both at once.

        The takeover comes first: on 4410 the client reconnects, and an old connection
        that did so would push out the newer one.
        """
        if self._connection.superseded:
            raise WsClose(CloseCode.SUPERSEDED, "a newer connection of this driver opened")
        raise WsClose(CloseCode.TOKEN_EXPIRED, "token expired")

    async def _handle(self, raw: str | bytes) -> None:
        try:
            message = parse_message(raw)
        except InvalidMessage as exc:
            if exc.message_type == "location":
                LOCATION_UPDATES.labels(LocationResult.REJECTED_INVALID).inc()
            await self._send(ErrorMessage.build(exc.code, exc.message))
            return

        match message:
            case LocationMessage():
                await self._location(message.data)
            case PingMessage():
                await self._send(PongMessage())
            case GoOnlineMessage():
                await self._go_online()
            case GoOfflineMessage():
                await self._go_offline()
            case AuthMessage():
                await self._renew(message.data.token)

    async def _renew(self, token: str) -> None:
        """Only the expiry changes: the driver, conn_id and state in Redis stay."""
        try:
            principal = renewed_principal(self._principal, token)
        except RenewalRefused as refused:
            await self._error(refused.code)
            return
        self._set_principal(principal)
        await self._send(AuthRenewedMessage())

    async def _go_online(self) -> None:
        outcome = await self._store.go_online(
            self._driver_id, self._connection.conn_id, self._clock.now_ms()
        )
        if outcome is Outcome.OK:
            logger.info("Driver %d is online", self._driver_id)
            await self._send_snapshot()
        elif outcome is Outcome.NOT_ELIGIBLE:
            await self._error(ErrorCode.NOT_ELIGIBLE)
        elif outcome is Outcome.BUSY:
            await self._error(ErrorCode.BUSY)
        else:
            self._raise_stale(outcome)

    async def _go_offline(self) -> None:
        outcome = await self._store.go_offline(self._driver_id, self._connection.conn_id)
        if outcome is Outcome.OK:
            logger.info("Driver %d is offline", self._driver_id)
            await self._send_snapshot()
        elif outcome is Outcome.NOT_ONLINE:
            await self._not_online()
        elif outcome is Outcome.BUSY:
            await self._error(ErrorCode.BUSY)
        else:
            self._raise_stale(outcome)

    async def _location(self, data: LocationData) -> None:
        started = self._clock.monotonic()
        decision = self._locations.check(Location(lat=data.lat, lon=data.lon, ts=data.ts))
        if decision.verdict is Verdict.THROTTLED:
            # Normal for a phone sending a bit too often: counted, not answered.
            LOCATION_UPDATES.labels(LocationResult.THROTTLED).inc()
            return
        if decision.verdict in _REJECTIONS:
            result, code = _REJECTIONS[decision.verdict]
            LOCATION_UPDATES.labels(result).inc()
            await self._error(code)
            return

        update = LocationUpdate(
            point=decision.point, heading=data.heading, speed=data.speed, in_zone=decision.in_zone
        )
        outcome = await self._store.update_location(
            self._driver_id, self._connection.conn_id, update
        )
        # Observed only here, see LOCATION_PROCESSING; a Redis error closes with 1011.
        LOCATION_PROCESSING.observe(self._clock.monotonic() - started)
        if outcome is Outcome.OK:
            self._locations.commit(decision)
            in_zone = decision.in_zone
            LOCATION_UPDATES.labels(
                LocationResult.ACCEPTED if in_zone else LocationResult.OUT_OF_ZONE
            ).inc()
        elif outcome is Outcome.NOT_ONLINE:
            LOCATION_UPDATES.labels(LocationResult.REJECTED_OFFLINE).inc()
            await self._not_online()
        else:
            LOCATION_UPDATES.labels(LocationResult.REJECTED_STALE_CONNECTION).inc()
            self._raise_stale(outcome)

    async def _not_online(self) -> None:
        # The reaper may have taken the driver offline while this connection stayed
        # open, and it cannot tell the client (stage 5). The snapshot does.
        await self._error(ErrorCode.NOT_ONLINE)
        await self._send_snapshot()

    def _raise_stale(self, outcome: Outcome) -> NoReturn:
        # The only outcome left once a caller has handled the others.
        assert outcome is Outcome.STALE_CONNECTION, f"unexpected script outcome {outcome}"
        # Another connection (e.g. on another gateway instance) owns the driver now.
        raise WsClose(CloseCode.SUPERSEDED, "the driver is connected elsewhere")

    # ------------------------------------------------------------------
    # I/O
    # ------------------------------------------------------------------

    async def _receive(self) -> str | bytes:
        return await receive_raw(self._websocket)

    async def _send(self, message: BaseModel) -> None:
        """Send, or close with 1013 if the client does not take it in time.

        Every send of the session goes through here. A takeover and the token's expiry
        are not noticed during a send, so without the limit a client that stops reading
        would outlive both.
        """
        try:
            await send_text(
                self._websocket,
                message.model_dump_json(),
                too_slow="the client does not take what is sent",
            )
        except WsClose:
            # 4409 if taken over meanwhile: a client that gets 1013 reconnects, and would
            # push out the newer connection.
            if self._connection.superseded:
                self._raise_ended()
            raise

    async def _send_snapshot(self) -> None:
        state = await self._store.get_state(self._driver_id)
        await self._send(StateSnapshotMessage.build(state, profile_tariff=self._profile.tariff))

    async def _error(self, code: ErrorCode) -> None:
        await self._send(ErrorMessage.build(code, _ERROR_TEXT[code]))

    async def _close(self, code: CloseCode, reason: str, detail: str | None = None) -> None:
        await close_socket(
            self._websocket,
            code,
            reason,
            detail,
            role=self._role,
            endpoint="driver",
            who=f"driver {self._driver_id or '?'}",
        )

    async def _cleanup(self) -> None:
        if self._connection is None:
            return  # never got past the handshake
        self._registry.unregister(self._driver_id, self._connection)
        try:
            outcome = await self._store.disconnect(self._driver_id, self._connection.conn_id)
        except RedisError as exc:
            # The driver may stay in a GEO set without a connection: the reaper takes
            # them offline within DRIVER_SILENCE_S + REAPER_INTERVAL_S.
            logger.warning("Driver %d disconnect not recorded: %s", self._driver_id, exc)
        else:
            logger.info("Driver %d disconnected (%s)", self._driver_id, outcome)
        finally:
            WS_CONNECTIONS.labels(self._role).dec()
