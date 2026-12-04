// Geo helpers: distances between points on the map and turning a car's
// heading the short way round.
import { describe, it, expect } from 'vitest';

import { distanceM, lerpAngle, normalizeHeading } from './geo.js';

// Central Square of Chernivtsi.
const SQUARE = { lat: 48.2915, lon: 25.9403 };

describe('distanceM', () => {
  it('is zero between a point and itself', () => {
    expect(distanceM(SQUARE, SQUARE)).toBe(0);
  });

  it('measures 0.01 degrees of latitude as about 1112 m', () => {
    // Along a meridian the distance is the arc itself:
    // 0.01 deg * pi / 180 * 6371008.8 m = 1111.95 m.
    const north = { lat: SQUARE.lat + 0.01, lon: SQUARE.lon };

    expect(distanceM(SQUARE, north)).toBeCloseTo(1111.95, 1);
  });

  it('measures 0.01 degrees of longitude in Chernivtsi as about 740 m', () => {
    // A degree of longitude shrinks with cos(latitude):
    // 1111.95 m * cos(48.2915 deg) = 739.83 m; the arc and this flat estimate
    // agree to centimetres at this size.
    const east = { lat: SQUARE.lat, lon: SQUARE.lon + 0.01 };

    expect(distanceM(SQUARE, east)).toBeCloseTo(739.83, 1);
  });

  it('is the same both ways', () => {
    const station = { lat: 48.2665, lon: 25.952 };

    expect(distanceM(SQUARE, station)).toBe(distanceM(station, SQUARE));
  });

  it('stays a number for points on opposite sides of the Earth', () => {
    const antipode = { lat: -SQUARE.lat, lon: SQUARE.lon - 180 };

    // Half the circumference: pi * R.
    expect(distanceM(SQUARE, antipode)).toBeCloseTo(Math.PI * 6371008.8, 0);
  });
});

describe('normalizeHeading', () => {
  it.each([
    [0, 0],
    [90, 90],
    [359.5, 359.5],
    [360, 0],
    [370, 10],
    [-10, 350],
    [-360, 0],
    [-730, 350],
  ])('turns %d degrees into %d', (degrees, heading) => {
    expect(normalizeHeading(degrees)).toBe(heading);
  });

  it('never gives negative zero', () => {
    expect(Object.is(normalizeHeading(-360), 0)).toBe(true);
  });

  it('never gives 360 for an angle a hair below zero', () => {
    // -1e-15 + 360 rounds to exactly 360 in floating point.
    expect(normalizeHeading(-1e-15)).toBe(0);
  });
});

describe('lerpAngle', () => {
  it('goes halfway between two headings', () => {
    expect(lerpAngle(10, 50, 0.5)).toBe(30);
  });

  it('starts at the first heading and ends at the second', () => {
    expect(lerpAngle(10, 50, 0)).toBe(10);
    expect(lerpAngle(10, 50, 1)).toBe(50);
  });

  it('turns from 350 to 10 through 0, not back through 180', () => {
    expect(lerpAngle(350, 10, 0.25)).toBe(355);
    expect(lerpAngle(350, 10, 0.5)).toBe(0);
    expect(lerpAngle(350, 10, 1)).toBe(10);
  });

  it('turns from 10 to 350 through 0 as well', () => {
    expect(lerpAngle(10, 350, 0.5)).toBe(0);
    expect(lerpAngle(10, 350, 0.75)).toBe(355);
  });

  it('ends inside 0..360 when the turn lands on north', () => {
    // 0.3 + (-0.3) * 1 leaves a remainder just below zero.
    expect(lerpAngle(0.3, 0, 1)).toBe(0);
  });

  it('turns clockwise between two opposite headings', () => {
    expect(lerpAngle(10, 190, 0.5)).toBe(100);
    expect(lerpAngle(190, 10, 0.5)).toBe(280);
  });

  it('keeps the heading it had when the new one is unknown', () => {
    expect(lerpAngle(120, null, 0.5)).toBe(120);
  });

  it('takes the new heading at once when the old one is unknown', () => {
    expect(lerpAngle(null, 120, 0.1)).toBe(120);
  });

  it('stays unknown when both are unknown', () => {
    expect(lerpAngle(null, null, 0.5)).toBeNull();
  });
});
