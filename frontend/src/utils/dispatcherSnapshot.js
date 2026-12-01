// Reading a dispatcher_snapshot message (tasks/09, protocol 5.3) into the
// shape the dispatcher page uses.
//
// The server builds the snapshot from a strict model, so a bad field is a bug
// there. The page still checks every field it relies on: a snapshot drives
// the map, and one broken car or a NaN must not stop every other car from
// moving or crash the page. A broken car is left out; the rest are shown.

import { normalizeHeading } from './geo.js';

// Driver statuses on the map: the ones a driver can have while online
// (DriverStatus in realtime/app/services/drivers.py, without offline).
const STATUSES = new Set(['available', 'offered', 'on_trip']);

const isNumber = (value) => typeof value === 'number' && Number.isFinite(value);
const isObject = (value) =>
  value !== null && typeof value === 'object' && !Array.isArray(value);

/**
 * The snapshot in `msg`, or null when `msg` is not a usable snapshot (another
 * type, no data, no valid server_ms to order it by).
 *
 * Returns { serverMs, drivers, skipped, stats }:
 *   serverMs - when the server built it, unix ms;
 *   drivers  - [{ id, lat, lon, heading, status, tariff, connected }]; a driver
 *              with a bad id, position or status is left out, heading is a
 *              number in [0, 360) or null (unknown);
 *   skipped  - how many drivers were left out: always 0 unless the server has
 *              a bug, so the caller can say so (once, not every 2 s);
 *   stats    - { online, available, searching, inProgress }, 0 when missing.
 */
export function parseDispatcherSnapshot(msg) {
  if (!isObject(msg) || msg.type !== 'dispatcher_snapshot') return null;
  const { data } = msg;
  if (!isObject(data) || !isNumber(data.server_ms)) return null;

  const raw = Array.isArray(data.drivers) ? data.drivers : [];
  const drivers = [];
  for (const entry of raw) {
    const driver = parseDriver(entry);
    if (driver !== null) drivers.push(driver);
  }

  return {
    serverMs: data.server_ms,
    drivers,
    skipped: raw.length - drivers.length,
    stats: parseStats(data.stats),
  };
}

function parseDriver(raw) {
  if (
    !isObject(raw) ||
    !Number.isInteger(raw.id) ||
    !isNumber(raw.lat) ||
    !isNumber(raw.lon) ||
    Math.abs(raw.lat) > 90 ||
    Math.abs(raw.lon) > 180 ||
    !STATUSES.has(raw.status)
  ) {
    return null;
  }
  return {
    id: raw.id,
    lat: raw.lat,
    lon: raw.lon,
    // In [0, 360) like every heading on the map, whatever the server sent.
    heading: isNumber(raw.heading) ? normalizeHeading(raw.heading) : null,
    status: raw.status,
    tariff: typeof raw.tariff === 'string' ? raw.tariff : null,
    // Only an explicit true: a car the server did not say is connected is
    // shown greyed out rather than looking alive.
    connected: raw.connected === true,
  };
}

function parseStats(raw) {
  const stats = isObject(raw) ? raw : {};
  const count = (value) => (Number.isInteger(value) && value >= 0 ? value : 0);
  return {
    online: count(stats.online),
    available: count(stats.available),
    searching: count(stats.searching),
    inProgress: count(stats.in_progress),
  };
}
