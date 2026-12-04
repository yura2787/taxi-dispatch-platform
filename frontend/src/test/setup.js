// Adds the DOM matchers (toBeInTheDocument, toHaveAttribute, ...) to Vitest's
// expect; the /vitest entry point registers them on Vitest, not on Jest.
import '@testing-library/jest-dom/vitest';

// jsdom has no matchMedia. A page that asks it (useReducedMotion, through the
// dispatcher map) gets "no match" and a list that never changes; tests about
// media queries stub their own with vi.stubGlobal.
if (typeof window.matchMedia !== 'function') {
  window.matchMedia = (query) => ({
    matches: false,
    media: query,
    addEventListener() {},
    removeEventListener() {},
  });
}
