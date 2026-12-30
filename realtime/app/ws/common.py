"""What every WebSocket endpoint does the same way: read a frame within the size
limit, send within the time limit, authenticate the first message, renew the token,
close with a code.

Free functions, not a base session class: each endpoint keeps its own life cycle
(the driver one has Lua scripts, a location filter and takeovers with 4409) and
calls these for the shared steps. Config is read at call time, so tests can shorten
the timeouts with monkeypatch.
"""

import asyncio
import logging
import math
from collections.abc import Callable

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from app import config
from app.auth import AuthError, Principal, Role, TokenExpired, get_authenticator
from app.clock import Clock
from app.metrics import WS_CLOSES
from app.schemas.ws import AuthMessage, CloseCode, ErrorCode, InvalidMessage
from app.ws.limits import TokenBucket

logger = logging.getLogger(__name__)

# Close codes worth a WARNING: a client or the server is misbehaving.
_WARN_ON_CLOSE = {
    CloseCode.INVALID_TOKEN,
    CloseCode.FORBIDDEN,
    CloseCode.POLICY_VIOLATION,
    CloseCode.INTERNAL_ERROR,
    CloseCode.TRY_AGAIN_LATER,
}

# Errors every endpoint can send, with the same text everywhere.
SHARED_ERROR_TEXT = {
    ErrorCode.ALREADY_AUTHENTICATED: "this connection is already authenticated",
    ErrorCode.AUTH_FAILED: "the token was not accepted",
    ErrorCode.RATE_LIMITED: "too many messages; slow down",
}


# A longer detail is cut: it may quote the client, who chooses how much to send.
_MAX_LOGGED_DETAIL = 200


class WsClose(Exception):
    """Close the connection with this code.

    `reason` goes to the client in the close frame: a short fixed text, as the frame
    holds at most 123 bytes of it and must not hint what exactly was wrong with a token.
    `detail` goes only to the log. Never put a token into either.
    """

    def __init__(self, code: CloseCode, reason: str, detail: str | None = None):
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.detail = detail


async def receive_raw(websocket: WebSocket) -> str | bytes:
    """The next text or binary frame.

    Raises WebSocketDisconnect when the client has left, and WsClose(1009) for a frame
    over WS_MAX_MESSAGE_BYTES.
    """
    message = await websocket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000), message.get("reason"))
    raw = message.get("text")
    if raw is None:
        raw = message.get("bytes") or b""
    # uvicorn's --ws-max-size refuses such frames first; this check keeps the
    # limit when the app runs without it (tests, another server).
    size = len(raw.encode()) if isinstance(raw, str) else len(raw)
    if size > config.WS_MAX_MESSAGE_BYTES:
        raise WsClose(CloseCode.MESSAGE_TOO_BIG, "message too big", f"{size} bytes")
    return raw


async def send_text(websocket: WebSocket, text: str, *, too_slow: str) -> None:
    """Send, or raise WsClose(1013) if the client does not take it in WS_SEND_TIMEOUT_S.

    A client that stops reading would otherwise hold the session in this send for as
    long as its TCP connection lives. `too_slow` is the reason it is closed with.
    """
    try:
        async with asyncio.timeout(config.WS_SEND_TIMEOUT_S) as limit:
            await websocket.send_text(text)
    except TimeoutError:
        if not limit.expired():
            raise  # a TimeoutError from below, not this limit: a bug to see
        raise WsClose(CloseCode.TRY_AGAIN_LATER, too_slow) from None


