"""Shared WebSocket steps (app/ws/common.py) in the branches the driver endpoint does
not reach: other allowed roles, another endpoint's parser, the log of a close.

The driver endpoint tests (test_ws_driver.py) cover the rest end to end. Here the
socket is a fake that hands out prepared frames, so no app and no Redis are needed.
"""

import asyncio
import json
import logging
import math
import time
from typing import Annotated

import pytest
from pydantic import BaseModel, Field, TypeAdapter
from starlette.websockets import WebSocketState

from app import config
from app.auth import JwtAuthenticator, Principal, Role
from app.keys import key_id
from app.schemas.ws import AuthMessage, CloseCode, ErrorCode, PingMessage, parse_with
from app.ws import common
from app.ws.common import (
    RenewalRefused,
    WsClose,
    authenticate,
    close_socket,
    renewed_principal,
    token_deadline,
)
from app.ws.limits import TokenBucket
from tests.factories import make_access_token


@pytest.fixture(autouse=True)
def dev_auth(monkeypatch):
    monkeypatch.setattr(config, "DEV_AUTH", True)


class FakeWebSocket:
    """Hands out the given text frames in order; records the close frame."""

    def __init__(self, *frames: str):
        self._frames = list(frames)
        self.application_state = WebSocketState.CONNECTED
        self.client_state = WebSocketState.CONNECTED
        self.closed_with: tuple[int, str] | None = None

    async def receive(self) -> dict:
        return {"type": "websocket.receive", "text": self._frames.pop(0)}

    async def close(self, code: int, reason: str) -> None:
        self.closed_with = (code, reason)


# Bytes of an auth message with the longest token Django issues: a name of 300 emoji,
# each written as two \uXXXX escapes (measured, see WS_MAX_MESSAGE_BYTES).
LONGEST_AUTH_MESSAGE_BYTES = 5545


def frame(message_type: str, **data) -> str:
    return json.dumps({"type": message_type, "data": data})


# An endpoint that knows only auth and ping, like the dispatcher one will.
_AUTH_OR_PING = TypeAdapter(Annotated[AuthMessage | PingMessage, Field(discriminator="type")])


def parse_auth_or_ping(raw: str | bytes) -> BaseModel:
    return parse_with(_AUTH_OR_PING, raw)


@pytest.fixture
def authenticate_as(clock):
    """Run the handshake of an endpoint open to `roles` over the given frames."""

    async def run(roles: set[Role], *frames: str) -> Principal:
        return await authenticate(
            FakeWebSocket(*frames),
            TokenBucket(clock),
            roles=frozenset(roles),
            parse=parse_auth_or_ping,
        )

    return run


@pytest.fixture
def authenticate_admin(authenticate_as):
    """Run the handshake of an admin-only endpoint over the given frames."""

    async def run(*frames: str) -> Principal:
        return await authenticate_as({Role.ADMIN}, *frames)

    return run


@pytest.fixture
def django_tokens(jwt_private_key, monkeypatch) -> None:
    """Accept the tokens of make_access_token(jwt_private_key), and no dev ones."""
    public_key = jwt_private_key.public_key()
    authenticator = JwtAuthenticator({key_id(public_key): public_key})
    monkeypatch.setattr(common, "get_authenticator", lambda: authenticator)


