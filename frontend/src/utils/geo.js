// Distances and compass headings for points on the map.
//
// Points are {lat, lon} in degrees, as everywhere in the API. Headings are
// degrees clockwise from north, in [0, 360), as phones report them.

// The mean radius of the Earth (IUGG). Over a city the haversine formula with
// it is off by well under 0.5 %, more than enough to tell a car that drove on
// from one that jumped across town.
const EARTH_RADIUS_M = 6371008.8;

const toRadians = (degrees) => (degrees * Math.PI) / 180;

/** The great-circle distance between two points, in metres (haversine). */
export function distanceM(a, b) {
  const dLat = toRadians(b.lat - a.lat);
  const dLon = toRadians(b.lon - a.lon);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRadians(a.lat)) *
      Math.cos(toRadians(b.lat)) *
      Math.sin(dLon / 2) ** 2;
  // min(): rounding can push h a hair above 1 for nearly opposite points,
  // and asin of that is NaN.
  return 2 * EARTH_RADIUS_M * Math.asin(Math.sqrt(Math.min(h, 1)));
}

/** Any angle in degrees as a heading in [0, 360): -10 -> 350, 370 -> 10. */
export function normalizeHeading(degrees) {
  const remainder = degrees % 360;
  // + 0 turns -0 into 0, so -360 does not come out as -0.
  const heading = (remainder < 0 ? remainder + 360 : remainder) + 0;
  // A remainder a hair below 0 (-1e-15) plus 360 rounds to exactly 360.
  return heading >= 360 ? 0 : heading;
}

/**
 * The heading a fraction `t` (0..1) of the way from `from` to `to`, turning
 * the short way round: 350 -> 10 goes through 0, not back through 180. Two
 * headings exactly opposite turn clockwise. `t` outside 0..1 would carry on
 * past `to`; callers keep it in range.
 *
 * A missing heading (null: the phone reported none, the car stood still)
 * takes the other one as it is, without turning: a car that starts to move
 * points where it goes, and one that stops keeps pointing where it went.
 */
export function lerpAngle(from, to, t) {
  if (to == null) return from;
  if (from == null) return to;
  let delta = normalizeHeading(to - from);
  // The short way: a turn of more than half a circle is a turn the other way.
  if (delta > 180) delta -= 360;
  return normalizeHeading(from + delta * t);
}
