// Car layer: the markers of the dispatcher map, moved by the motion engine
// once per animation frame. A real Leaflet map runs in jsdom (it has no layout
// there, so the visible area is given by hand); frames and time are driven by
// the test. The markers' DOM is what the layer produces, so the tests look at
// it directly.
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { latLngBounds, map as createMap } from 'leaflet';

import { createMotion } from '../../utils/carMotion.js';
import { createCarLayer } from './carLayer.js';

const START = { lat: 48.29, lon: 25.94 };
const NEAR = { lat: 48.291, lon: 25.94 };
const WHOLE_WORLD = latLngBounds([-90, -180], [90, 180]);
const FAR_AWAY = latLngBounds([10, 10], [11, 11]);

// A parsed snapshot driver (see utils/dispatcherSnapshot.js).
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

let map;
let motion;
let clock;
let frames;
let layer;

// Builds the layer on the test's clock and frame queue.
function startLayer(options = {}) {
  layer = createCarLayer(map, motion, {
    now: () => clock,
    requestFrame: (callback) => frames.push(callback),
    cancelFrame: vi.fn(),
    ...options,
  });
  return layer;
}

// Runs the next animation frame at time `at`.
function frameAt(at) {
  clock = at;
  const callback = frames.shift();
  callback();
}

const markerElements = () => [
  ...map.getPane('markerPane').querySelectorAll('.car'),
];

// The one marker on the map, as Leaflet holds it.
function onlyMarker() {
  const markers = [];
  map.eachLayer((layer) => {
    if (layer.getLatLng) markers.push(layer);
  });
  expect(markers).toHaveLength(1);
  return markers[0];
}

