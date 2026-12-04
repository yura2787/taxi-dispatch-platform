import { DivIcon } from 'leaflet';

import './CarsLayer.css';

// The marker of a car on the dispatcher map.
//
// Status is never shown by colour alone (green and orange look alike to
// colour-blind users): each status has its own shape as well, and the legend
// names them. available - a green circle, offered - an orange diamond,
// on_trip - a blue square. A car whose connection dropped keeps its shape but
// turns grey, faint and dashed. An arrow outside the shape points where the
// car is heading, and is hidden while the heading is unknown.
//
// Every marker has the same markup with all three shapes in it; CSS classes
// on the marker element pick the shape and the colour. A status change is a
// class change, not a new icon: with a thousand cars the layer never rebuilds
// DOM for it. Only the arrow turns: turning the whole marker would make a
// square look like a diamond.

// Marker size in CSS pixels; the anchor is its centre, which is the car's
// position. The drawing below is in a 28 x 28 box scaled to this size: the
// shapes reach 7.5 units from the centre, the arrow starts at 8.
const SIZE = 28;

// The arrow comes last, so where it meets a shape's corner it is on top.
// Exported for the legend, which shows the very same shapes with the same
// classes, so the two can never drift apart.
export const CAR_MARKUP =
  `<svg class="car__svg" viewBox="0 0 28 28" width="${SIZE}" height="${SIZE}" aria-hidden="true" focusable="false">` +
  '<circle class="car__shape car__shape--available" cx="14" cy="14" r="7"/>' +
  '<path class="car__shape car__shape--offered" d="M14 6.5 L21.5 14 L14 21.5 L6.5 14 Z"/>' +
  '<rect class="car__shape car__shape--on-trip" x="7.5" y="7.5" width="13" height="13" rx="2"/>' +
  '<g class="car__arrow"><path d="M14 1 L17.5 6 L10.5 6 Z"/></g>' +
  '</svg>';

// The class of each status a car on the map can have. Statuses come from
// utils/dispatcherSnapshot.js, which leaves out a car with any other.
const STATUS_CLASS = Object.freeze({
  available: 'car--available',
  offered: 'car--offered',
  on_trip: 'car--on-trip',
});
const STATUS_CLASSES = Object.values(STATUS_CLASS);

// Leaflet's DivIcon, with the marker hidden from screen readers from the
// moment it is built: a picture for sighted users only. What each car is, in
// words, is in the panel and its counters, not in a thousand unlabelled map
// markers.
class CarIcon extends DivIcon {
  createIcon(oldIcon) {
    const element = super.createIcon(oldIcon);
    element.setAttribute('aria-hidden', 'true');
    return element;
  }
}

/**
 * The Leaflet icon of a car. One icon serves every marker: Leaflet builds a
 * new element from it for each, and paintCarStatus() / turnCar() style that
 * element afterwards. Until then it shows no shape and no arrow.
 */
export function createCarIcon() {
  return new CarIcon({
    // Replaces Leaflet's default 'leaflet-div-icon' (a white box). No heading
    // yet: no arrow pointing north by mistake.
    className: 'car car--no-heading',
    html: CAR_MARKUP,
    iconSize: [SIZE, SIZE],
    iconAnchor: [SIZE / 2, SIZE / 2],
  });
}

/**
 * Shows a car's status and connection on its marker element. Only its own
 * classes are touched: Leaflet keeps classes of its own on the same element.
 */
export function paintCarStatus(element, { status, connected }) {
  const statusClass = STATUS_CLASS[status];
  for (const name of STATUS_CLASSES) {
    element.classList.toggle(name, name === statusClass);
  }
  element.classList.toggle('car--offline', !connected);
}

/**
 * The arrow inside a marker element. The map layer looks it up once per
 * marker and keeps it, instead of searching for it on every frame.
 */
export function carArrow(element) {
  return element.querySelector('.car__arrow');
}

/**
 * Points a car's arrow (from carArrow) along `heading`, degrees clockwise
 * from north, or hides it while the heading is unknown (null).
 */
export function turnCar(element, arrow, heading) {
  const known = heading != null;
  element.classList.toggle('car--no-heading', !known);
  if (known) {
    arrow.style.transform = `rotate(${heading}deg)`;
  }
}
