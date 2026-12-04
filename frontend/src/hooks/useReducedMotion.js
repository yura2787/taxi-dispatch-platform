import { useSyncExternalStore } from 'react';

const QUERY = '(prefers-reduced-motion: reduce)';

/**
 * Whether the user asked their system for less motion
 * (prefers-reduced-motion: reduce). Followed live: turning the setting on or
 * off in the system, or in DevTools, changes the value without a reload.
 *
 * CSS animations already honour it (global.css); this is for motion made in
 * JavaScript, such as the cars gliding across the dispatcher map.
 */
export function useReducedMotion() {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

function subscribe(onChange) {
  const query = window.matchMedia(QUERY);
  query.addEventListener('change', onChange);
  return () => query.removeEventListener('change', onChange);
}

function getSnapshot() {
  return window.matchMedia(QUERY).matches;
}

// The server has no screen and no preference: motion stays on there.
function getServerSnapshot() {
  return false;
}