async def authenticate(
    websocket: WebSocket,
    rate: TokenBucket,
    *,
    roles: frozenset[Role],
    parse: Callable[[str | bytes], object],
) -> Principal:
    """Wait for the auth message and return who sent it, if theirs is one of `roles`.

    `parse` is the endpoint's own message parser: a first message that is valid
    there but not auth gets its own reason. Raises WsClose with 4408 (nothing in
    WS_AUTH_TIMEOUT_S), 4401 (not auth, invalid, bad token), 4410 (the token has
    expired) or 4403 (another role).
    """
    try:
        async with asyncio.timeout(config.WS_AUTH_TIMEOUT_S):
            raw = await receive_raw(websocket)
    except TimeoutError:
        raise WsClose(CloseCode.AUTH_TIMEOUT, "no auth message in time") from None
    # The first message is the first token of the bucket; it is always there.
    rate.take()

    try:
        message = parse(raw)
    except InvalidMessage as exc:
        # exc.message names the fields the client sent, so it is only for the log.
        raise WsClose(CloseCode.INVALID_TOKEN, "invalid auth message", exc.message) from None
    if not isinstance(message, AuthMessage):
        raise WsClose(CloseCode.INVALID_TOKEN, "the first message must be auth")
    try:
        principal = get_authenticator().authenticate(message.data.token)
    except TokenExpired as exc:
        raise WsClose(CloseCode.TOKEN_EXPIRED, "token expired", str(exc)) from None
    except AuthError as exc:
        raise WsClose(CloseCode.INVALID_TOKEN, "invalid token", str(exc)) from None
    if principal.role not in roles:
        raise WsClose(CloseCode.FORBIDDEN, f"role {principal.role} may not connect here")
    return principal


class RenewalRefused(Exception):
    """The token does not renew the connection, which goes on with its old expiry.

    `code` is the error to answer with.
    """

    def __init__(self, code: ErrorCode):
        super().__init__(code)
        self.code = code


def renewed_principal(current: Principal, token: str) -> Principal:
    """Check the token sent on an open connection of `current`; returns the principal
    with the new expiry, or raises RenewalRefused.

    The token must belong to the same user in the same role: a renewal never changes
    whose connection it is. Why it was refused goes only to the log.
    """
    if current.expires_at_ms is None:
        # A dev token: there is nothing to renew.
        raise RenewalRefused(ErrorCode.ALREADY_AUTHENTICATED)
    try:
        renewed = get_authenticator().authenticate(token)
    except AuthError as exc:
        why = str(exc)
    else:
        if (renewed.user_id, renewed.role) != (current.user_id, current.role):
            why = "a token of another user or role"
        elif renewed.expires_at_ms is None:
            # A dev token would make the connection live forever.
            why = "a token without an expiry"
        else:
            return renewed
    logger.warning("Token renewal of %s %d refused: %s", current.role, current.user_id, why)
    raise RenewalRefused(ErrorCode.AUTH_FAILED)


def token_deadline(principal: Principal, clock: Clock) -> float:
    """When the connection must close because its token expires, on the clock of the
    event loop (loop.time()); infinity for a token that never does.

    A moment, not a timeout: a timeout that starts again with every message would never
    run out for a driver, who sends a point every 2 s.
    """
    if principal.expires_at_ms is None:
        return math.inf
    remaining_s = (principal.expires_at_ms - clock.now_ms()) / 1000
    return asyncio.get_running_loop().time() + remaining_s


async def close_socket(
    websocket: WebSocket,
    code: CloseCode,
    reason: str,
    detail: str | None = None,
    *,
    role: str,
    endpoint: str,
    who: str,
) -> None:
    """Count and log the close, then send the close frame if anyone can still get it.

    A socket that takes no messages may not take the close frame either, so this ends
    after WS_CLOSE_TIMEOUT_S anyway. The TCP connection may outlive it: the server closes
    it only once the client has taken what is still in the write buffer, or is gone.

    `reason` goes to the client and the log, `detail` only to the log (see WsClose).
    `role` labels the metric ("unknown" before auth); `endpoint` and `who` only go
    into the log line, e.g. "driver" and "driver 42".
    """
    WS_CLOSES.labels(role, int(code)).inc()
    log = logger.warning if code in _WARN_ON_CLOSE else logger.info
    if detail is None:
        log("Closing %s WebSocket with %d (%s): %s", endpoint, code, who, reason)
    else:
        # %r: a line break in what the client sent must not forge a log line.
        quoted = detail[:_MAX_LOGGED_DETAIL]
        log("Closing %s WebSocket with %d (%s): %s: %r", endpoint, code, who, reason, quoted)
    if (
        websocket.application_state is WebSocketState.CONNECTED
        and websocket.client_state is WebSocketState.CONNECTED
    ):
        try:
            async with asyncio.timeout(config.WS_CLOSE_TIMEOUT_S) as limit:
                await websocket.close(code, reason)
        except WebSocketDisconnect:
            pass  # the client left at the same moment
        except TimeoutError:
            if not limit.expired():
                raise  # a TimeoutError from below, not this limit: a bug to see
            logger.warning("The %s client (%s) did not take the close frame in time", endpoint, who)
