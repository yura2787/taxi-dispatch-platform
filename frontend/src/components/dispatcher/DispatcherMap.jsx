import { latLngBounds } from 'leaflet';
import { MapContainer, TileLayer, ZoomControl } from 'react-leaflet';
import 'leaflet/dist/leaflet.css';

import {
  MAX_BOUNDS_PAD,
  MIN_ZOOM,
  SERVICE_AREA,
  TILE_ATTRIBUTION,
  TILE_MAX_ZOOM,
  TILE_URL,
} from '../../config/map.js';
import './DispatcherMap.css';

// The map may be dragged this far and no further (see MAX_BOUNDS_PAD).
const MAX_BOUNDS = latLngBounds(SERVICE_AREA).pad(MAX_BOUNDS_PAD);

/**
 * DispatcherMap — the base map of the dispatcher page: OpenStreetMap tiles
 * over Chernivtsi, opened on the whole service area.
 *
 * react-leaflet only builds the map once: these props are its initial
 * options, not live ones. Layers that change rarely go in as JSX children;
 * the cars, which move every frame, are drawn by an imperative layer inside.
 *
 * Zoom buttons sit top right: the dispatcher's panel takes the top left
 * corner on a wide screen.
 *
 * `stale`: the data is old (see useSnapshotAge), so the cars are dimmed. They
 * stay on the map where they were last seen; the panel says how old that is.
 */
export default function DispatcherMap({ stale = false, children }) {
  return (
    <div
      className={stale ? 'dmap dmap--stale' : 'dmap'}
      role="region"
      aria-label="Карта міста з машинами"
    >
      <MapContainer
        bounds={SERVICE_AREA}
        maxBounds={MAX_BOUNDS}
        minZoom={MIN_ZOOM}
        maxZoom={TILE_MAX_ZOOM}
        zoomControl={false}
      >
        <TileLayer
          url={TILE_URL}
          attribution={TILE_ATTRIBUTION}
          maxZoom={TILE_MAX_ZOOM}
        />
        <ZoomControl position="topright" />
        {children}
      </MapContainer>
    </div>
  );
}
