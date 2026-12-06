// Everything about the base map in one place: the area it opens on and how
// far it goes, and where its tiles come from. Changing the tile provider
// (MapTiler, Stadia, a self-hosted server) is an edit here and nowhere else.

// Chernivtsi with its outskirts, [[south, west], [north, east]]. A copy of
// SERVICE_AREA in realtime/app/config.py: keep the two in sync.
export const SERVICE_AREA = Object.freeze([
  Object.freeze([48.22, 25.8]),
  Object.freeze([48.36, 26.08]),
]);

// How far beyond SERVICE_AREA the map may be dragged, as a share of its size
// on each side (Leaflet's LatLngBounds.pad): cars just outside the zone stay
// reachable, but nobody gets lost over another country.
export const MAX_BOUNDS_PAD = 0.5;

// Zoom 11 still shows the whole city on a phone; further out there is
// nothing of ours to see.
export const MIN_ZOOM = 11;

// OpenStreetMap's standard tiles. Free for light use under the OSM tile usage
// policy (a real User-Agent and Referer, which the browser sends; no heavy or
// bulk use), with no API key. Beyond a demo's traffic, move to a provider
// with an SLA: only the three values below change.
export const TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
export const TILE_MAX_ZOOM = 19;
// Required by the OSM licence and always visible on the map.
export const TILE_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';
