// Realtime socket: the connection life cycle every realtime page shares -
// auth as the first message, ping, reconnects with backoff and the closes
// that end them. The browser WebSocket is replaced with FakeSocket, time with
// Vitest's fake timers (they move performance.now() as well), and the backoff
// randomness with a fixed value, so every delay is exact.
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';

import { openRealtimeSocket } from './realtimeSocket.js';

const PATH = '/rt/ws/dispatcher';
const TOKEN = 'dev:admin:1';
const PING_INTERVAL_MS = 20000;

// With random = 0 a reconnect waits exactly half the backoff base:
// 0.5 s, 1 s, 2 s, ... (backoff.js).
const FIRST_RETRY_MS = 500;
const SECOND_RETRY_MS = 1000;

// A stand-in for the browser WebSocket: it records what the client sends and
// lets a test play the server (open, receive, close).
class FakeSocket {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.readyState = 0; // CONNECTING
    this.sent = [];
    this.closedWith = null;
    FakeSocket.instances.push(this);
  }

  send(data) {
    this.sent.push(JSON.parse(data));
  }

  // The client closing it. A real socket would fire onclose later; tests that
  // need that call serverClose() themselves.
  close(code = 1000) {
    this.closedWith = code;
    this.readyState = 3; // CLOSED
  }

  // --- The server's side ---

  open() {
    this.readyState = 1; // OPEN
    this.onopen?.();
  }

  receive(frame) {
    const data = typeof frame === 'string' ? frame : JSON.stringify(frame);
    this.onmessage?.({ data });
  }

  serverClose(code) {
    this.readyState = 3;
    this.onclose?.({ code });
  }

  fail() {
    this.onerror?.();
  }

  pings() {
    return this.sent.filter((msg) => msg.type === 'ping').length;
  }
}

const SNAPSHOT = { type: 'dispatcher_snapshot', data: { server_ms: 1 } };

function sockets() {
  return FakeSocket.instances;
}

function lastSocket() {
  return FakeSocket.instances.at(-1);
}

// Opens the client with recording handlers and returns them with stop().
function open({ getToken = () => TOKEN } = {}) {
  const statuses = [];
  const messages = [];
  const stop = openRealtimeSocket(PATH, {
    getToken,
    onMessage: (msg) => messages.push(msg),
    onStatus: (status) => statuses.push(status),
    readyTypes: ['dispatcher_snapshot'],
    random: () => 0,
  });
  return { stop, statuses, messages };
}

// Opens the client and brings its first connection to live.
function openLive(options) {
  const client = open(options);
  lastSocket().open();
  lastSocket().receive(SNAPSHOT);
  return client;
}

beforeEach(() => {
  FakeSocket.instances = [];
  vi.stubGlobal('WebSocket', FakeSocket);
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------------------------------------------------------------------
// Connecting and auth
// ---------------------------------------------------------------------------

describe('connecting', () => {
  it('opens the path on the page host without the token in the url', () => {
    open();

    expect(sockets()).toHaveLength(1);
    expect(lastSocket().url).toBe(`ws://${location.host}${PATH}`);
    expect(lastSocket().url).not.toContain(TOKEN);
  });

  it('opens a secure socket on an https page', () => {
    vi.stubGlobal('location', {
      ...window.location,
      protocol: 'https:',
      host: 'rideflow.example',
    });

    open();

    expect(lastSocket().url).toBe(`wss://rideflow.example${PATH}`);
  });

  it('sends the token in an auth message before anything else', () => {
    open();

    lastSocket().open();

    expect(lastSocket().sent).toEqual([
      { type: 'auth', data: { token: TOKEN } },
    ]);
  });

  it.each([null, undefined, ''])(
    'opens no socket and says so when the token is %j',
    (token) => {
      const { statuses } = open({ getToken: () => token });

      expect(sockets()).toHaveLength(0);
      expect(statuses).toEqual(['no_token']);
    }
  );

  it('fails with the cause in the console when the token source throws', () => {
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => {});
    const broken = new Error('token storage is unreadable');

    const { statuses } = open({
      getToken: () => {
        throw broken;
      },
    });

    expect(sockets()).toHaveLength(0);
    expect(statuses).toEqual(['failed']);
    expect(consoleError).toHaveBeenCalledWith(expect.any(String), PATH, broken);
  });

  it('fails with the cause in the console when the browser refuses the socket', () => {
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => {});
    const refused = new DOMException('blocked by CSP', 'SecurityError');
    vi.stubGlobal(
      'WebSocket',
      class {
        constructor() {
          throw refused;
        }
      }
    );

    const { statuses } = open();

    expect(statuses).toEqual(['failed']);
    expect(consoleError).toHaveBeenCalledWith(
      expect.any(String),
      PATH,
      refused
    );
    expect(vi.getTimerCount()).toBe(0);
  });

  it('goes from connecting through authenticating to live on the first snapshot', () => {
    const { statuses } = open();
    expect(statuses).toEqual(['connecting']);

    lastSocket().open();
    expect(statuses).toEqual(['connecting', 'authenticating']);

    lastSocket().receive(SNAPSHOT);
    lastSocket().receive(SNAPSHOT);
    // Live is announced once, not on every snapshot.
    expect(statuses).toEqual(['connecting', 'authenticating', 'live']);
  });

  it('is not live on a message of a type that serves no data', () => {
    const { statuses, messages } = open();
    lastSocket().open();

    const error = {
      type: 'error',
      data: { code: 'unknown_type', message: 'unknown message type' },
    };
    lastSocket().receive(error);

    expect(statuses).toEqual(['connecting', 'authenticating']);
    // Still handed to the page: it is a message, just not a ready one.
    expect(messages).toEqual([error]);
  });
});

