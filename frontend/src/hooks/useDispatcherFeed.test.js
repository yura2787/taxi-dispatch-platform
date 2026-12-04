// Dispatcher feed: what the dispatcher page does with its socket. The socket
// itself is mocked (its own behaviour is covered by realtimeSocket.test.js);
// the store and the motion engine are the real ones, so the test sees what
// the page would show.
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

import { useDispatcherStore } from '../store/dispatcherStore.js';
import { getToken } from '../ws/devToken.js';
import { useDispatcherFeed } from './useDispatcherFeed.js';

const socket = vi.hoisted(() => ({
  open: vi.fn(),
  stop: vi.fn(),
  // The options of the last openRealtimeSocket call: the test plays the
  // socket through them.
  options: null,
}));

vi.mock('../ws/realtimeSocket.js', () => ({
  openRealtimeSocket: (path, options) => {
    socket.open(path, options);
    socket.options = options;
    return socket.stop;
  },
}));

const START = { lat: 48.29, lon: 25.94 };
const NEAR = { lat: 48.291, lon: 25.94 };

// A dispatcher_snapshot message as the server sends it, with one car.
function makeSnapshotMessage({
  serverMs = 1000,
  lat = START.lat,
  lon = START.lon,
  online = 1,
  drivers,
} = {}) {
  return {
    type: 'dispatcher_snapshot',
    data: {
      server_ms: serverMs,
      drivers: drivers ?? [
        {
          id: 7,
          lat,
          lon,
          heading: 0,
          status: 'available',
          tariff: 'economy',
          connected: true,
        },
      ],
      trips: [],
      surge: {},
      stats: { online, available: online, searching: 0, in_progress: 0 },
    },
  };
}

// What the socket reports, as the page's handlers get it.
function receive(msg) {
  act(() => socket.options.onMessage(msg));
}

function status(value) {
  act(() => socket.options.onStatus(value));
}

// Where car 7 is shown right now.
function car(motion) {
  const shown = motion.sample(performance.now()).get(7);
  return shown === undefined ? undefined : { lat: shown.lat, lon: shown.lon };
}

const store = () => useDispatcherStore.getState();

