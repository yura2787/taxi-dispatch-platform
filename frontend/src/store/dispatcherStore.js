import { create } from 'zustand';

// The slow-changing state of the dispatcher page: the connection status, the
// counters and when the data is from. Components subscribe to it as usual.
//
// Car positions are deliberately not here: they change on every animation
// frame for up to a thousand cars, and a store update re-renders every
// subscriber. They live in the motion engine (utils/carMotion.js), which the
// map layer reads directly in its frame loop, outside React.
//
// Subscribe with a selector (useDispatcherStore((s) => s.status)), never to
// the whole store, and pick actions one by one: they never change.

const NO_STATS = Object.freeze({
  online: 0,
  available: 0,
  searching: 0,
  inProgress: 0,
});

const INITIAL = Object.freeze({
  // A status of ws/realtimeSocket.js; 'connecting' until the socket says more.
  status: 'connecting',
  stats: NO_STATS,
  // When the server built the last snapshot, unix ms; null before the first.
  serverMs: null,
  // When this page got the last snapshot (Date.now()), for "data N s old";
  // null before the first.
  receivedAt: null,
});

export const useDispatcherStore = create((set) => ({
  ...INITIAL,

  setStatus: (status) => set({ status }),

  // A parsed snapshot (utils/dispatcherSnapshot.js) has arrived. The counters
  // keep their old object while they stay the same, so the panel that shows
  // them does not re-render every 2 s for nothing.
  applySnapshot: ({ serverMs, stats }) =>
    set((state) => ({
      serverMs,
      stats: sameStats(state.stats, stats) ? state.stats : stats,
      receivedAt: Date.now(),
    })),

  // Back to the start, e.g. when the page is left: a later visit must not
  // show the counters and age of an old connection.
  reset: () => set(INITIAL),
}));

function sameStats(a, b) {
  return (
    a.online === b.online &&
    a.available === b.available &&
    a.searching === b.searching &&
    a.inProgress === b.inProgress
  );
}
