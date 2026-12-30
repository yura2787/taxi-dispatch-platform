// When to reconnect a realtime WebSocket, and when not to.

// The first retry after a drop waits about a second, then each one doubles:
// 1, 2, 4, 8 ... s (spec 12.1).
const RECONNECT_BASE_MS = 1000;

// The cap of that growth (spec 12.1): a server that is down for minutes is
// still retried twice a minute, and a page left open finds it soon after it
// comes back.
const RECONNECT_MAX_MS = 30000;

/**
 * How long to wait before reconnect attempt number `attempt` (0 = the first
 * retry after a drop).
 *
 * The delay is random in [base / 2, base]: after a server restart every open
 * page retries at once, and the spread keeps them from knocking in lockstep,
 * while the lower half of the range is cut off so that no page comes back at
 * once and a server that refuses each connection is not hammered.
 */
export function nextDelayMs(attempt, random = Math.random) {
  const base = Math.min(RECONNECT_BASE_MS * 2 ** attempt, RECONNECT_MAX_MS);
  return base / 2 + (random() * base) / 2;
}

// Close codes the server ends a connection with on purpose. They mirror
// CloseCode in realtime/app/schemas/ws.py; keep the two in sync.
//
// The auth message or its token was refused (missing, malformed, bad, or dev
// tokens are off on the server). Not for an expired token: that is 4410.
export const CLOSE_INVALID_TOKEN = 4401;
// The token is valid, but its role may not use this endpoint.
export const CLOSE_FORBIDDEN = 4403;
// The client flooded the server with messages.
export const CLOSE_POLICY_VIOLATION = 1008;
// The client sent a message over the server's size limit.
export const CLOSE_MESSAGE_TOO_BIG = 1009;

// A connection closed with one of these is not retried: the same token or the
// same client code would only be closed the same way again, in a loop. The
// first two need a new token (stage 2: log in again); the last two are a bug
// in this client. The other codes the dispatcher map can get (idle 4000, auth
// timeout 4408, expired token 4410, server error 1011, overloaded 1013, a
// dropped network 1006, a server restart 1001) are worth a retry with backoff.
// After 4410 the retry succeeds only with a fresh token.
//
// 4409 (a newer connection of the same user took over) is left out on
// purpose: only the driver endpoint sends it, and whether the older tab gives
// up or takes the session back is the driver page's decision (stage 2).
export const FINAL_CLOSE_CODES = Object.freeze([
  CLOSE_INVALID_TOKEN,
  CLOSE_FORBIDDEN,
  CLOSE_POLICY_VIOLATION,
  CLOSE_MESSAGE_TOO_BIG,
]);

/** True when a connection closed with `code` must stay closed. */
export function isFinalClose(code) {
  return FINAL_CLOSE_CODES.includes(code);
}
