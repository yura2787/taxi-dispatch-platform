// StatsPanel: the four counters of the dispatcher panel, read from the
// dispatcher store, each with its name.
import { beforeEach, describe, it, expect } from 'vitest';
import { act, render, screen, within } from '@testing-library/react';

import { useDispatcherStore } from '../../store/dispatcherStore.js';
import StatsPanel from './StatsPanel.jsx';

// The counters as a screen reader meets them: each name with the number in
// the same pair.
function counters() {
  return Object.fromEntries(
    screen
      .getAllByRole('term')
      .map((term) => [
        term.textContent,
        within(term.parentElement).getByRole('definition').textContent,
      ])
  );
}

function showSnapshot(stats) {
  act(() =>
    useDispatcherStore.getState().applySnapshot({
      serverMs: 1,
      drivers: [],
      skipped: 0,
      stats,
    })
  );
}

describe('StatsPanel', () => {
  beforeEach(() => {
    useDispatcherStore.getState().reset();
  });

  it('shows four named counters, all zero before the first snapshot', () => {
    render(<StatsPanel />);

    expect(counters()).toEqual({
      Онлайн: '0',
      Вільні: '0',
      Пошук: '0',
      'У дорозі': '0',
    });
  });

  it('shows the counters of the latest snapshot', () => {
    render(<StatsPanel />);

    showSnapshot({ online: 97, available: 81, searching: 2, inProgress: 14 });

    expect(counters()).toEqual({
      Онлайн: '97',
      Вільні: '81',
      Пошук: '2',
      'У дорозі': '14',
    });
  });

  it('does not announce the counters: they change every 2 s', () => {
    const { container } = render(<StatsPanel />);

    // No live region, explicit or by role (status, log...), anywhere in it.
    expect(container.querySelector('[aria-live]')).toBeNull();
    expect(screen.queryByRole('status')).toBeNull();
  });
});
