"""WebSocket endpoint of the dispatcher map: /rt/ws/dispatcher.

Not the dispatcher process (app.dispatcher): this is the map page of a dispatcher
or an admin.

Life of a connection:
1. accept, then wait WS_AUTH_TIMEOUT_S for {"type": "auth"} (4408 / 4401 / 4410 /
   4403 for a role other than dispatcher and admin);
2. subscribe to the snapshot broadcaster (1013 above DISPATCHER_MAX_CONNECTIONS); the
   first dispatcher_snapshot comes at once, from the broadcaster;
3. send every snapshot the slot hands out and answer ping, until the client leaves,
   goes idle (4000), floods (1008), sends a too big message (1009), does not take what
   is sent within DISPATCHER_SEND_TIMEOUT_S (1013) or its token expires (4410);
   an auth message with a fresh token puts the expiry off;
4. on the way out, unsubscribe.

A slow page never slows the others: the broadcaster only fills its slot (the latest
snapshot wins), and only this session's task sends on its socket.

Several tabs of one user are fine: there is no takeover (4409) here. The page changes
nothing in Redis; it only watches.
"""

import asyncio
import logging
import math

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app import config
from app.auth import Principal, Role
from app.clock import Clock
from app.metrics import WS_CONNECTIONS
from app.schemas.dispatcher import parse_dispatcher_message
from app.schemas.ws import (
    AuthMessage,
    AuthRenewedMessage,
    CloseCode,
    ErrorCode,
    ErrorMessage,
    InvalidMessage,
    PingMessage,
    PongMessage,
)
from app.ws.broadcaster import SnapshotBroadcaster, SnapshotSlot, TooManySubscribers
from app.ws.common import (
    SHARED_ERROR_TEXT,
    RenewalRefused,
    WsClose,
    authenticate,
    close_socket,
    receive_raw,
    renewed_principal,
    token_deadline,
)
from app.ws.limits import RateVerdict, TokenBucket

logger = logging.getLogger(__name__)

router = APIRouter()

_ALLOWED_ROLES = frozenset({Role.DISPATCHER, Role.ADMIN})


@router.websocket("/rt/ws/dispatcher")
async def dispatcher_websocket(websocket: WebSocket) -> None:
    state = websocket.app.state
    session = DispatcherSession(websocket, state.snapshots, state.clock)
    await session.run()


