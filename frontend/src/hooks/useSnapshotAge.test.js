// Snapshot age: how old the dispatcher's data is, ticking once a second.
// Time is Vitest's fake clock, so every age is exact.
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';

import { useDispatcherStore } from '../store/dispatcherStore.js';
import { STALE_AFTER_MS, useSnapshotAge } from './useSnapshotAge.js';

// A snapshot arrives now (the store notes Date.now()).
function receiveSnapshot() {
  act(() =>
    useDispatcherStore.getState().applySnapshot({
      serverMs: Date.now(),
      drivers: [],
      skipped: 0,
      stats: { online: 0, available: 0, searching: 0, inProgress: 0 },
    })
  );
}

function wait(ms) {
  act(() => vi.advanceTimersByTime(ms));
}

describe('useSnapshotAge', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    useDispatcherStore.getState().reset();
  });

  afterEach(() => {
    // No store reset here: the hook is still mounted until Testing Library
    // cleans up, and the reset would update it outside act().
    vi.useRealTimers();
  });

  it('has no age and is not stale before the first snapshot', () => {
    const { result } = renderHook(() => useSnapshotAge());

    wait(60000);

    expect(result.current).toEqual({ ageMs: null, stale: false });
  });

  it('grows by the second after a snapshot', () => {
    const { result } = renderHook(() => useSnapshotAge());
    receiveSnapshot();

    wait(3000);

    expect(result.current).toEqual({ ageMs: 3000, stale: false });
  });

  it('turns stale once the data is older than the limit', () => {
    const { result } = renderHook(() => useSnapshotAge());
    receiveSnapshot();

    wait(STALE_AFTER_MS);
    const atLimit = result.current.stale;
    wait(1000);

    expect(atLimit).toBe(false);
    expect(result.current.stale).toBe(true);
  });

  it('starts from zero again with a new snapshot', () => {
    const { result } = renderHook(() => useSnapshotAge());
    receiveSnapshot();
    wait(10000);

    // Between two ticks: the snapshot is newer than the hook's last "now".
    wait(400);
    receiveSnapshot();

    expect(result.current).toEqual({ ageMs: 0, stale: false });
  });

  it('runs no clock before the first snapshot', () => {
    renderHook(() => useSnapshotAge());

    // Nothing to grow old yet: no timer re-rendering the page every second.
    expect(vi.getTimerCount()).toBe(0);
  });

  it('starts counting from the first snapshot, however long the page waited', () => {
    const { result } = renderHook(() => useSnapshotAge());
    wait(60000);

    receiveSnapshot();
    wait(2000);

    expect(result.current).toEqual({ ageMs: 2000, stale: false });
  });

  it('stops its clock when unmounted', () => {
    const { unmount } = renderHook(() => useSnapshotAge());
    receiveSnapshot();
    expect(vi.getTimerCount()).toBe(1);

    unmount();

    expect(vi.getTimerCount()).toBe(0);
  });
});
