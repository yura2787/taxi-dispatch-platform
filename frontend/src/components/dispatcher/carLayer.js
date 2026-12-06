import { marker as createMarker } from 'leaflet';

import { carArrow, createCarIcon, paintCarStatus, turnCar } from './carIcon.js';

// How far past the visible map a car still gets its marker moved, as a share
// of the view on each side: a car about to drive into view is already where
// it should be when it appears.
const VIEW_PAD = 0.2;

// The time to sample at with reduced motion: past the end of every move, so
// each car is shown on its target and never in between.
const END_OF_MOVE = Infinity;

/**
 * The cars of the dispatcher map, drawn outside React.
 *
 * One requestAnimationFrame loop: every frame asks the motion engine
 * (utils/carMotion.js) where each car is and moves its Leaflet marker there.
 * React never re-renders for it, so a thousand cars at 60 frames a second
 * cost DOM writes for the cars that actually moved, and nothing more:
 *   - a marker is touched only when its car's rev changed since it was drawn;
 *   - a car outside the visible map (with some margin) is not touched at all;
 *     its rev stays behind, so it is drawn as soon as it comes into view;
 *   - a status change is a class change (carIcon.js), not a new marker.
 *
 * Reduced motion: every car is put straight on its target, once per
 * snapshot, with nothing in between.
 * A tab back from the background: the browser paused the loop while the
 * snapshots kept coming, so every move is ended at once (motion.settle())
 * instead of replaying the last seconds.
 *
 * The same interface (createCarLayer -> { destroy }) would fit a canvas
 * layer, should DOM markers ever be too slow for the city.
 *
 * Time and frames can be passed in, so tests drive the loop by hand.
 */
export function createCarLayer(
  map,
  motion,
  {
    reducedMotion = false,
    now = () => performance.now(),
    requestFrame = (callback) => window.requestAnimationFrame(callback),
    cancelFrame = (id) => window.cancelAnimationFrame(id),
  } = {}
) {
  const icon = createCarIcon();
  // id -> { marker, element, arrow, rev, lat, lon, status, connected, heading }
  const drawn = new Map();
  let frameId = null;
  // Leaflet animates a zoom by scaling the marker pane; a marker moved in the
  // middle of it would be placed for the old zoom and jump. Moves wait for
  // the zoom to end (their revs stay behind, so nothing is lost).
  let zooming = false;
  let reportedError = false;

  function draw() {
    const cars = motion.sample(reducedMotion ? END_OF_MOVE : now());

    for (const [id, entry] of drawn) {
      if (!cars.has(id)) {
        entry.marker.remove();
        drawn.delete(id);
      }
    }

    // Read once per frame into plain numbers: the check below runs for every
    // car that changed, and must not allocate.
    const view = map.getBounds().pad(VIEW_PAD);
    const south = view.getSouth();
    const north = view.getNorth();
    const west = view.getWest();
    const east = view.getEast();
    const inView = (lat, lon) =>
      lat >= south && lat <= north && lon >= west && lon <= east;

    for (const [id, car] of cars) {
      const entry = drawn.get(id);
      if (entry === undefined) {
        drawn.set(id, addCar(car));
      } else if (
        entry.rev !== car.rev &&
        !zooming &&
        // On screen before or after this move: a car that drives off screen
        // still has to leave it.
        (inView(car.lat, car.lon) || inView(entry.lat, entry.lon))
      ) {
        updateCar(entry, car);
      }
    }
  }

  function addCar(car) {
    const marker = createMarker([car.lat, car.lon], {
      icon,
      // Pictures, not controls: no clicks, no tab stops (spec: no clicking a
      // car in this stage).
      interactive: false,
      keyboard: false,
    }).addTo(map);
    const element = marker.getElement();
    const arrow = carArrow(element);
    paintCarStatus(element, car);
    turnCar(element, arrow, car.heading);
    return {
      marker,
      element,
      arrow,
      rev: car.rev,
      lat: car.lat,
      lon: car.lon,
      status: car.status,
      connected: car.connected,
      heading: car.heading,
    };
  }

  function updateCar(entry, car) {
    if (car.lat !== entry.lat || car.lon !== entry.lon) {
      entry.marker.setLatLng([car.lat, car.lon]);
      entry.lat = car.lat;
      entry.lon = car.lon;
    }
    if (car.status !== entry.status || car.connected !== entry.connected) {
      paintCarStatus(entry.element, car);
      entry.status = car.status;
      entry.connected = car.connected;
    }
    if (car.heading !== entry.heading) {
      turnCar(entry.element, entry.arrow, car.heading);
      entry.heading = car.heading;
    }
    entry.rev = car.rev;
  }

  // A frame that throws (a bug, or Leaflet caught mid-change) must not freeze
  // the map for good: the loop goes on, and the console gets the first error
  // only, not sixty a second.
  function frame() {
    try {
      draw();
    } catch (error) {
      if (!reportedError) {
        reportedError = true;
        console.error('Dispatcher map: drawing the cars failed', error);
      }
    }
    frameId = requestFrame(frame);
  }

  function onVisibilityChange() {
    if (document.visibilityState === 'visible') motion.settle();
  }

  const onZoomStart = () => {
    zooming = true;
  };
  const onZoomEnd = () => {
    zooming = false;
  };

  // A layer is also rebuilt when reduced motion is switched off mid-way: the
  // cars then start from their targets, not from where the engine had them.
  motion.settle();
  document.addEventListener('visibilitychange', onVisibilityChange);
  map.on('zoomstart', onZoomStart);
  map.on('zoomend', onZoomEnd);
  frameId = requestFrame(frame);

  return {
    destroy() {
      cancelFrame(frameId);
      frameId = null;
      document.removeEventListener('visibilitychange', onVisibilityChange);
      map.off('zoomstart', onZoomStart);
      map.off('zoomend', onZoomEnd);
      for (const entry of drawn.values()) entry.marker.remove();
      drawn.clear();
    },
  };
}