describe('useDispatcherFeed', () => {
  beforeEach(() => {
    store().reset();
    socket.options = null;
  });

  afterEach(() => {
    vi.useRealTimers();
    // Reset, not clear: also drops implementations a test gave the mocks.
    socket.open.mockReset();
    socket.stop.mockReset();
    vi.restoreAllMocks();
  });

  it('opens the dispatcher socket with the dev token, ready on the first snapshot', () => {
    renderHook(() => useDispatcherFeed());

    expect(socket.open).toHaveBeenCalledOnce();
    const [path, options] = socket.open.mock.calls[0];
    expect(path).toBe('/rt/ws/dispatcher');
    expect(options.getToken).toBe(getToken);
    expect(options.readyTypes).toEqual(['dispatcher_snapshot']);
  });

  it('puts the counters and the data time of a snapshot into the store', () => {
    renderHook(() => useDispatcherFeed());

    receive(makeSnapshotMessage({ serverMs: 1000, online: 4 }));

    expect(store().stats.online).toBe(4);
    expect(store().serverMs).toBe(1000);
    expect(store().receivedAt).not.toBeNull();
  });

  it('puts the cars of a snapshot into the motion engine it returns', () => {
    const { result } = renderHook(() => useDispatcherFeed());

    receive(makeSnapshotMessage());

    expect(car(result.current)).toEqual(START);
  });

  it('passes the connection status on to the store', () => {
    renderHook(() => useDispatcherFeed());

    status('reconnecting');

    expect(store().status).toBe('reconnecting');
  });

  it('drops a snapshot that is not newer than the last one', () => {
    const { result } = renderHook(() => useDispatcherFeed());
    status('connecting');
    receive(makeSnapshotMessage({ serverMs: 2000, online: 1 }));

    receive(makeSnapshotMessage({ serverMs: 1000, online: 9, ...NEAR }));
    receive(makeSnapshotMessage({ serverMs: 2000, online: 9, ...NEAR }));

    expect(store().stats.online).toBe(1);
    expect(store().serverMs).toBe(2000);
    expect(car(result.current)).toEqual(START);
  });

  it('animates a car between two snapshots of one connection', () => {
    // A clock the test moves by hand.
    vi.useFakeTimers();
    const { result } = renderHook(() => useDispatcherFeed());
    status('connecting');
    receive(makeSnapshotMessage({ serverMs: 1000 }));

    receive(makeSnapshotMessage({ serverMs: 3000, ...NEAR }));
    const atStart = car(result.current);
    vi.advanceTimersByTime(1000);
    const halfway = car(result.current);

    // The move has only just begun, then it is halfway along.
    expect(atStart).toEqual(START);
    expect(halfway.lat).toBeCloseTo((START.lat + NEAR.lat) / 2, 9);
  });

  it('puts the cars on their places at once with the first snapshot after a reconnect', () => {
    const { result } = renderHook(() => useDispatcherFeed());
    status('connecting');
    receive(makeSnapshotMessage({ serverMs: 1000 }));

    status('reconnecting');
    status('connecting');
    receive(makeSnapshotMessage({ serverMs: 9000, ...NEAR }));

    expect(car(result.current)).toEqual(NEAR);
  });

  it('still puts the cars on their places at once when a dropped snapshot came first', () => {
    const { result } = renderHook(() => useDispatcherFeed());
    status('connecting');
    receive(makeSnapshotMessage({ serverMs: 1000 }));
    status('reconnecting');
    status('connecting');

    // Neither of these is a usable snapshot, so neither uses up the jump.
    receive({ type: 'dispatcher_snapshot', data: { drivers: [] } });
    receive(makeSnapshotMessage({ serverMs: 5000, ...NEAR }));

    expect(car(result.current)).toEqual(NEAR);
  });

  it('takes snapshots of a new connection even if its clock is behind', () => {
    renderHook(() => useDispatcherFeed());
    status('connecting');
    receive(makeSnapshotMessage({ serverMs: 5000, online: 1 }));

    status('reconnecting');
    status('connecting');
    receive(makeSnapshotMessage({ serverMs: 4000, online: 2 }));

    expect(store().stats.online).toBe(2);
  });

  it('ignores a message that is not a snapshot', () => {
    renderHook(() => useDispatcherFeed());

    receive({ type: 'something_new', data: {} });

    expect(store().serverMs).toBeNull();
  });

  it('ignores a snapshot it cannot read, leaving the store and the cars alone', () => {
    const { result } = renderHook(() => useDispatcherFeed());
    receive(makeSnapshotMessage({ serverMs: 1000, online: 1 }));

    // No server_ms: it cannot be put in order, so it is not used at all.
    receive({ type: 'dispatcher_snapshot', data: { drivers: [], stats: {} } });

    expect(store().stats.online).toBe(1);
    expect(car(result.current)).toEqual(START);
  });

  it('warns about an error answer from the server and keeps going', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    renderHook(() => useDispatcherFeed());

    receive({ type: 'error', data: { code: 'unknown_type', message: 'x' } });
    receive(makeSnapshotMessage());

    expect(warn).toHaveBeenCalledWith(expect.any(String), {
      code: 'unknown_type',
      message: 'x',
    });
    expect(store().serverMs).toBe(1000);
  });

  it('warns once about malformed drivers while they keep coming, and again after a clean snapshot', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const broken = (serverMs) =>
      makeSnapshotMessage({ serverMs, drivers: [{ id: 'bad' }] });
    renderHook(() => useDispatcherFeed());

    receive(broken(1000));
    receive(broken(2000));
    receive(makeSnapshotMessage({ serverMs: 3000 }));
    receive(broken(4000));

    expect(warn).toHaveBeenCalledTimes(2);
    expect(warn).toHaveBeenLastCalledWith(expect.any(String), 1);
  });

  it('returns the same motion engine on every render', () => {
    const { result, rerender } = renderHook(() => useDispatcherFeed());
    const first = result.current;

    rerender();

    expect(result.current).toBe(first);
  });

  it('closes the socket before it clears the store when the page is left', () => {
    const order = [];
    const { unmount } = renderHook(() => useDispatcherFeed());
    status('live');
    socket.stop.mockImplementation(() => order.push('stop'));
    const unsubscribe = useDispatcherStore.subscribe((state) =>
      order.push(`store ${state.status}`)
    );

    unmount();
    unsubscribe();

    // Closed first, so no late message can refill the store after the reset.
    expect(order).toEqual(['stop', 'store connecting']);
  });

  it('leaves the store as it starts once the page is left', () => {
    const { unmount } = renderHook(() => useDispatcherFeed());
    status('live');
    receive(makeSnapshotMessage({ online: 5 }));

    unmount();

    expect(socket.stop).toHaveBeenCalledOnce();
    expect(store()).toMatchObject({
      status: 'connecting',
      serverMs: null,
      receivedAt: null,
    });
    expect(store().stats.online).toBe(0);
  });

  it('survives the double effect of StrictMode with one live socket', () => {
    const { result } = renderHook(() => useDispatcherFeed(), {
      wrapper: StrictMode,
    });

    // Mounted, cleaned up, mounted again: the first socket is closed, the
    // second one serves the page.
    expect(socket.open).toHaveBeenCalledTimes(2);
    expect(socket.stop).toHaveBeenCalledOnce();

    receive(makeSnapshotMessage({ serverMs: 1000, online: 3 }));
    expect(store().stats.online).toBe(3);
    expect(car(result.current)).toEqual(START);
  });
});
