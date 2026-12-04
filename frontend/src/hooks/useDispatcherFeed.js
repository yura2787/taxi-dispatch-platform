import { useEffect, useState } from 'react';

import { useDispatcherStore } from '../store/dispatcherStore.js';
import { createMotion } from '../utils/carMotion.js';
import { parseDispatcherSnapshot } from '../utils/dispatcherSnapshot.js';
import { getToken } from '../ws/devToken.js';
import { openRealtimeSocket } from '../ws/realtimeSocket.js';

const DISPATCHER_PATH = '/rt/ws/dispatcher';

/**
 * Keeps the dispatcher page fed with snapshots for as long as it is mounted.
 *
 * The slow data (connection status, counters, data time) goes into the
 * dispatcher store; car positions go into a motion engine, which is returned.
 * The map layer reads the engine in its own frame loop: nothing reads it while
 * rendering, so the engine is created once and kept for the page's life,
 * without ever going through React state updates.
 *
 * Snapshots are taken in order of server_ms within one connection: a
 * duplicate or an older one is dropped. The first snapshot of every new
 * connection puts all cars on their places at once, without animating the
 * time the connection was down (spec M15).
 */
export function useDispatcherFeed() {
  const [motion] = useState(createMotion);

  useEffect(() => {
    const { setStatus, applySnapshot, reset } = useDispatcherStore.getState();
    // Per connection: a reconnect may reach a server whose clock is behind
    // the last one's, and its snapshots must not be dropped as old.
    let lastServerMs = -Infinity;
    let firstOfConnection = true;
    let reportedSkipped = false;

    const onStatus = (status) => {
      if (status === 'connecting') {
        lastServerMs = -Infinity;
        firstOfConnection = true;
      }
      setStatus(status);
    };

    const onMessage = (msg) => {
      if (msg.type === 'error') {
        // The page only ever sends auth and ping, so an error answer is a bug
        // in this client; the connection itself stays up.
        console.warn(
          'Dispatcher feed: the server answered with an error',
          msg.data
        );
        return;
      }
      const snapshot = parseDispatcherSnapshot(msg);
      if (snapshot === null || snapshot.serverMs <= lastServerMs) return;
      lastServerMs = snapshot.serverMs;

      // Once per streak, not every 2 s: drivers the parser had to leave out
      // mean the server sends something it should not.
      if (snapshot.skipped > 0 && !reportedSkipped) {
        console.warn(
          'Dispatcher feed: %d driver(s) in the snapshot were malformed and are not shown',
          snapshot.skipped
        );
      }
      reportedSkipped = snapshot.skipped > 0;

      motion.applySnapshot(snapshot.drivers, performance.now(), {
        snap: firstOfConnection,
      });
      firstOfConnection = false;
      applySnapshot(snapshot);
    };

    const stop = openRealtimeSocket(DISPATCHER_PATH, {
      getToken,
      onMessage,
      onStatus,
      readyTypes: ['dispatcher_snapshot'],
    });

    return () => {
      // The socket first, so no late message lands in the store after reset.
      stop();
      reset();
    };
  }, [motion]);

  return motion;
}
