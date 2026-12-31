"""The WebSocket protocol with a frame limit, on a real uvicorn server and real sockets:
ordinary clients notice nothing, floods of any kind of frame are dropped early, and the
closing handshake still works.

The server runs in the test's event loop with a tiny ASGI app instead of the gateway:
what is tested lies below the app. Limits are shortened with monkeypatch where a test
would otherwise have to wait.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import pytest
import uvicorn
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app import config
from app.metrics import WS_FRAME_FLOODS
from app.ws.protocol import LimitedWebSocketProtocol

# Far below uvicorn's own 10 s of waiting for the client's close reply.
TIMEOUT_S = 3


def frame(opcode: int, payload: bytes = b"", *, fin: bool = True) -> bytes:
    """A client frame; the zero mask leaves the payload as it is."""
    return bytes([(0x80 if fin else 0) | opcode, 0x80 | len(payload)]) + bytes(4) + payload


CONTINUATION, TEXT, CLOSE, PING = 0x0, 0x1, 0x8, 0x9

# More frames than the burst, in one write.
FLOODS = {
    "text": frame(TEXT, b"ab") * 5000,
    "ping": frame(PING, b"x" * 100) * 1000,
    "continuation": frame(TEXT, b"a", fin=False) + frame(CONTINUATION, fin=False) * 5000,
}


class RecordingApp:
    """Accepts and keeps the text of every message until the client is gone.

    With `reading` cleared it reads nothing until it is set. With `close_after_s` it
    closes with 4401 after that long and returns without reading, like the gateway does.
    """

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.disconnected = asyncio.Event()
        self.reading = asyncio.Event()
        self.reading.set()
        self.close_after_s: float | None = None

    async def __call__(self, scope, receive, send) -> None:
        assert (await receive())["type"] == "websocket.connect"
        await send({"type": "websocket.accept"})
        if self.close_after_s is not None:
            await asyncio.sleep(self.close_after_s)
            await send({"type": "websocket.close", "code": 4401})
            return
        await self.reading.wait()
        while (event := await receive())["type"] == "websocket.receive":
            self.texts.append(event["text"])
        self.disconnected.set()


@pytest.fixture
def asgi_app() -> RecordingApp:
    return RecordingApp()


@asynccontextmanager
async def running(app) -> AsyncIterator[str]:
    """The app on uvicorn with the flags of docker-compose.yml; yields its URL."""
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=0,
            lifespan="off",
            log_config=None,
            ws="app.ws.protocol:LimitedWebSocketProtocol",
            ws_max_size=config.WS_MAX_MESSAGE_BYTES,
            ws_per_message_deflate=False,
            # A failed test may leave the app waiting; it must not hang the run.
            timeout_graceful_shutdown=1,
        )
    )
    serving = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(TIMEOUT_S):
            while not server.started:
                await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await serving


@asynccontextmanager
async def connected(app) -> AsyncIterator[ClientConnection]:
    async with (
        running(app) as url,
        connect(url, compression=None, ping_interval=None, close_timeout=1) as ws,
    ):
        yield ws


@pytest.fixture
async def client(asgi_app) -> AsyncIterator[ClientConnection]:
    async with connected(asgi_app) as ws:
        yield ws


@pytest.fixture(autouse=True)
def fresh_flood_log(monkeypatch):
    """The interval between log lines is shared by all connections of the process."""
    monkeypatch.setattr(LimitedWebSocketProtocol, "_next_log_at", 0.0)


@pytest.fixture
def parsed(monkeypatch) -> list[int]:
    """How many frames each parsed slice had."""
    counts: list[int] = []
    take_tokens = LimitedWebSocketProtocol._take_tokens

    def spy(protocol, count: int) -> bool:
        counts.append(count)
        return take_tokens(protocol, count)

    monkeypatch.setattr(LimitedWebSocketProtocol, "_take_tokens", spy)
    return counts


def floods() -> float:
    return WS_FRAME_FLOODS._value.get()


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(TIMEOUT_S):
        while not condition():
            await asyncio.sleep(0.01)


# ----------------------------------------------------------------------
# Ordinary clients
# ----------------------------------------------------------------------


class TestOrdinaryClient:
    async def test_messages_of_one_write_all_arrive_in_order(self, client, asgi_app):
        sent = [f"message {i:02} {'x' * 100}" for i in range(config.WS_FRAME_BURST // 2)]

        # Several slices, so all but the first wait unparsed until the app reads.
        client.transport.write(b"".join(frame(TEXT, text.encode()) for text in sent))
        await until(lambda: len(asgi_app.texts) == len(sent))

        assert asgi_app.texts == sent

    async def test_largest_message_arrives_whole(self, client, asgi_app):
        text = "a" * config.WS_MAX_MESSAGE_BYTES

        await client.send(text)
        await until(lambda: asgi_app.texts)

        assert asgi_app.texts == [text]

    async def test_message_over_the_size_limit_is_still_refused(self, client):
        await client.send("a" * (config.WS_MAX_MESSAGE_BYTES + 1))

        with pytest.raises(ConnectionClosed):
            await asyncio.wait_for(client.recv(), TIMEOUT_S)
        assert client.close_code == 1009

    async def test_tokens_come_back_so_a_steady_client_is_never_dropped(
        self, client, asgi_app, monkeypatch
    ):
        monkeypatch.setattr(config, "WS_FRAME_BURST", 5)
        monkeypatch.setattr(config, "WS_FRAME_RATE_PER_S", 200)
        before = floods()

        # Four times the burst, at a quarter of the rate.
        for _ in range(20):
            await client.send("ab")
            await asyncio.sleep(0.02)
        await until(lambda: len(asgi_app.texts) == 20)

        assert floods() == before

    async def test_nothing_more_is_parsed_while_a_message_waits_for_the_app(self, asgi_app, parsed):
        asgi_app.reading.clear()
        message = frame(TEXT, b"x" * 100)
        async with connected(asgi_app) as client:
            client.transport.write(message * 30)
            await asyncio.sleep(0.1)

            assert 0 < sum(parsed) <= config.WS_PARSE_SLICE_BYTES // len(message)

            asgi_app.reading.set()
            await until(lambda: len(asgi_app.texts) == 30)

    async def test_ping_is_answered(self, client):
        pong = await client.ping()

        await asyncio.wait_for(pong, TIMEOUT_S)


# ----------------------------------------------------------------------
# Floods
# ----------------------------------------------------------------------


class TestFlood:
    @pytest.mark.parametrize("kind", FLOODS)
    async def test_flood_is_dropped_and_counted(self, client, asgi_app, kind):
        before = floods()

        client.transport.write(FLOODS[kind])

        await asyncio.wait_for(asgi_app.disconnected.wait(), TIMEOUT_S)
        assert floods() == before + 1
        await asyncio.wait_for(client.wait_closed(), TIMEOUT_S)
        # No close frame: the connection was cut.
        assert client.close_code == 1006

    async def test_tokens_of_a_quiet_connection_stop_at_the_burst(self, asgi_app, monkeypatch):
        protocols = []
        connection_made = LimitedWebSocketProtocol.connection_made

        def remember(protocol, transport) -> None:
            protocols.append(protocol)
            connection_made(protocol, transport)

        monkeypatch.setattr(LimitedWebSocketProtocol, "connection_made", remember)
        before = floods()
        async with connected(asgi_app) as client:
            # As if quiet for 10,000 s: without the cap, enough tokens for the whole flood.
            protocols[0]._refilled_at -= 10_000

            client.transport.write(FLOODS["text"])
            await asyncio.wait_for(asgi_app.disconnected.wait(), TIMEOUT_S)

        assert floods() == before + 1

    async def test_rest_of_a_flood_is_not_parsed(self, client, asgi_app, parsed):
        client.transport.write(FLOODS["text"])
        await asyncio.wait_for(asgi_app.disconnected.wait(), TIMEOUT_S)

        # Parsing is what stops the event loop, so the rest must not be parsed at all.
        # One slice of these frames is just under the burst; the second one is over it.
        assert sum(parsed) <= 2 * config.WS_PARSE_SLICE_BYTES // len(frame(TEXT, b"ab"))

    async def test_app_that_does_not_read_is_no_way_around_the_limit(self, asgi_app):
        asgi_app.reading.clear()
        async with connected(asgi_app) as client:
            # Exactly the burst, so nothing is dropped yet; it waits for the app.
            client.transport.write(frame(TEXT, b"x" * 100) * config.WS_FRAME_BURST)
            await asyncio.sleep(0.05)
            client.transport.write(FLOODS["text"])

            asgi_app.reading.set()
            await asyncio.wait_for(asgi_app.disconnected.wait(), TIMEOUT_S)

        assert asgi_app.texts.count("x" * 100) == config.WS_FRAME_BURST
        assert asgi_app.texts.count("ab") <= config.WS_PARSE_SLICE_BYTES // len(frame(TEXT, b"ab"))

    async def test_other_connections_are_not_affected(self, asgi_app):
        async with (
            running(asgi_app) as url,
            connect(url, compression=None) as flooding,
            connect(url, compression=None) as ordinary,
        ):
            flooding.transport.write(FLOODS["ping"])
            await asyncio.wait_for(flooding.wait_closed(), TIMEOUT_S)

            await asyncio.wait_for(await ordinary.ping(), TIMEOUT_S)

    async def test_log_has_one_line_per_interval(self, asgi_app, caplog):
        before = floods()

        with caplog.at_level(logging.WARNING, logger="app.ws.protocol"):
            async with running(asgi_app) as url:
                for _ in range(3):
                    async with connect(url, compression=None) as ws:
                        ws.transport.write(FLOODS["ping"])
                        await asyncio.wait_for(ws.wait_closed(), TIMEOUT_S)

        assert floods() == before + 3
        lines = [r for r in caplog.records if r.name == "app.ws.protocol"]
        assert len(lines) == 1


# ----------------------------------------------------------------------
# Closing by the server
# ----------------------------------------------------------------------


@asynccontextmanager
async def raw_connection(
    url: str,
) -> AsyncIterator[tuple[asyncio.StreamReader, asyncio.StreamWriter]]:
    """A WebSocket without a client library, which would answer a close and hang up."""
    host, port = url.removeprefix("ws://").split(":")
    reader, writer = await asyncio.open_connection(host, int(port))
    try:
        writer.write(
            b"GET / HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TIMEOUT_S)
        yield reader, writer
    finally:
        writer.close()


class TestClose:
    async def test_client_close_behind_unread_messages_ends_the_connection(self, asgi_app):
        asgi_app.close_after_s = 0.1
        async with running(asgi_app) as url, raw_connection(url) as (reader, writer):
            # Several slices, so the close frame is still unparsed when the app closes.
            writer.write(frame(TEXT, b"x" * 100) * 30 + frame(CLOSE, (1000).to_bytes(2)))

            # Up to the end of the connection, which comes before uvicorn's 10 s run out.
            received = await asyncio.wait_for(reader.read(), TIMEOUT_S)

        assert (4401).to_bytes(2) in received

    async def test_invalid_text_before_a_close_ends_the_connection_not_the_app(self, asgi_app):
        invalid = frame(TEXT, b"\xff") + frame(CLOSE, (1000).to_bytes(2))
        async with running(asgi_app) as url, raw_connection(url) as (_, writer):
            # Behind a full slice, so it is parsed when the app reads.
            writer.write(frame(TEXT, b"x" * 100) * 6 + invalid)

            # An error out of receive() would end the app before it sees the disconnect.
            await asyncio.wait_for(asgi_app.disconnected.wait(), TIMEOUT_S)

    async def test_flood_after_the_close_is_dropped(self, asgi_app):
        asgi_app.close_after_s = 0
        before = floods()
        async with running(asgi_app) as url, raw_connection(url) as (reader, writer):
            await asyncio.wait_for(reader.readuntil((4401).to_bytes(2)), TIMEOUT_S)

            writer.write(FLOODS["text"])

            await until(lambda: floods() == before + 1)
