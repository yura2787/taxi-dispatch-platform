// Reduced motion: whether the page should animate, following the user's
// system setting live. jsdom has no matchMedia, so a fake media query list
// stands in for the browser's.
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { createElement, StrictMode } from 'react';
import { act, renderHook } from '@testing-library/react';
import { renderToString } from 'react-dom/server';

import { useReducedMotion } from './useReducedMotion.js';

// A media query list the test can flip, like the system setting.
function makeMediaQuery(matches) {
  const listeners = new Set();
  return {
    matches,
    addEventListener: vi.fn((type, listener) => listeners.add(listener)),
    removeEventListener: vi.fn((type, listener) => listeners.delete(listener)),
    listenerCount: () => listeners.size,
    flip(next) {
      this.matches = next;
      for (const listener of listeners) listener({ matches: next });
    },
  };
}

let query;

describe('useReducedMotion', () => {
  beforeEach(() => {
    query = makeMediaQuery(false);
    vi.stubGlobal(
      'matchMedia',
      vi.fn(() => query)
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('asks the browser about prefers-reduced-motion', () => {
    renderHook(() => useReducedMotion());

    expect(window.matchMedia).toHaveBeenCalledWith(
      '(prefers-reduced-motion: reduce)'
    );
  });

  it('is off when the user did not ask for less motion', () => {
    const { result } = renderHook(() => useReducedMotion());

    expect(result.current).toBe(false);
  });

  it('is on when the user asked for less motion', () => {
    query = makeMediaQuery(true);

    const { result } = renderHook(() => useReducedMotion());

    expect(result.current).toBe(true);
  });

  it('follows the setting when it changes while the page is open', () => {
    const { result } = renderHook(() => useReducedMotion());

    act(() => query.flip(true));
    expect(result.current).toBe(true);

    act(() => query.flip(false));
    expect(result.current).toBe(false);
  });

  it('keeps motion on when rendered without a browser', () => {
    function Probe() {
      return String(useReducedMotion());
    }

    // A server render never asks matchMedia, even when it would say "reduce".
    query = makeMediaQuery(true);

    expect(renderToString(createElement(Probe))).toBe('false');
  });

  it('stops listening once unmounted', () => {
    const { unmount } = renderHook(() => useReducedMotion());
    expect(query.listenerCount()).toBe(1);

    unmount();

    expect(query.listenerCount()).toBe(0);
  });

  it('leaves exactly one listener under StrictMode and none after it', () => {
    // StrictMode subscribes, unsubscribes and subscribes again on mount.
    const { unmount } = renderHook(() => useReducedMotion(), {
      wrapper: StrictMode,
    });
    expect(query.listenerCount()).toBe(1);

    unmount();

    expect(query.listenerCount()).toBe(0);
  });
});
