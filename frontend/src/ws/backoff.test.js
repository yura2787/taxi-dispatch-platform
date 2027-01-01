// Reconnect backoff: how long a dropped realtime socket waits before the next
// attempt, and which close codes end the retries for good.
import { afterEach, describe, it, expect, vi } from 'vitest';

import {
  CLOSE_FORBIDDEN,
  CLOSE_INVALID_TOKEN,
  CLOSE_MESSAGE_TOO_BIG,
  CLOSE_POLICY_VIOLATION,
  isFinalClose,
  nextDelayMs,
} from './backoff.js';

const SECOND = 1000;

describe('nextDelayMs', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('doubles the longest delay with every attempt up to 30 s', () => {
    const upper = () => 1;

    const longest = [0, 1, 2, 3, 4, 5, 6].map((attempt) =>
      nextDelayMs(attempt, upper)
    );

    // 2^5 s would be 32 s; the cap holds it, and the next one, at 30 s.
    expect(longest).toEqual([1, 2, 4, 8, 16, 30, 30].map((s) => s * SECOND));
  });

  it('waits half of the longest delay with the lowest random value', () => {
    const lowest = () => 0;

    expect(nextDelayMs(0, lowest)).toBe(500);
    expect(nextDelayMs(3, lowest)).toBe(4 * SECOND);
    expect(nextDelayMs(10, lowest)).toBe(15 * SECOND);
  });

  it('spreads the delay between the shortest and the longest', () => {
    const middle = () => 0.5;

    expect(nextDelayMs(2, middle)).toBe(3 * SECOND);
  });

  it('stays at the cap however many attempts failed', () => {
    const upper = () => 1;

    // 2^2000 is Infinity in JavaScript; the cap must still win.
    expect(nextDelayMs(2000, upper)).toBe(30 * SECOND);
  });

  it('uses Math.random when no random source is given', () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);

    expect(nextDelayMs(1)).toBe(SECOND);
  });
});

describe('close codes', () => {
  it('match CloseCode of the realtime server', () => {
    expect([
      CLOSE_INVALID_TOKEN,
      CLOSE_FORBIDDEN,
      CLOSE_POLICY_VIOLATION,
      CLOSE_MESSAGE_TOO_BIG,
    ]).toEqual([4401, 4403, 1008, 1009]);
  });
});

describe('isFinalClose', () => {
  it.each([
    [4401, 'invalid token'],
    [4403, 'forbidden role'],
    [1008, 'policy violation'],
    [1009, 'message too big'],
  ])('keeps the socket closed after %i (%s)', (code) => {
    expect(isFinalClose(code)).toBe(true);
  });

  it.each([
    [4000, 'idle'],
    [4408, 'auth timeout'],
    [4410, 'token expired'],
    [1011, 'internal error'],
    [1013, 'try again later'],
    [1006, 'connection lost'],
    [1001, 'server going away'],
    [1000, 'normal close by the server'],
  ])('retries after %i (%s)', (code) => {
    expect(isFinalClose(code)).toBe(false);
  });
});
