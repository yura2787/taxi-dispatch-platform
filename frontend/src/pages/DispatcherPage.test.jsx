// DispatcherPage: what the dispatcher sees at /dispatcher. The snapshot feed
// is mocked (it is covered by useDispatcherFeed.test.js) and hands out a real
// motion engine; the map is the real Leaflet one, which jsdom can build even
// though it has no layout.
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';

import { useDispatcherStore } from '../store/dispatcherStore.js';
import { createMotion } from '../utils/carMotion.js';
import DispatcherPage from './DispatcherPage.jsx';

const feed = vi.hoisted(() => ({ useDispatcherFeed: vi.fn() }));

vi.mock('../hooks/useDispatcherFeed.js', () => feed);

let motion;

describe('DispatcherPage', () => {
  beforeEach(() => {
    useDispatcherStore.getState().reset();
    motion = createMotion();
    feed.useDispatcherFeed.mockReturnValue(motion);
  });

  afterEach(() => {
    // Here, not at the end of a test: a failed assertion must not leave the
    // fake clock running for the tests after it.
    vi.useRealTimers();
    feed.useDispatcherFeed.mockReset();
  });

  it('is titled as the dispatcher room', () => {
    render(<DispatcherPage />);

    expect(
      screen.getByRole('heading', { level: 1, name: 'Диспетчерська' })
    ).toBeInTheDocument();
  });

  it('shows the city map', () => {
    render(<DispatcherPage />);

    expect(
      screen.getByRole('region', { name: 'Карта міста з машинами' })
    ).toBeInTheDocument();
  });

  it('credits OpenStreetMap for the map', () => {
    render(<DispatcherPage />);

    expect(screen.getByRole('link', { name: 'OpenStreetMap' })).toHaveAttribute(
      'href',
      'https://www.openstreetmap.org/copyright'
    );
  });

  it('shows the counters and the legend in its panel', () => {
    render(<DispatcherPage />);

    expect(screen.getByText('Онлайн')).toBeInTheDocument();
    expect(screen.getByText('У дорозі')).toBeInTheDocument();
    expect(
      screen.getByRole('group', { name: 'Позначення' })
    ).toBeInTheDocument();
  });

  it('draws the cars of the feed on the map', async () => {
    const { container } = render(<DispatcherPage />);

    motion.applySnapshot(
      [
        {
          id: 1,
          lat: 48.29,
          lon: 25.94,
          heading: 0,
          status: 'available',
          connected: true,
        },
      ],
      performance.now()
    );

    // The marker is the cars layer's own DOM: there is no role to find it by.
    // Looked for in Leaflet's marker pane only: the legend draws the same
    // shapes with the same classes.
    await waitFor(() =>
      expect(
        container.querySelector('.leaflet-marker-pane .car--available')
      ).not.toBeNull()
    );
  });

  it('keeps the snapshot feed open while it is shown', () => {
    render(<DispatcherPage />);

    expect(feed.useDispatcherFeed).toHaveBeenCalled();
  });

  it('explains that login comes in stage 2 when there is no token', () => {
    render(<DispatcherPage />);

    act(() => useDispatcherStore.getState().setStatus('no_token'));

    expect(screen.getByText(/етапі 2/)).toBeInTheDocument();
  });

  it('explains it from the start when the feed already found no token', () => {
    useDispatcherStore.getState().setStatus('no_token');

    render(<DispatcherPage />);

    expect(screen.getByText(/етапі 2/)).toBeInTheDocument();
  });

  it('says nothing about login while the feed is connecting', () => {
    render(<DispatcherPage />);

    expect(screen.queryByText(/етапі 2/)).not.toBeInTheDocument();
  });

  it('shows the state of the connection in its panel', () => {
    render(<DispatcherPage />);

    act(() => useDispatcherStore.getState().setStatus('live'));

    expect(screen.getByRole('status')).toHaveTextContent("На зв'язку");
  });

  it('dims the cars and says how old the data is once it went stale', () => {
    vi.useFakeTimers();
    const { container } = render(<DispatcherPage />);
    act(() =>
      useDispatcherStore.getState().applySnapshot({
        serverMs: 1,
        drivers: [],
        skipped: 0,
        stats: { online: 0, available: 0, searching: 0, inProgress: 0 },
      })
    );

    act(() => vi.advanceTimersByTime(8000));

    expect(screen.getByText(/Дані 8 с тому/)).toBeInTheDocument();
    // The dimming is a class on the map's own wrapper: no role to find it by.
    expect(container.querySelector('.dmap--stale')).not.toBeNull();
  });
});
