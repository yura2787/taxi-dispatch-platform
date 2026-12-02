// Car icon: how a car's status, connection and heading show on its marker.
// The marker element is what the map draws, so these tests look at its DOM
// (classes, the arrow's transform) directly: there is no text to query by.
import { describe, it, expect } from 'vitest';

import { carArrow, createCarIcon, paintCarStatus, turnCar } from './carIcon.js';

// A marker element as Leaflet builds it from the icon, with one more class
// of Leaflet's own (added when the map animates zoom), which painting must
// leave alone.
function makeMarkerElement() {
  const element = createCarIcon().createIcon();
  element.classList.add('leaflet-zoom-animated');
  return element;
}

describe('createCarIcon', () => {
  it('is a 28 px marker anchored at its centre, without the default white box', () => {
    const { options } = createCarIcon();

    expect(options.iconSize).toEqual([28, 28]);
    expect(options.iconAnchor).toEqual([14, 14]);
    expect(options.className).not.toContain('leaflet-div-icon');
  });

  it('builds a marker with a shape for every status and an arrow', () => {
    const element = makeMarkerElement();

    for (const shape of ['available', 'offered', 'on-trip']) {
      expect(element.querySelector(`.car__shape--${shape}`)).not.toBeNull();
    }
    expect(carArrow(element)).not.toBeNull();
  });

  it('builds a marker hidden from screen readers: the panel says it in words', () => {
    const element = makeMarkerElement();

    expect(element).toHaveAttribute('aria-hidden', 'true');
  });

  it('builds a marker with no arrow until the heading is known', () => {
    const element = makeMarkerElement();

    expect(element).toHaveClass('car', 'car--no-heading');
  });
});

describe('paintCarStatus', () => {
  it.each([
    ['available', 'car--available'],
    ['offered', 'car--offered'],
    ['on_trip', 'car--on-trip'],
  ])('marks a %s car with %s', (status, statusClass) => {
    const element = makeMarkerElement();

    paintCarStatus(element, { status, connected: true });

    expect(element).toHaveClass('car', statusClass);
    expect(element).not.toHaveClass('car--offline');
  });

  it('keeps exactly one status class however often the status changes', () => {
    const element = makeMarkerElement();

    for (const status of ['available', 'offered', 'on_trip', 'available']) {
      paintCarStatus(element, { status, connected: true });
    }

    const statusClasses = [...element.classList].filter((name) =>
      ['car--available', 'car--offered', 'car--on-trip'].includes(name)
    );
    expect(statusClasses).toEqual(['car--available']);
  });

  it('greys out a car whose connection dropped and keeps its status shape', () => {
    const element = makeMarkerElement();

    paintCarStatus(element, { status: 'offered', connected: false });

    expect(element).toHaveClass('car--offered', 'car--offline');
  });

  it('brings a car back to life when it is connected again', () => {
    const element = makeMarkerElement();
    paintCarStatus(element, { status: 'available', connected: false });

    paintCarStatus(element, { status: 'available', connected: true });

    expect(element).not.toHaveClass('car--offline');
  });

  it("leaves Leaflet's own classes on the element", () => {
    const element = makeMarkerElement();

    paintCarStatus(element, { status: 'available', connected: true });

    expect(element).toHaveClass('leaflet-marker-icon', 'leaflet-zoom-animated');
  });
});

describe('turnCar', () => {
  it('turns the arrow, not the whole marker, to the heading', () => {
    const element = makeMarkerElement();
    const arrow = carArrow(element);

    turnCar(element, arrow, 135);

    expect(arrow.style.transform).toBe('rotate(135deg)');
    expect(element.style.transform).toBe('');
    expect(element).not.toHaveClass('car--no-heading');
  });

  it.each([null, undefined])(
    'hides the arrow while the heading is %s',
    (heading) => {
      const element = makeMarkerElement();
      const arrow = carArrow(element);
      turnCar(element, arrow, 90);

      turnCar(element, arrow, heading);

      expect(element).toHaveClass('car--no-heading');
    }
  );

  it('shows the arrow for a heading of 0, due north', () => {
    const element = makeMarkerElement();
    const arrow = carArrow(element);

    turnCar(element, arrow, 0);

    expect(element).not.toHaveClass('car--no-heading');
    expect(arrow.style.transform).toBe('rotate(0deg)');
  });
});
