import { useEffect, useState } from 'react';

import { useDispatcherStore } from '../store/dispatcherStore.js';

// Data this old is stale: three snapshot intervals
// (DISPATCHER_SNAPSHOT_INTERVAL_S = 2 in realtime/app/config.py) went by
// without one. One late snapshot is normal; three missing ones mean the
// connection or the server is in trouble, and the page should say so.
export const STALE_AFTER_MS = 6000;

// The clock behind the age; a second is as fine as "N s ago" ever reads.
const TICK_MS = 1000;

/**
 * How old the dispatcher's data is: the time since this page got the last
 * snapshot (receivedAt in the dispatcher store), updated once a second while
 * the page is mounted.
 *
 * Returns { ageMs, stale }: ageMs is null before the first snapshot (nothing
 * is old yet, the page is still connecting), and stale is true once the data
 * is older than STALE_AFTER_MS.
 */
export function useSnapshotAge() {
  const receivedAt = useDispatcherStore((state) => state.receivedAt);
  // The current time lives in state and moves with the timer, so rendering
  // stays pure (no Date.now() during render).
  const [now, setNow] = useState(() => Date.now());
  const hasData = receivedAt !== null;

  // Ticks only once there is data to grow old: before the first snapshot
  // (connecting, no token, refused) there is no age, and a tick would only
  // re-render the page every second for nothing.
  useEffect(() => {
    if (!hasData) return undefined;
    const id = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(id);
  }, [hasData]);

  if (!hasData) return { ageMs: null, stale: false };
  // A snapshot that came after the last tick (or before the first one) is
  // younger than `now` says: it counts as brand new.
  const ageMs = Math.max(0, now - receivedAt);
  return { ageMs, stale: ageMs > STALE_AFTER_MS };
}
