import {
  CLOSE_FORBIDDEN,
  CLOSE_INVALID_TOKEN,
  isFinalClose,
  nextDelayMs,
} from './backoff.js';

// The client pings this often (spec 12.1). The server closes a connection
// with 4000 after WS_IDLE_TIMEOUT_S = 45 s without a message from the client
// (realtime/app/config.py): 20 s leaves room for one late ping.
const PING_INTERVAL_MS = 20000;

// WebSocket.OPEN, fixed by the WHATWG spec; a literal, so a test stand-in for
// WebSocket need not define the constant.
const OPEN = 1;

// The normal close code: this page is done with the connection.
const CLOSE_NORMAL = 1000;

/**
 * Keeps a realtime WebSocket open on `path` (e.g. '/rt/ws/dispatcher') until
 * the returned stop() is called.
 *
 * The connection goes through nginx on the page's own host, like the rest of
 * the site. Every connection, the first and each reconnect, takes a fresh
 * token from getToken() and sends it as the first message (spec 12.1); the
 * token never goes in the URL, where it would end up in server logs.
 *
 * A dropped connection comes back with backoff (backoff.js). The attempt
 * counter is reset on the first message of a `readyTypes` type, not on open:
 * a server that accepts a connection and closes it at once (1013, overloaded)
 * must not be hammered with instant retries. A close the server means for
 * good (backoff.js, FINAL_CLOSE_CODES) ends the retries.
 *
 * The client pings on a timer, and also on every incoming frame once the
 * last ping is PING_INTERVAL_MS old: Chrome wakes the timers of a tab hidden
 * for over 5 minutes only once a minute, which would let the server close an
 * idle connection, while socket events are not throttled and the server's
 * own messages keep coming.
 *
 * Options:
 *   getToken()       - the token, or null: then status 'no_token' and no socket
 *   onMessage(msg)   - every parsed envelope except pong; frames that are not
 *                      a JSON object are dropped
 *   onStatus(status) - 'no_token' | 'connecting' | 'authenticating' | 'live' |
 *                      'reconnecting' | 'unauthorized' | 'failed'; the last
 *                      two are final, the text for people is the page's job.
 *                      It may call stop(); the status is always reported
 *                      last, after the socket or timer it describes exists.
 *   readyTypes       - message types that prove the connection serves data,
 *                      e.g. ['dispatcher_snapshot']
 *   random           - the random source of the backoff, for tests
 */
export function openRealtimeSocket(
  path,
  { getToken, onMessage, onStatus, readyTypes = [], random = Math.random }
) {
  let stopped = false;
  let socket = null;
  let attempt = 0;
  let reconnectTimer = null;
  let pingTimer = null;
  let lastPingAt = 0;

  const setStatus = (status) => onStatus?.(status);

  function stopPing() {
    clearTimeout(pingTimer);
    pingTimer = null;
  }

  function startPingTimer(ws) {
    lastPingAt = performance.now();
    stopPing();
    pingTimer = setTimeout(() => ping(ws), PING_INTERVAL_MS);
  }

  // One timer, restarted by every ping: a ping sent because a frame came in
  // moves the next timed one 20 s ahead instead of adding a second one. A
  // socket that is no longer open gets nothing: its onclose is on the way and
  // stops the timer for good.
  function ping(ws) {
    if (ws.readyState !== OPEN) return;
    ws.send(JSON.stringify({ type: 'ping', data: {} }));
    startPingTimer(ws);
  }

  function scheduleReconnect() {
    const delay = nextDelayMs(attempt, random);
    attempt += 1;
    reconnectTimer = setTimeout(connect, delay);
    setStatus('reconnecting');
  }

  // A bug, not a network problem (a token source or the browser refusing the
  // URL, e.g. by Content-Security-Policy): retrying would fail the same way,
  // so the page shows it failed and the console has the cause.
  function giveUp(error) {
    console.error('Realtime socket on %s cannot connect:', path, error);
    setStatus('failed');
  }

  function connect() {
    // Only ever run by the reconnect timer or the first call: stop() clears
    // the timer, so this never runs after it.
    reconnectTimer = null;

    let token;
    let ws;
    try {
      // Asked again on every reconnect: by stage 2 the token may have been
      // refreshed (or the user logged out) while the line was down.
      token = getToken();
      if (!token) {
        setStatus('no_token');
        return;
      }
      ws = new WebSocket(socketUrl(path));
    } catch (error) {
      giveUp(error);
      return;
    }

    let live = false;
    socket = ws;

    ws.onopen = () => {
      ws.send(JSON.stringify({ type: 'auth', data: { token } }));
      // The auth message counts as the client's first message, so the ping
      // clock starts now.
      startPingTimer(ws);
      setStatus('authenticating');
    };

    ws.onmessage = (event) => {
      // Any frame proves the tab is awake; a throttled ping timer is caught
      // up here (see above).
      if (performance.now() - lastPingAt >= PING_INTERVAL_MS) ping(ws);

      const msg = parseEnvelope(event.data);
      if (msg === null || msg.type === 'pong') return;
      if (!live && readyTypes.includes(msg.type)) {
        live = true;
        attempt = 0;
        setStatus('live');
        if (stopped) return;
      }
      onMessage?.(msg);
    };

    ws.onclose = (event) => {
      stopPing();
      socket = null;
      if (!isFinalClose(event.code)) {
        scheduleReconnect();
      } else if (
        event.code === CLOSE_INVALID_TOKEN ||
        event.code === CLOSE_FORBIDDEN
      ) {
        // A new token is needed (stage 2: log in again); this one will not do.
        setStatus('unauthorized');
      } else {
        // 1008 / 1009: this client broke the protocol. Retrying would only
        // repeat it in a loop, so the page says it failed instead.
        setStatus('failed');
      }
    };

    // An error is always followed by close in browsers; closing here makes
    // sure of it, and onclose decides about the reconnect.
    ws.onerror = () => ws.close();

    setStatus('connecting');
  }

  connect();

  return function stop() {
    if (stopped) return;
    stopped = true;
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
    stopPing();
    if (socket) {
      // Our own close is not a drop: no reconnect, no status, and nothing
      // that was still on its way in reaches the page.
      socket.onopen = null;
      socket.onmessage = null;
      socket.onclose = null;
      socket.onerror = null;
      socket.close(CLOSE_NORMAL);
      socket = null;
    }
  };
}

// ws: or wss: to match the page, so an https site never opens a plain socket.
function socketUrl(path) {
  const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${scheme}//${location.host}${path}`;
}

// The {type, data} envelope of a frame, or null for anything else (not JSON,
// or JSON that is not an object): one bad frame must not break the page.
function parseEnvelope(raw) {
  let msg;
  try {
    msg = JSON.parse(raw);
  } catch {
    return null;
  }
  return msg !== null && typeof msg === 'object' && !Array.isArray(msg)
    ? msg
    : null;
}