// ---------------------------------------------------------------------------
// Messages
// ---------------------------------------------------------------------------

describe('messages', () => {
  it('hands every parsed message to the page', () => {
    const { messages } = openLive();

    lastSocket().receive({ type: 'dispatcher_snapshot', data: { n: 2 } });

    expect(messages).toEqual([
      SNAPSHOT,
      { type: 'dispatcher_snapshot', data: { n: 2 } },
    ]);
  });

  it('keeps pong to itself', () => {
    const { messages } = openLive();

    lastSocket().receive({ type: 'pong', data: {} });

    expect(messages).toEqual([SNAPSHOT]);
  });

  it.each([
    ['broken json', '{"type": '],
    ['a json number', '42'],
    ['json null', 'null'],
    ['a json array', '[1, 2]'],
  ])('drops a frame that is %s and keeps going', (_name, frame) => {
    const { messages, statuses } = openLive();

    lastSocket().receive(frame);
    lastSocket().receive(SNAPSHOT);

    expect(messages).toEqual([SNAPSHOT, SNAPSHOT]);
    expect(statuses.at(-1)).toBe('live');
  });
});

// ---------------------------------------------------------------------------
// Ping
// ---------------------------------------------------------------------------

describe('ping', () => {
  it('pings every 20 s', () => {
    openLive();

    vi.advanceTimersByTime(PING_INTERVAL_MS - 1);
    expect(lastSocket().pings()).toBe(0);

    vi.advanceTimersByTime(1);
    expect(lastSocket().pings()).toBe(1);

    vi.advanceTimersByTime(PING_INTERVAL_MS);
    expect(lastSocket().pings()).toBe(2);
    expect(lastSocket().sent.at(-1)).toEqual({ type: 'ping', data: {} });
  });

  it('pings on an incoming frame when the timer is late, as in a hidden tab', () => {
    openLive();
    // Time moves on but the ping timer does not fire: what Chrome does to
    // the timers of a tab hidden for a while.
    vi.spyOn(performance, 'now').mockReturnValue(
      performance.now() + PING_INTERVAL_MS + 5000
    );

    lastSocket().receive(SNAPSHOT);

    expect(lastSocket().pings()).toBe(1);
  });

  it('does not ping on incoming frames more often than every 20 s', () => {
    openLive();
    const start = performance.now();
    const now = vi.spyOn(performance, 'now');

    now.mockReturnValue(start + 5000);
    lastSocket().receive(SNAPSHOT);
    expect(lastSocket().pings()).toBe(0);

    now.mockReturnValue(start + PING_INTERVAL_MS);
    lastSocket().receive(SNAPSHOT);
    now.mockReturnValue(start + PING_INTERVAL_MS + 2000);
    lastSocket().receive(SNAPSHOT);
    expect(lastSocket().pings()).toBe(1);
  });

  it('moves the timed ping on after a ping sent for an incoming frame', () => {
    openLive();
    vi.advanceTimersByTime(PING_INTERVAL_MS / 2);
    const now = vi.spyOn(performance, 'now');
    now.mockReturnValue(performance.now() + PING_INTERVAL_MS);
    lastSocket().receive(SNAPSHOT);
    now.mockRestore();
    expect(lastSocket().pings()).toBe(1);

    // The old timer would have fired here; it was replaced, not doubled.
    vi.advanceTimersByTime(PING_INTERVAL_MS / 2);
    expect(lastSocket().pings()).toBe(1);

    vi.advanceTimersByTime(PING_INTERVAL_MS / 2);
    expect(lastSocket().pings()).toBe(2);
  });

  it('does not ping before the auth message has gone out', () => {
    open();

    vi.advanceTimersByTime(3 * PING_INTERVAL_MS);

    // Not open yet: no auth, so nothing at all, a timed ping included.
    expect(lastSocket().sent).toEqual([]);
  });

  it('pings on the new connection after a reconnect, and only there', () => {
    openLive();
    const dropped = lastSocket();
    dropped.serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);
    lastSocket().open();

    vi.advanceTimersByTime(PING_INTERVAL_MS);

    expect(lastSocket().pings()).toBe(1);
    expect(dropped.pings()).toBe(0);
  });

  it('stops pinging once the connection is closed', () => {
    openLive();
    const dropped = lastSocket();

    dropped.serverClose(1006);
    vi.advanceTimersByTime(3 * PING_INTERVAL_MS);

    expect(dropped.pings()).toBe(0);
  });

  it('sends nothing when the ping falls due on a socket that is no longer open', () => {
    openLive();
    // Closing, not closed yet: onclose has not come.
    lastSocket().readyState = 2;

    vi.advanceTimersByTime(PING_INTERVAL_MS);

    expect(lastSocket().pings()).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// Reconnecting
// ---------------------------------------------------------------------------

describe('reconnecting', () => {
  it('reconnects after a drop with the backoff delay', () => {
    const { statuses } = openLive();

    lastSocket().serverClose(1006);
    expect(statuses.at(-1)).toBe('reconnecting');

    vi.advanceTimersByTime(FIRST_RETRY_MS - 1);
    expect(sockets()).toHaveLength(1);

    vi.advanceTimersByTime(1);
    expect(sockets()).toHaveLength(2);
    expect(statuses.at(-1)).toBe('connecting');
  });

  it('waits longer after each drop that did not get to live', () => {
    open();
    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);

    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(SECOND_RETRY_MS - 1);
    expect(sockets()).toHaveLength(2);

    vi.advanceTimersByTime(1);
    expect(sockets()).toHaveLength(3);
  });

  it('reconnects when the connection fails before it opened', () => {
    const { statuses } = open();

    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);

    expect(statuses).toEqual(['connecting', 'reconnecting', 'connecting']);
    expect(sockets()).toHaveLength(2);
  });

  it('starts from the shortest delay again once a connection got to live', () => {
    open();
    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);
    lastSocket().open();
    lastSocket().receive(SNAPSHOT);

    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);

    expect(sockets()).toHaveLength(3);
  });

  it('keeps growing the delay for a server that opens and closes with 1013 at once', () => {
    open();
    lastSocket().open();
    lastSocket().serverClose(1013);
    vi.advanceTimersByTime(FIRST_RETRY_MS);

    // Opened again, but closed before any snapshot: not live, so no reset.
    lastSocket().open();
    lastSocket().serverClose(1013);
    vi.advanceTimersByTime(FIRST_RETRY_MS);
    expect(sockets()).toHaveLength(2);

    vi.advanceTimersByTime(SECOND_RETRY_MS - FIRST_RETRY_MS);
    expect(sockets()).toHaveLength(3);
  });

  it.each([4000, 4408, 1011, 1013, 1001, 1000])(
    'reconnects after the server closes with %i',
    (code) => {
      const { statuses } = openLive();

      lastSocket().serverClose(code);
      vi.advanceTimersByTime(FIRST_RETRY_MS);

      expect(statuses).toContain('reconnecting');
      expect(sockets()).toHaveLength(2);
    }
  );

  it('asks for the token again on every reconnect', () => {
    const getToken = vi.fn(() => TOKEN);
    openLive({ getToken });

    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);
    lastSocket().open();

    expect(getToken).toHaveBeenCalledTimes(2);
    expect(lastSocket().sent[0]).toEqual({
      type: 'auth',
      data: { token: TOKEN },
    });
  });

  it('stops reconnecting when the token is gone by the next attempt', () => {
    const getToken = vi.fn().mockReturnValueOnce(TOKEN).mockReturnValue(null);
    const { statuses } = openLive({ getToken });

    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);

    expect(sockets()).toHaveLength(1);
    expect(statuses.at(-1)).toBe('no_token');
  });

  it('fails when the token source throws on a reconnect, instead of going quiet', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const getToken = vi
      .fn()
      .mockReturnValueOnce(TOKEN)
      .mockImplementation(() => {
        throw new Error('token storage is unreadable');
      });
    const { statuses } = openLive({ getToken });

    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);

    expect(statuses.at(-1)).toBe('failed');
    expect(sockets()).toHaveLength(1);
  });

  it('closes the socket on an error and reconnects when it has closed', () => {
    openLive();

    lastSocket().fail();
    expect(lastSocket().closedWith).toBe(1000);
    // The error alone starts nothing: the close that follows does.
    expect(sockets()).toHaveLength(1);
    expect(vi.getTimerCount()).toBe(1); // only the ping timer

    // A real socket fires close after the error; here the test plays it.
    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(FIRST_RETRY_MS);
    expect(sockets()).toHaveLength(2);
  });
});

