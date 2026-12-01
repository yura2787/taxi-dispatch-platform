// Snapshot parsing: what the dispatcher page takes from a dispatcher_snapshot
// message, and what it leaves out so one bad car cannot break the map.
import { describe, it, expect } from 'vitest';

import { parseDispatcherSnapshot } from './dispatcherSnapshot.js';

// A driver as the server sends it (tasks/09, protocol 5.3).
function makeRawDriver(fields = {}) {
  return {
    id: 1,
    lat: 48.2921,
    lon: 25.9358,
    heading: 90.0,
    status: 'available',
    tariff: 'economy',
    connected: true,
    ...fields,
  };
}

// A dispatcher_snapshot message as the server sends it.
function makeSnapshot({ drivers = [makeRawDriver()], ...data } = {}) {
  return {
    type: 'dispatcher_snapshot',
    data: {
      server_ms: 1764072000000,
      drivers,
      trips: [],
      surge: {},
      stats: { online: 1, available: 1, searching: 0, in_progress: 0 },
      ...data,
    },
  };
}

describe('parseDispatcherSnapshot', () => {
  it('reads the example snapshot of the protocol', () => {
    const parsed = parseDispatcherSnapshot(makeSnapshot());

    expect(parsed).toEqual({
      serverMs: 1764072000000,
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
      stats: { online: 1, available: 1, searching: 0, inProgress: 0 },
    });
  });

  // -------------------------------------------------------------------------
  // Not a snapshot
  // -------------------------------------------------------------------------

  it.each([
    ['another type', { type: 'pong', data: {} }],
    ['no data', { type: 'dispatcher_snapshot' }],
    ['data that is not an object', { type: 'dispatcher_snapshot', data: [] }],
    ['no server time', makeSnapshot({ server_ms: undefined })],
    ['a server time that is not a number', makeSnapshot({ server_ms: '1' })],
    ['null', null],
  ])('gives null for %s', (_name, msg) => {
    expect(parseDispatcherSnapshot(msg)).toBeNull();
  });

  // -------------------------------------------------------------------------
  // Drivers
  // -------------------------------------------------------------------------

  it.each([
    ['without an id', { id: undefined }],
    ['with an id that is not an integer', { id: '1' }],
    ['without a latitude', { lat: undefined }],
    ['with a longitude that is not a number', { lon: '25.93' }],
    ['with a latitude off the globe', { lat: 91 }],
    ['with a longitude off the globe', { lon: -181 }],
    ['with a latitude that is NaN', { lat: NaN }],
    ['with an infinite longitude', { lon: Infinity }],
    ['with an unknown status', { status: 'parked' }],
    ['that is offline', { status: 'offline' }],
  ])('leaves out a driver %s and keeps the others', (_name, fields) => {
    const good = makeRawDriver({ id: 2 });

    const parsed = parseDispatcherSnapshot(
      makeSnapshot({ drivers: [makeRawDriver(fields), good] })
    );

    expect(parsed.drivers.map((driver) => driver.id)).toEqual([2]);
    expect(parsed.skipped).toBe(1);
  });

  it('leaves out an entry that is not an object at all', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({ drivers: [null, 7, makeRawDriver({ id: 3 })] })
    );

    expect(parsed.drivers.map((driver) => driver.id)).toEqual([3]);
    expect(parsed.skipped).toBe(2);
  });

  it('keeps drivers on the very edges of the globe', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({ drivers: [makeRawDriver({ lat: 90, lon: -180 })] })
    );

    expect(parsed.drivers).toHaveLength(1);
  });

  it('brings a heading outside 0..360 into range', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({
        drivers: [
          makeRawDriver({ id: 1, heading: 400 }),
          makeRawDriver({ id: 2, heading: -10 }),
        ],
      })
    );

    expect(parsed.drivers.map((driver) => driver.heading)).toEqual([40, 350]);
  });

  it('leaves the message it read unchanged', () => {
    const msg = makeSnapshot({ drivers: [makeRawDriver({ heading: 400 })] });
    const copy = structuredClone(msg);

    parseDispatcherSnapshot(msg);

    expect(msg).toEqual(copy);
  });

  it('keeps a heading of null as unknown', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({ drivers: [makeRawDriver({ heading: null })] })
    );

    expect(parsed.drivers[0].heading).toBeNull();
  });

  it('treats a heading that is not a number as unknown, not as a bad car', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({ drivers: [makeRawDriver({ heading: 'north' })] })
    );

    expect(parsed.drivers).toHaveLength(1);
    expect(parsed.drivers[0].heading).toBeNull();
  });

  it('reads every status a driver on the map can have', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({
        drivers: [
          makeRawDriver({ id: 1, status: 'available' }),
          makeRawDriver({ id: 2, status: 'offered' }),
          makeRawDriver({ id: 3, status: 'on_trip' }),
        ],
      })
    );

    expect(parsed.drivers.map((driver) => driver.status)).toEqual([
      'available',
      'offered',
      'on_trip',
    ]);
  });

  it('shows a driver as disconnected unless the server says connected', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({
        drivers: [
          makeRawDriver({ id: 1, connected: false }),
          makeRawDriver({ id: 2, connected: undefined }),
        ],
      })
    );

    expect(parsed.drivers.map((driver) => driver.connected)).toEqual([
      false,
      false,
    ]);
  });

  it('keeps a driver without a tariff with tariff null', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({ drivers: [makeRawDriver({ tariff: null })] })
    );

    expect(parsed.drivers[0].tariff).toBeNull();
  });

  it.each([
    ['missing', null],
    ['not a list', { 1: makeRawDriver() }],
  ])('has no drivers when the list is %s', (_name, drivers) => {
    const parsed = parseDispatcherSnapshot(makeSnapshot({ drivers }));

    expect(parsed.drivers).toEqual([]);
    expect(parsed.skipped).toBe(0);
  });

  // -------------------------------------------------------------------------
  // Stats
  // -------------------------------------------------------------------------

  it('counts 0 for stats that are missing or not counts', () => {
    const parsed = parseDispatcherSnapshot(
      makeSnapshot({
        stats: { online: 5, available: -1, searching: 1.5 },
      })
    );

    expect(parsed.stats).toEqual({
      online: 5,
      available: 0,
      searching: 0,
      inProgress: 0,
    });
  });

  it.each([
    ['missing', undefined],
    ['null', null],
    ['not an object', 'none'],
  ])('counts 0 for everything when the stats are %s', (_name, stats) => {
    const parsed = parseDispatcherSnapshot(makeSnapshot({ stats }));

    expect(parsed.stats).toEqual({
      online: 0,
      available: 0,
      searching: 0,
      inProgress: 0,
    });
  });
});
