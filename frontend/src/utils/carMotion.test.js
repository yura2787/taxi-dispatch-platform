// Car motion: where each car on the dispatcher map is between two snapshots.
// Time is passed in by hand (milliseconds), so every position is exact.
import { describe, it, expect } from 'vitest';

import { CAR_MOTION_MS, TELEPORT_M, createMotion } from './carMotion.js';
import { distanceM } from './geo.js';

// A street corner in Chernivtsi and a point ~111 m north of it: a long hop
// for 2 s, but well under TELEPORT_M, so it is animated.
const START = { lat: 48.29, lon: 25.94 };
const NEAR = { lat: 48.291, lon: 25.94 };
// ~1.1 km away: farther than any car drives in one interval.
const FAR = { lat: 48.3, lon: 25.94 };

// A point due north of START at `metres` from it.
function northOfStart(metres) {
  const degreesPerMetre = 0.001 / distanceM(START, NEAR);
  return { lat: START.lat + metres * degreesPerMetre, lon: START.lon };
}

// A parsed snapshot driver (see dispatcherSnapshot.js), available and online.
function makeDriver({
  id = 1,
  lat = START.lat,
  lon = START.lon,
  heading = 0,
  status = 'available',
  connected = true,
} = {}) {
  return { id, lat, lon, heading, status, connected };
}

// The engine with one car already on START at time 0.
function motionWithCar(driver = {}) {
  const motion = createMotion();
  motion.applySnapshot([makeDriver(driver)], 0);
  return motion;
}

// A copy of one car at `nowMs`: sample() reuses its objects.
function carAt(motion, nowMs, id = 1) {
  const car = motion.sample(nowMs).get(id);
  return car === undefined ? undefined : { ...car };
}

