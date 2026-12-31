"""Uvicorn's WebSocket protocol with a limit on frames per connection.

Uvicorn parses everything one read brings (up to ~256 KB, tens of thousands of tiny
frames) before it pauses reading, and --ws-max-queue does not bound the queue behind
it. Pings and continuation frames do not pause reading at all, and the app never sees
them, so the rate limit in app.ws.limits cannot help. Measured with clients that never
authenticated: 10 connections that sent pings and did not read the pongs took 540 MB
and stopped the event loop for 13 s.

Used through `uvicorn --ws app.ws.protocol:LimitedWebSocketProtocol`. It relies on
internals of uvicorn (read_paused, handle_events) and websockets (events), which
tests/test_ws_protocol.py checks on a real server: run it on every upgrade of the two.
"""

import logging
from typing import Any

from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol
from websockets.exceptions import InvalidState
from websockets.frames import Frame

from app import config
from app.metrics import WS_FRAME_FLOODS

logger = logging.getLogger(__name__)


class LimitedWebSocketProtocol(WebSocketsSansIOProtocol):
    """Parses what the client sends in small slices, and drops a client that floods.

    Every frame takes a token, whatever its type, and tokens come back at a steady rate.
    Without a token left the connection is aborted, with no close frame: such a client
    may not be reading, and closing politely would keep the connection for longer.
    """

    # Shared by all connections of the process.
    _next_log_at = 0.0

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Received, but not parsed yet. At most one or two reads: reading is paused
        # while something waits here.
        self._unparsed = bytearray()
        self._frame_tokens = float(config.WS_FRAME_BURST)
        self._refilled_at = self.loop.time()

    def data_received(self, data: bytes) -> None:
        self._unparsed += data
        self._parse()

    async def receive(self) -> Any:
        message = await super().receive()
        # The app has taken all queued messages: reading is on again.
        self._parse()
        return message

    async def send(self, message: Any) -> None:
        await super().send(message)
        # Closing turns reading on as well, and the client's reply to the close frame
        # may be waiting behind its older messages.
        self._parse()

    def connection_lost(self, exc: Exception | None) -> None:
        self._unparsed.clear()
        super().connection_lost(exc)

    def handle_events(self) -> None:
        # The handshake request is an event too, but not a frame.
        frames = sum(isinstance(event, Frame) for event in self.conn.events)
        if self._take_tokens(frames):
            super().handle_events()
        else:
            self._drop()

    def _parse(self) -> None:
        """Parse slice by slice until a message waits for the app or nothing is left."""
        while self._unparsed and not self.read_paused and not self.transport.is_closing():
            chunk = bytes(self._unparsed[: config.WS_PARSE_SLICE_BYTES])
            del self._unparsed[: config.WS_PARSE_SLICE_BYTES]
            try:
                super().data_received(chunk)
            except InvalidState:
                # Invalid UTF-8 followed by a close frame: uvicorn answers 1007 on a
                # connection that is closing already. Without this the error would come
                # out of the app's receive().
                self._unparsed.clear()
                self.transport.abort()

    def _take_tokens(self, count: int) -> bool:
        now = self.loop.time()
        refill = (now - self._refilled_at) * config.WS_FRAME_RATE_PER_S
        self._frame_tokens = min(config.WS_FRAME_BURST, self._frame_tokens + refill) - count
        self._refilled_at = now
        return self._frame_tokens >= 0

    def _drop(self) -> None:
        self._unparsed.clear()
        WS_FRAME_FLOODS.inc()
        # An attacker can reconnect a thousand times a second: the counter has every
        # drop, the log only one per interval.
        now = self.loop.time()
        if now >= LimitedWebSocketProtocol._next_log_at:
            LimitedWebSocketProtocol._next_log_at = now + config.WS_FRAME_FLOOD_LOG_INTERVAL_S
            logger.warning("Dropped a WebSocket connection of %s: too many frames", self.client)
        self.transport.abort()