class DispatcherSession:
    """One dispatcher map page, from accept to cleanup."""

    def __init__(self, websocket: WebSocket, broadcaster: SnapshotBroadcaster, clock: Clock):
        self._websocket = websocket
        self._broadcaster = broadcaster
        self._clock = clock
        self._rate = TokenBucket(clock)
        self._role = "unknown"
        # Set by a successful handshake.
        self._principal: Principal | None = None
        self._user_id = 0
        self._counted = False
        self._slot: SnapshotSlot | None = None
        self._token_deadline = math.inf

    @property
    def _who(self) -> str:
        """The user for the log, e.g. "dispatcher 7"; "unknown ?" before auth."""
        return f"{self._role} {self._user_id or '?'}"

    async def run(self) -> None:
        await self._websocket.accept()
        try:
            slot = await self._handshake()
            await self._serve(slot)
        except WsClose as close:
            await self._close(close.code, close.reason, close.detail)
        except WebSocketDisconnect:
            pass  # the page was closed (also mid-send); nothing to tell it
        except Exception:
            # A bug, not a client: counted and logged like any close, never silent.
            logger.exception("Dispatcher map session of %s failed", self._who)
            await self._close(CloseCode.INTERNAL_ERROR, "internal error")
        finally:
            self._cleanup()

    # ------------------------------------------------------------------
    # Handshake
    # ------------------------------------------------------------------

    async def _handshake(self) -> SnapshotSlot:
        principal = await authenticate(
            self._websocket, self._rate, roles=_ALLOWED_ROLES, parse=parse_dispatcher_message
        )
        self._set_principal(principal)
        self._user_id = principal.user_id
        self._role = principal.role
        WS_CONNECTIONS.labels(self._role).inc()
        # Own flag: there is no driver Connection here to tell a finished handshake.
        self._counted = True
        # Logged here, so every "closed" below has its "opened", a refusal included.
        logger.info("Dispatcher map opened by %s", self._who)
        try:
            self._slot = self._broadcaster.subscribe()
        except TooManySubscribers:
            raise WsClose(CloseCode.TRY_AGAIN_LATER, "too many dispatcher connections") from None
        return self._slot

    def _set_principal(self, principal: Principal) -> None:
        self._principal = principal
        self._token_deadline = token_deadline(principal, self._clock)

    # ------------------------------------------------------------------
    # Serving
    # ------------------------------------------------------------------

    async def _serve(self, slot: SnapshotSlot) -> None:
        """Send snapshots and answer messages until the connection ends.

        Two things are awaited at once: the client's next message and the next
        snapshot. The receive task lives across wake-ups: a snapshot wakes the session
        but never cancels it, or a message on its way in could be lost. The idle
        deadline is absolute and moves only with the client's messages: snapshots wake
        the session every interval, and a timeout restarted on each wake-up would never
        fire.

        The order after a wake-up matters: first the message that has arrived, then the
        deadlines, only then the snapshot. Once the token has expired, the page gets no
        more positions of drivers.
        """
        loop = asyncio.get_running_loop()
        idle_deadline = loop.time() + config.WS_IDLE_TIMEOUT_S
        receive: asyncio.Task[str | bytes] | None = None
        snapshot: asyncio.Task[str] | None = None
        try:
            while True:
                if receive is None:
                    receive = asyncio.create_task(receive_raw(self._websocket))
                if snapshot is None:
                    snapshot = asyncio.create_task(slot.wait())
                remaining = min(idle_deadline, self._token_deadline) - loop.time()
                done, _ = await asyncio.wait(
                    {receive, snapshot},
                    timeout=max(remaining, 0),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if receive in done:
                    # Raises WebSocketDisconnect (the page closed) or WsClose (1009).
                    raw = receive.result()
                    receive = None
                    idle_deadline = loop.time() + config.WS_IDLE_TIMEOUT_S
                    await self._on_message(raw)
                now = loop.time()
                if now >= self._token_deadline:
                    raise WsClose(CloseCode.TOKEN_EXPIRED, "token expired")
                if now >= idle_deadline:
                    raise WsClose(CloseCode.IDLE, "no messages for too long")
                if snapshot in done:
                    text = snapshot.result()
                    snapshot = None
                    await self._send_text(text)
        finally:
            for task in (receive, snapshot):
                if task is not None:
                    task.cancel()
            await asyncio.gather(
                *(task for task in (receive, snapshot) if task is not None),
                return_exceptions=True,
            )

    async def _on_message(self, raw: str | bytes) -> None:
        verdict = self._rate.take()
        if verdict is RateVerdict.WARN:
            await self._error(ErrorCode.RATE_LIMITED)
        elif verdict is RateVerdict.CLOSE:
            raise WsClose(CloseCode.POLICY_VIOLATION, "too many messages")
        elif verdict is RateVerdict.ALLOW:
            await self._handle(raw)

    async def _handle(self, raw: str | bytes) -> None:
        try:
            message = parse_dispatcher_message(raw)
        except InvalidMessage as exc:
            await self._send_text(ErrorMessage.build(exc.code, exc.message).model_dump_json())
            return
        match message:
            case PingMessage():
                await self._send_text(PongMessage().model_dump_json())
            case AuthMessage():
                await self._renew(message.data.token)

    async def _renew(self, token: str) -> None:
        """Only the expiry changes: the user, the subscription and the tasks stay."""
        try:
            principal = renewed_principal(self._principal, token)
        except RenewalRefused as refused:
            await self._error(refused.code)
            return
        self._set_principal(principal)
        await self._send_text(AuthRenewedMessage().model_dump_json())

    # ------------------------------------------------------------------
    # I/O
    # ------------------------------------------------------------------

    async def _send_text(self, text: str) -> None:
        """Send, or close with 1013 if the page does not take it in time.

        Every send of the session goes through here: a page that takes no snapshot
        takes no pong either.
        """
        try:
            async with asyncio.timeout(config.DISPATCHER_SEND_TIMEOUT_S) as limit:
                await self._websocket.send_text(text)
        except TimeoutError:
            if not limit.expired():
                raise  # a TimeoutError from below, not this limit: a bug to see
            raise WsClose(
                CloseCode.TRY_AGAIN_LATER, "the page does not keep up with the snapshots"
            ) from None

    async def _error(self, code: ErrorCode) -> None:
        await self._send_text(ErrorMessage.build(code, SHARED_ERROR_TEXT[code]).model_dump_json())

    async def _close(self, code: CloseCode, reason: str, detail: str | None = None) -> None:
        # A socket that took no snapshot may not take the close frame either: the
        # session ends after DISPATCHER_CLOSE_TIMEOUT_S anyway (the close is already
        # counted and logged by then), and the server drops the connection.
        try:
            async with asyncio.timeout(config.DISPATCHER_CLOSE_TIMEOUT_S) as limit:
                await close_socket(
                    self._websocket,
                    code,
                    reason,
                    detail,
                    role=self._role,
                    endpoint="dispatcher",
                    who=self._who,
                )
        except TimeoutError:
            if not limit.expired():
                raise
            logger.warning("The page of %s did not take the close frame in time", self._who)

    def _cleanup(self) -> None:
        if self._slot is not None:
            self._broadcaster.unsubscribe(self._slot)
        if self._counted:
            WS_CONNECTIONS.labels(self._role).dec()
            logger.info("Dispatcher map closed by %s", self._who)
