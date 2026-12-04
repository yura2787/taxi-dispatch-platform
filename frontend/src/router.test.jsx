// Routes: which page each URL shows. The tests mount the real route table
// from router.jsx in a memory router, so a page that is not wired into it
// (or wired to the wrong path) fails here.
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';

import { routes } from './router.jsx';
import { createMotion } from './utils/carMotion.js';

// The dispatcher page would open a real WebSocket; which page a URL shows is
// all this file is about. Its map still needs a motion engine to read.
vi.mock('./hooks/useDispatcherFeed.js', () => ({
  useDispatcherFeed: () => createMotion(),
}));

function renderAt(path) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  return render(<RouterProvider router={router} />);
}

describe('routes', () => {
  it('shows the home page at the root url', () => {
    renderAt('/');

    expect(
      screen.getByRole('heading', { level: 1, name: 'RideFlow' })
    ).toBeInTheDocument();
  });

  it('shows the dispatcher page at /dispatcher', () => {
    renderAt('/dispatcher');

    expect(
      screen.getByRole('heading', { level: 1, name: 'Диспетчерська' })
    ).toBeInTheDocument();
  });

  it('shows the not found page with a link home for an unknown url', () => {
    renderAt('/abc');

    expect(
      screen.getByRole('heading', { level: 1, name: 'Сторінку не знайдено' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'На головну' })).toHaveAttribute(
      'href',
      '/'
    );
  });
});