// ---------------------------------------------------------------------------
// Final closes
// ---------------------------------------------------------------------------

describe('final closes', () => {
  it.each([
    [4401, 'unauthorized'],
    [4403, 'unauthorized'],
    [1008, 'failed'],
    [1009, 'failed'],
  ])('stays closed after %i with status %s', (code, status) => {
    const { statuses } = openLive();

    lastSocket().serverClose(code);
    vi.advanceTimersByTime(60000);

    expect(statuses.at(-1)).toBe(status);
    expect(statuses).not.toContain('reconnecting');
    expect(sockets()).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------
// Stopping
// ---------------------------------------------------------------------------

describe('stop', () => {
  it('closes the connection with 1000 and reports nothing more', () => {
    const { stop, statuses, messages } = open();
    const socket = lastSocket();

    stop();
    // Whatever the closing socket still delivers no longer reaches the page.
    socket.open();
    socket.receive(SNAPSHOT);
    socket.serverClose(1006);
    vi.advanceTimersByTime(60000);

    expect(socket.closedWith).toBe(1000);
    expect(statuses).toEqual(['connecting']);
    expect(messages).toEqual([]);
    expect(sockets()).toHaveLength(1);
  });

  it('stops pinging a live connection', () => {
    const { stop } = openLive();
    const socket = lastSocket();

    stop();
    socket.readyState = 1; // as if the close were still on its way
    vi.advanceTimersByTime(3 * PING_INTERVAL_MS);

    expect(socket.pings()).toBe(0);
  });

  it('cancels a reconnect that is waiting for its delay', () => {
    const { stop } = openLive();
    lastSocket().serverClose(1006);

    stop();
    vi.advanceTimersByTime(60000);

    expect(sockets()).toHaveLength(1);
  });

  it('can be called twice, as StrictMode cleanups may', () => {
    const { stop } = openLive();
    const socket = lastSocket();
    const close = vi.spyOn(socket, 'close');

    stop();
    stop();

    expect(close).toHaveBeenCalledOnce();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('leaves no timers behind after a final close', () => {
    openLive();

    lastSocket().serverClose(4401);

    expect(vi.getTimerCount()).toBe(0);
  });

  it.each(['no_token', 'unauthorized'])(
    'is harmless after the client already gave up (%s)',
    (status) => {
      const client =
        status === 'no_token' ? open({ getToken: () => null }) : openLive();
      if (status === 'unauthorized') lastSocket().serverClose(4401);

      expect(() => client.stop()).not.toThrow();
      expect(client.statuses.at(-1)).toBe(status);
    }
  );
});

// ---------------------------------------------------------------------------
// Stopping from the status handler (a page that unmounts on a status)
// ---------------------------------------------------------------------------

describe('stop from inside onStatus', () => {
  // Opens a client whose onStatus calls stop() the `nth` time it gets
  // `status`. The page only has stop() once openRealtimeSocket returned, so
  // the first 'connecting' cannot be stopped from inside; a reconnect's can.
  function openStoppingOn(status, nth = 1) {
    const messages = [];
    let seen = 0;
    let stop = null;
    stop = openRealtimeSocket(PATH, {
      getToken: () => TOKEN,
      onMessage: (msg) => messages.push(msg),
      onStatus: (next) => {
        if (next === status && ++seen === nth) stop();
      },
      readyTypes: ['dispatcher_snapshot'],
      random: () => 0,
    });
    return { messages };
  }

  it('closes the socket it just made on the connecting of a reconnect', () => {
    openStoppingOn('connecting', 2);
    lastSocket().serverClose(1006);

    vi.advanceTimersByTime(FIRST_RETRY_MS);

    expect(sockets()).toHaveLength(2);
    expect(lastSocket().closedWith).toBe(1000);
    expect(lastSocket().onopen).toBeNull();
  });

  it('cancels the reconnect it just scheduled on reconnecting', () => {
    openStoppingOn('reconnecting');
    lastSocket().open();
    lastSocket().receive(SNAPSHOT);

    lastSocket().serverClose(1006);
    vi.advanceTimersByTime(60000);

    expect(sockets()).toHaveLength(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it('does not hand the snapshot on after stopping on live', () => {
    const { messages } = openStoppingOn('live');
    lastSocket().open();

    lastSocket().receive(SNAPSHOT);

    expect(messages).toEqual([]);
    expect(vi.getTimerCount()).toBe(0);
  });
});
