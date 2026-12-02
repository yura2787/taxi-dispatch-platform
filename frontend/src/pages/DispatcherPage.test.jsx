// DispatcherPage: what the dispatcher sees at /dispatcher. The snapshot feed
// is mocked (it is covered by useDispatcherFeed.test.js); the map is the real
// Leaflet one, which jsdom can build even though it has no layout.
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { act, render, screen } from '@testing-library/react';

import { useDispatcherStore } from '../store/dispatcherStore.js';
import DispatcherPage from './DispatcherPage.jsx';

const feed = vi.hoisted(() => ({ useDispatcherFeed: vi.fn() }));

vi.mock('../hooks/useDispatcherFeed.js', () => feed);

describe('DispatcherPage', () => {
  beforeEach(() => {
    useDispatcherStore.getState().reset();
  });

  afterEach(() => {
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
});
