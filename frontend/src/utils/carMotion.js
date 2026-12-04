// Where each car on the dispatcher map is at any moment between snapshots.
//
// The server sends where every car was every 2 s. Each snapshot sets a car's
// target; the car then drives from where it is *now* (already part of the way
// along its previous move) to the target in CAR_MOTION_MS, in a straight line.
// The map therefore runs one interval behind the data and never guesses ahead:
// a car never overshoots its last known position or cuts through a building
// it did not drive past, and an uneven snapshot pace only makes a move a bit
// slower or faster, never a jump.
//
// No React and no Leaflet here: the map layer calls sample(now) once per frame
// and moves its markers itself, so positions never go through React state.
//
// Longitude is interpolated as a plain number, which is right for one city
// and wrong only for a move across the antimeridian (180 deg).

import { distanceM, lerpAngle } from './geo.js';

// How long a car takes from where it is to its new target: the snapshot
// interval, DISPATCHER_SNAPSHOT_INTERVAL_S = 2 in realtime/app/config.py. A
// car then arrives about when the next snapshot gives it a new target.
export const CAR_MOTION_MS = 2000;

// A move longer than this from where a car is shown to its new position is not
// driving (in 2 s a car does ~28 m at 50 km/h, ~61 m at 110 km/h): the car came
// back after a lost connection or its GPS jumped. It is put on its new place at
// once instead of sliding across the city.
export const TELEPORT_M = 500;

/**
 * A motion engine for the cars of one map.
 *
 *   applySnapshot(drivers, nowMs, { snap })
 *     drivers: [{ id, lat, lon, heading, status, connected }] (parsed, see
 *     dispatcherSnapshot.js). New cars appear on their place, missing ones
 *     are dropped, the rest drive from where they are to the new position.
 *     snap: true puts every car on its target at once (the first snapshot
 *     after a reconnect, a tab coming back from the background, reduced
 *     motion).
 *
 *   sample(nowMs)
 *     -> Map<id, { lat, lon, heading, status, connected, settled, rev }>
 *     Every car at `nowMs`.
 *     rev: a new value whenever anything the map shows changes (position,
 *       heading, status, connection). A marker drawn at some rev needs no
 *       update while rev stays the same, even if the map skipped the car for a
 *       while (off screen). Values come from one counter for the whole engine
 *       and are never reused, so a car dropped and seen again at once (two
 *       snapshots between frames) still gets a rev its old marker never had.
 *     settled: the car is on its target and will not move until the next
 *       snapshot. Not a reason to skip a marker on its own: a parked car can
 *       still change status, so the map goes by rev.
 *
 *   settle()
 *     Ends every move at once: each car is on its target, and the next
 *     snapshot starts from there. For a tab back from the background, whose
 *     map should show where the cars are, not replay where they were.
 *
 * sample() runs every frame for up to a thousand cars, so it allocates
 * nothing, and a car that has arrived costs nothing until the next snapshot.
 * The price is aliasing, which the caller must respect:
 *   - it is the same Map every time, updated in place: a removed car is simply
 *     gone from it, so the map keeps its own id -> marker registry and drops
 *     markers whose id is no longer there;
 *   - keep ids, not the car objects: a car dropped and seen again later is a
 *     new object;
 *   - read only, and never call applySnapshot while iterating the Map.
 *
 * Time is whatever clock the caller passes (performance.now() on the map),
 * as long as both methods get the same one.
 */
export function createMotion() {
  // id -> { from, to, startMs, done, view }; `view` is what sample() hands out.
  const cars = new Map();
  const views = new Map();
  // The source of every rev: one counter, so no two states share a value.
  let revision = 0;

  function applySnapshot(drivers, nowMs, { snap = false } = {}) {
    const seen = new Set();

    for (const driver of drivers) {
      seen.add(driver.id);
      const car = cars.get(driver.id);
      if (car === undefined) {
        addCar(driver);
        continue;
      }

      const current = positionAt(car, nowMs);
      // A phone that reports no heading (the car stopped) keeps the last one.
      const heading = driver.heading ?? current.heading;
      const target = { lat: driver.lat, lon: driver.lon, heading };

      car.from =
        snap || distanceM(current, target) > TELEPORT_M ? target : current;
      car.to = target;
      car.startMs = nowMs;
      // Moved or not, the next sample() looks at it again.
      car.done = false;

      const { view } = car;
      if (
        view.status !== driver.status ||
        view.connected !== driver.connected
      ) {
        view.status = driver.status;
        view.connected = driver.connected;
        view.rev = ++revision;
      }
    }

    for (const id of cars.keys()) {
      if (!seen.has(id)) {
        cars.delete(id);
        views.delete(id);
      }
    }
  }

  function addCar(driver) {
    const place = { lat: driver.lat, lon: driver.lon, heading: driver.heading };
    const view = {
      lat: place.lat,
      lon: place.lon,
      heading: place.heading,
      status: driver.status,
      connected: driver.connected,
      settled: true,
      rev: ++revision,
    };
    // On its place from the first frame: nothing to animate.
    cars.set(driver.id, {
      from: place,
      to: place,
      startMs: 0,
      done: true,
      view,
    });
    views.set(driver.id, view);
  }

  function sample(nowMs) {
    for (const car of cars.values()) {
      if (car.done) continue;

      const { from, to, view } = car;
      const t = progress(car, nowMs);
      let lat = to.lat;
      let lon = to.lon;
      let heading = to.heading;
      if (t < 1) {
        lat = from.lat + (to.lat - from.lat) * t;
        lon = from.lon + (to.lon - from.lon) * t;
        heading = lerpAngle(from.heading, to.heading, t);
      }

      if (lat !== view.lat || lon !== view.lon || heading !== view.heading) {
        view.lat = lat;
        view.lon = lon;
        view.heading = heading;
        view.rev = ++revision;
      }
      view.settled = t >= 1;
      car.done = view.settled;
    }
    return views;
  }

  function settle() {
    for (const car of cars.values()) {
      car.from = car.to;
      // The next sample() puts the car on its target once, then skips it.
      car.done = false;
    }
  }

  return { applySnapshot, sample, settle };
}

// How far along its move a car is, 0..1. A car whose target is where it
// already stands is done at once: there is nothing to animate.
function progress(car, nowMs) {
  const { from, to } = car;
  if (from.lat === to.lat && from.lon === to.lon && from.heading === to.heading)
    return 1;
  const t = (nowMs - car.startMs) / CAR_MOTION_MS;
  return Math.min(Math.max(t, 0), 1);
}

// Where a car is at `nowMs`, as a fresh point (unlike sample(), which reuses
// its objects): it becomes the start of the car's next move.
function positionAt(car, nowMs) {
  const t = progress(car, nowMs);
  const { from, to } = car;
  return {
    lat: from.lat + (to.lat - from.lat) * t,
    lon: from.lon + (to.lon - from.lon) * t,
    heading: lerpAngle(from.heading, to.heading, t),
  };
}