describe('createCarLayer', () => {
  beforeEach(() => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    map = createMap(container).setView([START.lat, START.lon], 14);
    vi.spyOn(map, 'getBounds').mockReturnValue(WHOLE_WORLD);
    motion = createMotion();
    clock = 0;
    frames = [];
  });

  afterEach(() => {
    layer?.destroy();
    layer = null;
    map.remove();
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  // ---------------------------------------------------------------------
  // Markers
  // ---------------------------------------------------------------------

  it('draws a marker for every car, shaped and coloured by its status', () => {
    motion.applySnapshot(
      [
        makeDriver({ id: 1, status: 'available' }),
        makeDriver({ id: 2, status: 'on_trip', connected: false }),
      ],
      0
    );
    startLayer();

    frameAt(0);

    const [available, onTrip] = markerElements();
    expect(markerElements()).toHaveLength(2);
    expect(available).toHaveClass('car--available');
    expect(available).not.toHaveClass('car--offline');
    expect(onTrip).toHaveClass('car--on-trip', 'car--offline');
  });

  it('makes markers that take no clicks and no keyboard focus', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();

    frameAt(0);

    const [element] = markerElements();
    expect(element).not.toHaveAttribute('tabindex');
    expect(element).not.toHaveClass('leaflet-interactive');
  });

  it('drives a marker to its new position and stops it there', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);

    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(1000);
    const halfway = onlyMarker().getLatLng();
    frameAt(2000);
    const arrived = onlyMarker().getLatLng();

    expect(halfway.lat).toBeCloseTo((START.lat + NEAR.lat) / 2, 9);
    expect(arrived.lat).toBe(NEAR.lat);
  });

  it('leaves a marker alone once its car has arrived', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);
    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(2000);
    const setLatLng = vi.spyOn(onlyMarker(), 'setLatLng');

    frameAt(3000);
    frameAt(4000);

    expect(setLatLng).not.toHaveBeenCalled();
  });

  it('removes the marker of a car that left the snapshot', () => {
    motion.applySnapshot([makeDriver({ id: 1 }), makeDriver({ id: 2 })], 0);
    startLayer();
    frameAt(0);

    motion.applySnapshot([makeDriver({ id: 2 })], 2000);
    frameAt(2000);

    expect(markerElements()).toHaveLength(1);
  });

  it('changes the class of the same marker when the status changes', () => {
    motion.applySnapshot([makeDriver({ status: 'available' })], 0);
    startLayer();
    frameAt(0);
    const [before] = markerElements();

    motion.applySnapshot([makeDriver({ status: 'offered' })], 2000);
    frameAt(2000);

    const [after] = markerElements();
    expect(after).toBe(before);
    expect(after).toHaveClass('car--offered');
    expect(after).not.toHaveClass('car--available');
  });

  it('turns the arrow inside the marker, not the marker itself', () => {
    motion.applySnapshot([makeDriver({ heading: 0 })], 0);
    startLayer();
    frameAt(0);

    motion.applySnapshot([makeDriver({ heading: 90 })], 0);
    frameAt(2000);

    const [element] = markerElements();
    expect(element.querySelector('.car__arrow').style.transform).toBe(
      'rotate(90deg)'
    );
    // Leaflet positions the marker with its own translate; no rotation there.
    expect(element.style.transform).not.toContain('rotate');
  });

  // ---------------------------------------------------------------------
  // Off screen
  // ---------------------------------------------------------------------

  it('does not move a marker that stays outside the visible map', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);
    map.getBounds.mockReturnValue(FAR_AWAY);
    const setLatLng = vi.spyOn(onlyMarker(), 'setLatLng');

    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(1000);

    expect(setLatLng).not.toHaveBeenCalled();
  });

  it('moves a car that drives off screen until it is out of sight', () => {
    // A view around START only; NEAR (~111 m north) is far outside it, and
    // so is the halfway point.
    const north = START.lat + 0.0002;
    map.getBounds.mockReturnValue(
      latLngBounds(
        [START.lat - 0.0002, START.lon - 0.0002],
        [north, START.lon + 0.0002]
      )
    );
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);

    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(1000);

    // It was on screen before this step, so it is moved off it rather than
    // left standing at the edge as if it had stopped there.
    expect(onlyMarker().getLatLng().lat).toBeGreaterThan(north);
  });

  it('catches the marker up as soon as its car is in view again', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);
    map.getBounds.mockReturnValue(FAR_AWAY);
    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(2000);

    map.getBounds.mockReturnValue(WHOLE_WORLD);
    frameAt(2100);

    expect(onlyMarker().getLatLng().lat).toBe(NEAR.lat);
  });

  it('holds markers still while the map animates a zoom, then catches up', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);
    const setLatLng = vi.spyOn(onlyMarker(), 'setLatLng');

    map.fire('zoomstart');
    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(2000);
    const duringZoom = setLatLng.mock.calls.length;
    map.fire('zoomend');
    frameAt(2100);

    expect(duringZoom).toBe(0);
    expect(onlyMarker().getLatLng().lat).toBe(NEAR.lat);
  });

  // ---------------------------------------------------------------------
  // Errors
  // ---------------------------------------------------------------------

  it('keeps drawing after a frame that failed, and reports it once', () => {
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => {});
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    const broken = new Error('broken frame');
    vi.spyOn(motion, 'sample').mockImplementationOnce(() => {
      throw broken;
    });
    vi.spyOn(motion, 'sample').mockImplementationOnce(() => {
      throw broken;
    });

    frameAt(0);
    frameAt(16);
    vi.mocked(motion.sample).mockRestore();
    frameAt(32);

    expect(consoleError).toHaveBeenCalledOnce();
    expect(consoleError).toHaveBeenCalledWith(expect.any(String), broken);
    expect(markerElements()).toHaveLength(1);
  });

  // ---------------------------------------------------------------------
  // Reduced motion and the background tab
  // ---------------------------------------------------------------------

  it('puts the car straight on its new position with reduced motion', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer({ reducedMotion: true });
    frameAt(0);

    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(16);

    expect(onlyMarker().getLatLng().lat).toBe(NEAR.lat);
  });

  it('puts every car on its target when the tab comes back into view', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);
    motion.applySnapshot([makeDriver(NEAR)], 0);
    frameAt(500);
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');

    document.dispatchEvent(new Event('visibilitychange'));
    frameAt(600);

    expect(onlyMarker().getLatLng().lat).toBe(NEAR.lat);
  });

  it('keeps animating when the tab is only hidden', () => {
    motion.applySnapshot([makeDriver()], 0);
    startLayer();
    frameAt(0);
    motion.applySnapshot([makeDriver(NEAR)], 0);
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');

    document.dispatchEvent(new Event('visibilitychange'));
    frameAt(500);

    expect(onlyMarker().getLatLng().lat).toBeLessThan(NEAR.lat);
  });

  it('starts cars that were mid-move on their targets', () => {
    motion.applySnapshot([makeDriver()], 0);
    motion.applySnapshot([makeDriver(NEAR)], 0);

    startLayer();
    frameAt(500);

    expect(onlyMarker().getLatLng().lat).toBe(NEAR.lat);
  });

  // ---------------------------------------------------------------------
  // Teardown
  // ---------------------------------------------------------------------

  it('stops its frames and removes its markers when destroyed', () => {
    const cancelFrame = vi.fn();
    motion.applySnapshot([makeDriver({ id: 1 }), makeDriver({ id: 2 })], 0);
    startLayer({ cancelFrame });
    frameAt(0);

    layer.destroy();

    expect(cancelFrame).toHaveBeenCalledOnce();
    expect(markerElements()).toHaveLength(0);
  });

  it('stops following the tab once destroyed', () => {
    startLayer();
    const settle = vi.spyOn(motion, 'settle');

    layer.destroy();
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    document.dispatchEvent(new Event('visibilitychange'));

    expect(settle).not.toHaveBeenCalled();
  });
});
