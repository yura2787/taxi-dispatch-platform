import { useEffect } from 'react';
import { useMap } from 'react-leaflet';

import { useReducedMotion } from '../../hooks/useReducedMotion.js';
import { createCarLayer } from './carLayer.js';

/**
 * CarsLayer — puts the imperative cars layer (carLayer.js) on the map it is
 * rendered in, and takes it off again on unmount. It renders nothing itself:
 * the cars move every frame, and that never goes through React.
 *
 * `motion` is the motion engine from useDispatcherFeed(). A change of the
 * reduced-motion setting rebuilds the layer, which then starts with every car
 * on its target.
 */
export default function CarsLayer({ motion }) {
  const map = useMap();
  const reducedMotion = useReducedMotion();

  useEffect(() => {
    const layer = createCarLayer(map, motion, { reducedMotion });
    return () => layer.destroy();
  }, [map, motion, reducedMotion]);

  return null;
}
