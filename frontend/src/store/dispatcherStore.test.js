// Dispatcher store: the connection status, counters and data time the
// dispatcher page shows. Car positions are not here (see the store module).
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';

import { useDispatcherStore } from './dispatcherStore.js';

// A parsed snapshot (utils/dispatcherSnapshot.js) with one car.
function makeParsedSnapshot({ serverMs = 1764072000000, stats = {} } = {}) {
  return {
    serverMs,
    drivers: [
      {
        id: 1,
        lat: 48.2921,
        lon: 25.9358,
        heading: 90,
        status: 'available',
        tariff: 'economy',
        connected: true,
      },
    ],
    skipped: 0,
    stats: { online: 3, available: 2, searching: 0, inProgress: 1, ...stats },
  };
}

const state = () => useDispatcherStore.getState();

describe('useDispatcherStore', () => {
  beforeEach(() => {
    // The store lives in the module and outlasts a test: start from scratch.
    state().reset();
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-01T10:00:00Z'));
  });

  afterEach(() => {
    state().reset();
    vi.useRealTimers();
  });

  it('starts connecting, with zero counters and no data yet', () => {
    expect(state()).toMatchObject({
      status: 'connecting',
      stats: { online: 0, available: 0, searching: 0, inProgress: 0 },
      serverMs: null,
      receivedAt: null,
    });
  });

  it('keeps the connection status it is given', () => {
    state().setStatus('live');

    expect(state().status).toBe('live');
  });

  it('takes the counters and the server time of a snapshot and notes when it came', () => {
    state().applySnapshot(makeParsedSnapshot());

    expect(state()).toMatchObject({
      stats: { online: 3, available: 2, searching: 0, inProgress: 1 },
      serverMs: 1764072000000,
      receivedAt: Date.parse('2026-12-01T10:00:00Z'),
    });
  });

  it('keeps no cars: positions live outside the store', () => {
    state().applySnapshot(makeParsedSnapshot());

    expect(state()).not.toHaveProperty('drivers');
  });

  it('notes the time of every new snapshot', () => {
    state().applySnapshot(makeParsedSnapshot());
    vi.advanceTimersByTime(2000);

    state().applySnapshot(makeParsedSnapshot({ serverMs: 1764072002000 }));

    expect(state().receivedAt).toBe(Date.parse('2026-12-01T10:00:02Z'));
  });

  it('keeps the counters object while the counters stay the same', () => {
    state().applySnapshot(makeParsedSnapshot());
    const before = state().stats;

    state().applySnapshot(makeParsedSnapshot({ serverMs: 1764072002000 }));

    // The same object: a panel subscribed to the counters does not re-render.
    expect(state().stats).toBe(before);
  });

  it('takes new counters when any of them changed', () => {
    state().applySnapshot(makeParsedSnapshot());

    state().applySnapshot(
      makeParsedSnapshot({ serverMs: 1764072002000, stats: { searching: 1 } })
    );

    expect(state().stats).toEqual({
      online: 3,
      available: 2,
      searching: 1,
      inProgress: 1,
    });
  });

  it('goes back to the start on reset', () => {
    state().setStatus('live');
    state().applySnapshot(makeParsedSnapshot());

    state().reset();

    expect(state()).toMatchObject({
      status: 'connecting',
      stats: { online: 0, available: 0, searching: 0, inProgress: 0 },
      serverMs: null,
      receivedAt: null,
    });
  });

  it('keeps its actions after a reset', () => {
    state().reset();

    state().setStatus('reconnecting');

    expect(state().status).toBe('reconnecting');
  });
});