describe('createMotion', () => {
  // ---------------------------------------------------------------------
  // Driving between snapshots
  // ---------------------------------------------------------------------

  it('puts a new car on its place at once, with nothing to animate', () => {
    const motion = createMotion();

    motion.applySnapshot([makeDriver({ heading: 90 })], 1000);

    expect(carAt(motion, 1000)).toEqual({
      lat: START.lat,
      lon: START.lon,
      heading: 90,
      status: 'available',
      connected: true,
      settled: true,
      rev: expect.any(Number),
    });
  });

  it('is halfway to the new position halfway through the motion time', () => {
    const motion = motionWithCar();

    motion.applySnapshot([makeDriver(NEAR)], 1000);

    const car = carAt(motion, 1000 + CAR_MOTION_MS / 2);
    expect(car.lat).toBeCloseTo((START.lat + NEAR.lat) / 2, 9);
    expect(car.lon).toBeCloseTo(START.lon, 9);
    expect(car.settled).toBe(false);
  });

  it('starts the move where the car stood', () => {
    const motion = motionWithCar();

    motion.applySnapshot([makeDriver(NEAR)], 1000);

    expect(carAt(motion, 1000)).toMatchObject({ ...START, settled: false });
  });

  it('ends exactly on the new position and settles there', () => {
    const motion = motionWithCar();
    motion.applySnapshot([makeDriver(NEAR)], 1000);

    const arrived = carAt(motion, 1000 + CAR_MOTION_MS);
    const later = carAt(motion, 1000 + 10 * CAR_MOTION_MS);

    // Exactly the target, not "very close": the move never overshoots.
    expect(arrived).toMatchObject({ ...NEAR, settled: true });
    expect(later).toEqual(arrived);
  });

  it('continues from where the car is when a snapshot comes mid-move, without a jump', () => {
    const motion = motionWithCar({ heading: 0 });
    motion.applySnapshot([makeDriver({ ...NEAR, heading: 40 })], 0);
    const midway = carAt(motion, CAR_MOTION_MS / 2);

    const further = { lat: NEAR.lat + 0.001, lon: NEAR.lon };
    motion.applySnapshot(
      [makeDriver({ ...further, heading: 80 })],
      CAR_MOTION_MS / 2
    );

    // The same place and heading right after the new snapshot as before it.
    expect(carAt(motion, CAR_MOTION_MS / 2)).toMatchObject({
      lat: midway.lat,
      lon: midway.lon,
      heading: midway.heading,
    });
    // And the new move takes the full motion time from there.
    expect(carAt(motion, CAR_MOTION_MS / 2 + CAR_MOTION_MS)).toMatchObject({
      ...further,
      heading: 80,
    });
  });

  it('is settled at once when a snapshot finds the car where it already is', () => {
    const motion = motionWithCar();

    motion.applySnapshot([makeDriver()], 1000);

    expect(carAt(motion, 1000).settled).toBe(true);
  });

  it('is settled at once when a parked car still has no heading', () => {
    const motion = motionWithCar({ heading: null });

    motion.applySnapshot([makeDriver({ heading: null })], 1000);

    expect(carAt(motion, 1000).settled).toBe(true);
  });

  it('turns a car in place when only its heading changed', () => {
    const motion = motionWithCar({ heading: 0 });

    motion.applySnapshot([makeDriver({ heading: 90 })], 0);

    expect(carAt(motion, CAR_MOTION_MS / 2)).toMatchObject({
      ...START,
      heading: 45,
      settled: false,
    });
    expect(carAt(motion, CAR_MOTION_MS)).toMatchObject({
      heading: 90,
      settled: true,
    });
  });

  it('stays at the start for a time before the move began', () => {
    const motion = motionWithCar();
    motion.applySnapshot([makeDriver(NEAR)], 1000);

    expect(carAt(motion, 500)).toMatchObject(START);
  });

  // ---------------------------------------------------------------------
  // Cars that come, go and jump
  // ---------------------------------------------------------------------

  it('drops a car that is missing from the snapshot', () => {
    const motion = createMotion();
    motion.applySnapshot([makeDriver({ id: 1 }), makeDriver({ id: 2 })], 0);
    const cars = motion.sample(0);

    motion.applySnapshot([makeDriver({ id: 2 })], 2000);

    // The very Map handed out before no longer has the car.
    expect([...motion.sample(2000).keys()]).toEqual([2]);
    expect(cars.has(1)).toBe(false);
  });

  it('puts a car that was dropped and came back on its new place, without sliding', () => {
    const motion = motionWithCar();
    motion.applySnapshot([], 2000);

    motion.applySnapshot([makeDriver(NEAR)], 4000);

    expect(carAt(motion, 4000)).toMatchObject({ ...NEAR, settled: true });
  });

  it('takes the last entry when a snapshot lists a car twice', () => {
    const motion = createMotion();

    motion.applySnapshot(
      [makeDriver({ ...START }), makeDriver({ ...NEAR, status: 'offered' })],
      0
    );

    const cars = motion.sample(CAR_MOTION_MS);
    expect(cars.size).toBe(1);
    expect(cars.get(1)).toMatchObject({ ...NEAR, status: 'offered' });
  });

  it('puts a car that jumped farther than the teleport distance on its new place at once', () => {
    const motion = motionWithCar();

    motion.applySnapshot([makeDriver(FAR)], 1000);

    expect(carAt(motion, 1000)).toMatchObject({ ...FAR, settled: true });
  });

  it('teleports just over the teleport distance and drives just under it', () => {
    const over = motionWithCar();
    const under = motionWithCar();

    over.applySnapshot([makeDriver(northOfStart(TELEPORT_M + 10))], 1000);
    under.applySnapshot([makeDriver(northOfStart(TELEPORT_M - 10))], 1000);

    expect(carAt(over, 1000).settled).toBe(true);
    expect(carAt(under, 1000)).toMatchObject({ ...START, settled: false });
  });

  it('keeps the last heading of a car that teleported without one', () => {
    const motion = motionWithCar({ heading: 200 });

    motion.applySnapshot([makeDriver({ ...FAR, heading: null })], 1000);

    expect(carAt(motion, 1000).heading).toBe(200);
  });

  it('puts every car on its new place at once with snap', () => {
    const motion = createMotion();
    motion.applySnapshot([makeDriver({ id: 1 }), makeDriver({ id: 2 })], 0);

    motion.applySnapshot(
      [makeDriver({ id: 1, ...NEAR }), makeDriver({ id: 2, ...NEAR })],
      1000,
      { snap: true }
    );

    const cars = motion.sample(1000);
    for (const id of [1, 2]) {
      expect(cars.get(id)).toMatchObject({ ...NEAR, settled: true });
    }
  });

  // ---------------------------------------------------------------------
  // Heading, status and connection
  // ---------------------------------------------------------------------

  it('turns the short way round, from 350 to 10 through 0', () => {
    const motion = motionWithCar({ heading: 350 });

    motion.applySnapshot([makeDriver({ ...NEAR, heading: 10 })], 0);

    expect(carAt(motion, CAR_MOTION_MS / 2).heading).toBeCloseTo(0, 9);
    expect(carAt(motion, CAR_MOTION_MS).heading).toBe(10);
  });

  it('keeps the last heading when the snapshot has none', () => {
    const motion = motionWithCar({ heading: 120 });

    motion.applySnapshot([makeDriver({ ...NEAR, heading: null })], 0);

    expect(carAt(motion, CAR_MOTION_MS / 2).heading).toBe(120);
    expect(carAt(motion, CAR_MOTION_MS).heading).toBe(120);
  });

  it('keeps a heading of a car that never had one unknown', () => {
    const motion = motionWithCar({ heading: null });

    motion.applySnapshot([makeDriver({ ...NEAR, heading: null })], 0);

    expect(carAt(motion, CAR_MOTION_MS / 2).heading).toBeNull();
  });

  it('changes status and connection with the snapshot, not with the move', () => {
    const motion = motionWithCar();

    motion.applySnapshot(
      [makeDriver({ ...NEAR, status: 'on_trip', connected: false })],
      0
    );

    expect(carAt(motion, 0)).toMatchObject({
      status: 'on_trip',
      connected: false,
    });
  });

  // ---------------------------------------------------------------------
  // Revisions: what the map needs to redraw
  // ---------------------------------------------------------------------

  it('moves the revision on when a parked car only changes status', () => {
    const motion = motionWithCar();
    const before = carAt(motion, 0).rev;

    motion.applySnapshot([makeDriver({ status: 'offered' })], 1000);

    const car = carAt(motion, 1000);
    // Parked and settled, yet the map must redraw it: rev says so.
    expect(car.settled).toBe(true);
    expect(car.rev).toBeGreaterThan(before);
  });

  it('moves the revision on when a parked car loses its connection', () => {
    const motion = motionWithCar();
    const before = carAt(motion, 0).rev;

    motion.applySnapshot([makeDriver({ connected: false })], 1000);

    expect(carAt(motion, 1000).rev).toBeGreaterThan(before);
  });

  it('moves the revision on when a car teleports', () => {
    const motion = motionWithCar();
    const before = carAt(motion, 0).rev;

    motion.applySnapshot([makeDriver(FAR)], 1000);

    expect(carAt(motion, 1000).rev).toBeGreaterThan(before);
  });

  it('gives a car dropped and seen again between two frames a new revision', () => {
    const motion = motionWithCar();
    const before = carAt(motion, 0).rev;

    // Two snapshots handled before the next frame: gone, then back elsewhere.
    motion.applySnapshot([], 2000);
    motion.applySnapshot([makeDriver(NEAR)], 2000);

    // The map still has the old marker at `before`; a new rev makes it move.
    expect(carAt(motion, 2000).rev).not.toBe(before);
  });

  it('never gives two cars the same revision', () => {
    const motion = createMotion();

    motion.applySnapshot([makeDriver({ id: 1 }), makeDriver({ id: 2 })], 0);

    const cars = motion.sample(0);
    expect(cars.get(1).rev).not.toBe(cars.get(2).rev);
  });

  it('keeps the revision when a snapshot changes nothing', () => {
    const motion = motionWithCar();
    const before = carAt(motion, 0).rev;

    motion.applySnapshot([makeDriver()], 2000);

    expect(carAt(motion, 2000).rev).toBe(before);
  });

  it('moves the revision on every frame of a move and stops on arrival', () => {
    const motion = motionWithCar();
    motion.applySnapshot([makeDriver(NEAR)], 0);

    const revs = [500, 1000, 1500, CAR_MOTION_MS, 3000, 4000].map(
      (nowMs) => carAt(motion, nowMs).rev
    );

    expect(revs[1]).toBeGreaterThan(revs[0]);
    expect(revs[2]).toBeGreaterThan(revs[1]);
    expect(revs[3]).toBeGreaterThan(revs[2]);
    // Arrived: nothing changes, so nothing to redraw.
    expect(revs[4]).toBe(revs[3]);
    expect(revs[5]).toBe(revs[3]);
  });

  // ---------------------------------------------------------------------
  // Sampling
  // ---------------------------------------------------------------------

  it('hands out the same objects every frame instead of new ones', () => {
    const motion = motionWithCar();
    motion.applySnapshot([makeDriver(NEAR)], 0);

    const first = motion.sample(100);
    const firstCar = first.get(1);
    const second = motion.sample(200);

    // A thousand cars at 60 frames a second must not churn the garbage
    // collector: the map and its cars are reused and updated in place.
    expect(second).toBe(first);
    expect(second.get(1)).toBe(firstCar);
  });

  // ---------------------------------------------------------------------
  // Settling
  // ---------------------------------------------------------------------

  it('puts every moving car on its target at once when settled', () => {
    const motion = motionWithCar({ heading: 0 });
    motion.applySnapshot([makeDriver({ ...NEAR, heading: 90 })], 0);

    motion.settle();

    expect(carAt(motion, CAR_MOTION_MS / 4)).toMatchObject({
      ...NEAR,
      heading: 90,
      settled: true,
    });
  });

  it('starts the next move from the target it settled on, not from mid-way', () => {
    const motion = motionWithCar();
    motion.applySnapshot([makeDriver(NEAR)], 0);
    motion.settle();
    motion.sample(CAR_MOTION_MS / 4);

    const further = { lat: NEAR.lat + 0.001, lon: NEAR.lon };
    motion.applySnapshot([makeDriver(further)], CAR_MOTION_MS / 4);

    // Without settle() the engine would still think the car was a quarter of
    // the way from START, and the marker would jump back there.
    expect(carAt(motion, CAR_MOTION_MS / 4)).toMatchObject(NEAR);
  });

  it('changes nothing for cars that were already on their targets', () => {
    const motion = motionWithCar();
    const before = carAt(motion, 0);

    motion.settle();

    expect(carAt(motion, 1000)).toEqual(before);
  });

  it('has no cars before the first snapshot', () => {
    const motion = createMotion();

    expect(motion.sample(0).size).toBe(0);
  });
});