class TestAuthenticate:
    async def test_admin_token_is_accepted_where_admin_is_required(self, authenticate_admin):
        principal = await authenticate_admin(frame("auth", token="dev:admin:7"))

        assert principal == Principal(user_id=7, role=Role.ADMIN)

    @pytest.mark.parametrize("token", ["dev:driver:7", "dev:passenger:7"])
    async def test_other_role_is_forbidden_where_admin_is_required(self, authenticate_admin, token):
        with pytest.raises(WsClose) as exc_info:
            await authenticate_admin(frame("auth", token=token))

        assert exc_info.value.code is CloseCode.FORBIDDEN

    @pytest.mark.parametrize("role", [Role.DRIVER, Role.ADMIN])
    async def test_every_allowed_role_is_accepted_as_itself(self, authenticate_as, role):
        principal = await authenticate_as(
            {Role.DRIVER, Role.ADMIN}, frame("auth", token=f"dev:{role}:7")
        )

        assert principal == Principal(user_id=7, role=role)

    @pytest.mark.parametrize("roles", [{Role.ADMIN}, {Role.DRIVER, Role.ADMIN}])
    async def test_forbidden_reason_does_not_depend_on_the_allowed_roles(
        self, authenticate_as, roles
    ):
        with pytest.raises(WsClose) as exc_info:
            await authenticate_as(roles, frame("auth", token="dev:passenger:7"))

        assert exc_info.value.code is CloseCode.FORBIDDEN
        assert exc_info.value.reason == "role passenger may not connect here"

    async def test_valid_message_that_is_not_auth_closes_with_4401(self, authenticate_admin):
        with pytest.raises(WsClose) as exc_info:
            await authenticate_admin(frame("ping"))

        assert exc_info.value.code is CloseCode.INVALID_TOKEN
        assert exc_info.value.reason == "the first message must be auth"

    async def test_message_unknown_to_the_endpoint_parser_closes_with_4401(
        self, authenticate_admin
    ):
        # Valid on the driver endpoint, unknown on this one.
        with pytest.raises(WsClose) as exc_info:
            await authenticate_admin(frame("go_online"))

        assert exc_info.value.code is CloseCode.INVALID_TOKEN
        assert exc_info.value.reason == "invalid auth message"
        assert exc_info.value.detail == "unknown message type"

    async def test_field_name_chosen_by_the_client_stays_out_of_the_reason(
        self, authenticate_admin
    ):
        # A close frame holds 123 bytes of reason: a longer one breaks the close itself.
        name = "x" * 200

        with pytest.raises(WsClose) as exc_info:
            await authenticate_admin(frame("auth", token="dev:admin:7", **{name: 1}))

        assert exc_info.value.code is CloseCode.INVALID_TOKEN
        assert exc_info.value.reason == "invalid auth message"
        assert name in exc_info.value.detail

    async def test_refused_token_gets_a_generic_reason_and_is_not_in_the_detail(
        self, authenticate_admin
    ):
        with pytest.raises(WsClose) as exc_info:
            await authenticate_admin(frame("auth", token="dev:root:secret"))

        assert exc_info.value.code is CloseCode.INVALID_TOKEN
        assert exc_info.value.reason == "invalid token"
        assert exc_info.value.detail == "malformed dev token"

    async def test_expired_token_closes_with_4410_and_a_bad_one_with_4401(
        self, authenticate_admin, jwt_private_key, django_tokens
    ):
        expired = make_access_token(jwt_private_key, role="admin", expires_in_s=-60)
        refresh = make_access_token(jwt_private_key, role="admin", token_type="refresh")

        for token, code, reason in [
            (expired, CloseCode.TOKEN_EXPIRED, "token expired"),
            (refresh, CloseCode.INVALID_TOKEN, "invalid token"),
        ]:
            with pytest.raises(WsClose) as exc_info:
                await authenticate_admin(frame("auth", token=token))

            assert exc_info.value.code is code
            assert exc_info.value.reason == reason
            assert token not in exc_info.value.detail

    async def test_auth_message_as_long_as_a_real_one_gets_is_accepted(self, authenticate_admin):
        # Dev tokens are short, so spaces after the JSON make up the size.
        message = frame("auth", token="dev:admin:7").ljust(LONGEST_AUTH_MESSAGE_BYTES)

        principal = await authenticate_admin(message)

        assert principal == Principal(user_id=7, role=Role.ADMIN)

    async def test_too_big_message_gets_a_generic_reason(self, authenticate_admin):
        size = config.WS_MAX_MESSAGE_BYTES + 1

        with pytest.raises(WsClose) as exc_info:
            await authenticate_admin("x" * size)

        assert exc_info.value.code is CloseCode.MESSAGE_TOO_BIG
        assert exc_info.value.reason == "message too big"
        assert exc_info.value.detail == f"{size} bytes"


# Who holds the connection that the tests renew; the expiry is long past, and it does
# not matter: closing in time is the job of the endpoint's loop.
ADMIN_7 = Principal(user_id=7, role=Role.ADMIN, expires_at_ms=1)


