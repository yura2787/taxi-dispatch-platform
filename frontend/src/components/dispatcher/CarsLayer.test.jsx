// CarsLayer: the React side of the cars layer. It puts the layer on the map
// it is rendered in, rebuilds it when reduced motion is switched, and takes
// it off on unmount. The layer itself is mocked here: what it draws is
// covered by carLayer.test.js.
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { act, render } from '@testing-library/react';
import { Map as LeafletMap } from 'leaflet';
import { MapContainer } from 'react-leaflet';

import { createMotion } from '../../utils/carMotion.js';
import CarsLayer from './CarsLayer.jsx';

const layers = vi.hoisted(() => ({ create: vi.fn(), destroy: vi.fn() }));

vi.mock('./carLayer.js', () => ({
  createCarLayer: (...args) => {
    layers.create(...args);
    return { destroy: layers.destroy };
  },
}));

let motion;

function renderOnMap() {
  return render(
    <MapContainer center={[48.29, 25.94]} zoom={14}>
      <CarsLayer motion={motion} />
    </MapContainer>
  );
}

// A media query list that says "reduce motion" or not, and lets the test
// flip it like the system setting.
function stubReducedMotion(initial) {
  const listeners = new Set();
  const query = {
    matches: initial,
    addEventListener: (type, listener) => listeners.add(listener),
    removeEventListener: (type, listener) => listeners.delete(listener),
  };
  vi.stubGlobal('matchMedia', () => query);
  return (next) => {
    query.matches = next;
    for (const listener of listeners) listener();
  };
}

describe('CarsLayer', () => {
  beforeEach(() => {
    motion = createMotion();
  });

  afterEach(() => {
    layers.create.mockReset();
    layers.destroy.mockReset();
    vi.unstubAllGlobals();
  });

  it('puts the cars layer on the map it is rendered in', () => {
    renderOnMap();

    expect(layers.create).toHaveBeenCalledOnce();
    const [map, givenMotion, options] = layers.create.mock.calls[0];
    expect(map).toBeInstanceOf(LeafletMap);
    expect(givenMotion).toBe(motion);
    expect(options).toEqual({ reducedMotion: false });
  });

  it('takes the layer off the map when unmounted', () => {
    const { unmount } = renderOnMap();

    unmount();

    expect(layers.destroy).toHaveBeenCalledOnce();
  });

  it('builds the layer without motion when the user asked for less', () => {
    stubReducedMotion(true);

    renderOnMap();

    expect(layers.create.mock.calls[0][2]).toEqual({ reducedMotion: true });
  });

  it('rebuilds the layer when reduced motion is switched on', () => {
    const flip = stubReducedMotion(false);
    renderOnMap();

    act(() => flip(true));

    expect(layers.destroy).toHaveBeenCalledOnce();
    expect(layers.create).toHaveBeenCalledTimes(2);
    expect(layers.create.mock.calls[1][2]).toEqual({ reducedMotion: true });
  });
});