class TestRenewedPrincipal:
    def test_fresh_token_of_the_same_user_gives_its_expiry(self, jwt_private_key, django_tokens):
        exp = int(time.time()) + 900
        token = make_access_token(jwt_private_key, user_id=7, role="admin", exp=exp)

        renewed = renewed_principal(ADMIN_7, token)

        assert renewed == Principal(
            user_id=7, role=Role.ADMIN, expires_at_ms=(exp + config.JWT_LEEWAY_S) * 1000
        )

    @pytest.mark.parametrize(
        ("claims", "why"),
        [
            ({"user_id": 8}, "a token of another user or role"),
            ({"role": "dispatcher"}, "a token of another user or role"),
            ({"token_type": "refresh"}, "not an access token"),
            ({"expires_in_s": -60}, "Signature has expired"),
        ],
        ids=["another user", "another role", "refresh token", "expired"],
    )
    def test_other_token_is_refused_and_only_the_log_says_why(
        self, jwt_private_key, django_tokens, caplog, claims, why
    ):
        token = make_access_token(jwt_private_key, **({"user_id": 7, "role": "admin"} | claims))

        with pytest.raises(RenewalRefused) as exc_info:
            renewed_principal(ADMIN_7, token)

        assert exc_info.value.code is ErrorCode.AUTH_FAILED
        (record,) = caplog.records
        assert record.levelno == logging.WARNING
        assert record.getMessage() == f"Token renewal of admin 7 refused: {why}"

    def test_dev_token_does_not_make_a_connection_endless(self, caplog):
        with pytest.raises(RenewalRefused) as exc_info:
            renewed_principal(ADMIN_7, "dev:admin:7")

        assert exc_info.value.code is ErrorCode.AUTH_FAILED
        assert "a token without an expiry" in caplog.text

    def test_dev_connection_has_nothing_to_renew(self, jwt_private_key, django_tokens):
        endless = Principal(user_id=7, role=Role.ADMIN)
        token = make_access_token(jwt_private_key, user_id=7, role="admin")

        with pytest.raises(RenewalRefused) as exc_info:
            renewed_principal(endless, token)

        assert exc_info.value.code is ErrorCode.ALREADY_AUTHENTICATED


class TestTokenDeadline:
    async def test_deadline_is_as_far_away_as_the_expiry(self, clock):
        principal = Principal(user_id=7, role=Role.ADMIN, expires_at_ms=clock.now_ms() + 90_500)

        deadline = token_deadline(principal, clock)

        now = asyncio.get_running_loop().time()
        assert deadline - now == pytest.approx(90.5, abs=1)

    async def test_token_without_expiry_has_no_deadline(self, clock):
        assert token_deadline(Principal(user_id=7, role=Role.ADMIN), clock) == math.inf


class TestCloseSocket:
    async def test_detail_is_logged_but_not_sent_to_the_client(self, caplog):
        websocket = FakeWebSocket()

        await close_socket(
            websocket,
            CloseCode.INVALID_TOKEN,
            "invalid token",
            "malformed dev token",
            role="unknown",
            endpoint="driver",
            who="driver ?",
        )

        assert websocket.closed_with == (4401, "invalid token")
        assert "(driver ?): invalid token: 'malformed dev token'" in caplog.text

    async def test_line_break_in_the_detail_does_not_start_a_new_log_line(self, caplog):
        await close_socket(
            FakeWebSocket(),
            CloseCode.INVALID_TOKEN,
            "invalid auth message",
            "data.x\nERROR app.ws: forged",
            role="unknown",
            endpoint="driver",
            who="driver ?",
        )

        (record,) = caplog.records
        assert "\n" not in record.getMessage()

    async def test_long_detail_is_cut_in_the_log(self, caplog):
        await close_socket(
            FakeWebSocket(),
            CloseCode.INVALID_TOKEN,
            "invalid auth message",
            "x" * 5000,
            role="unknown",
            endpoint="driver",
            who="driver ?",
        )

        (record,) = caplog.records
        assert record.getMessage().endswith("'" + "x" * 200 + "'")

    async def test_log_names_the_endpoint_and_the_user(self, caplog):
        caplog.set_level(logging.INFO)
        websocket = FakeWebSocket()

        await close_socket(
            websocket,
            CloseCode.IDLE,
            "no messages for too long",
            role="admin",
            endpoint="dispatcher",
            who="admin 7",
        )

        assert "Closing dispatcher WebSocket with 4000 (admin 7): no messages" in caplog.text
        assert websocket.closed_with == (4000, "no messages for too long")

    @pytest.mark.parametrize(
        ("code", "level"),
        [
            (CloseCode.TRY_AGAIN_LATER, logging.WARNING),
            (CloseCode.INVALID_TOKEN, logging.WARNING),
            (CloseCode.TOKEN_EXPIRED, logging.INFO),
            (CloseCode.IDLE, logging.INFO),
        ],
    )
    async def test_close_is_logged_at_the_level_of_its_code(self, caplog, code, level):
        caplog.set_level(logging.INFO)

        await close_socket(FakeWebSocket(), code, "reason", role="admin", endpoint="x", who="y")

        assert [record.levelno for record in caplog.records] == [level]
