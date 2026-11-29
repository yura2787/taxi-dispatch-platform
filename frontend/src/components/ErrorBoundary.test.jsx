// ErrorBoundary: what a user sees when a page crashes. The crashing page is
// mounted under the errorElement taken from the real route table, so the
// first test also fails if the error screen is unplugged from router.jsx
// (the router's own fallback has no reload button or home link).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';

import { routes } from '../router.jsx';

function Boom() {
  throw new Error('kaboom');
}

// The same root as in router.jsx (its errorElement), with a test page below.
function renderUnderRoot(child) {
  const router = createMemoryRouter(
    [
      {
        errorElement: routes.find((route) => route.errorElement).errorElement,
        children: [child],
      },
    ],
    { initialEntries: ['/'] }
  );
  return render(<RouterProvider router={router} />);
}

// A page whose loader throws `value`: the way to throw what a render cannot
// (React Router treats a thrown undefined during render as "no error").
function renderLoaderThrowing(value) {
  return renderUnderRoot({
    path: '/',
    loader: () => {
      throw value;
    },
    element: <p>never shown</p>,
  });
}

describe('ErrorBoundary', () => {
  beforeEach(() => {
    // React and the router both log the caught error; the crash is the point.
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.spyOn(console, 'warn').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('catches a page that crashes while rendering instead of a blank screen', () => {
    renderUnderRoot({ path: '/', element: <Boom /> });

    expect(
      screen.getByRole('heading', { level: 1, name: 'Щось пішло не так' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Перезавантажити' })
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'На головну' })).toHaveAttribute(
      'href',
      '/'
    );
  });

  it('shows the error message in development', () => {
    renderUnderRoot({ path: '/', element: <Boom /> });

    // Vitest runs with DEV on, so the detail block is there; the production
    // bundle drops it and users never see internals.
    expect(import.meta.env.DEV).toBe(true);
    expect(screen.getByText('kaboom')).toBeInTheDocument();
  });

  it('hides the error message outside development', () => {
    vi.stubEnv('DEV', false);

    renderUnderRoot({ path: '/', element: <Boom /> });

    // The stub took effect: this is the production branch, not the dev one.
    expect(import.meta.env.DEV).toBe(false);
    expect(
      screen.getByRole('heading', { level: 1, name: 'Щось пішло не так' })
    ).toBeInTheDocument();
    expect(screen.queryByText('kaboom')).not.toBeInTheDocument();
  });

  it('reloads the page from the reload button', () => {
    // jsdom does not let location.reload be spied on, so the whole location
    // is swapped for the test; afterEach puts the real one back.
    const reload = vi.fn();
    vi.stubGlobal('location', { ...window.location, reload });
    renderUnderRoot({ path: '/', element: <Boom /> });

    fireEvent.click(screen.getByRole('button', { name: 'Перезавантажити' }));

    expect(reload).toHaveBeenCalledOnce();
  });

  it('shows the status of an error response thrown by a loader', async () => {
    renderLoaderThrowing(
      new Response('', { status: 503, statusText: 'Service Unavailable' })
    );

    expect(
      await screen.findByText('503 Service Unavailable')
    ).toBeInTheDocument();
  });

  it('shows a thrown value that is not an error as text', async () => {
    renderLoaderThrowing('tariffs are not loaded');

    expect(
      await screen.findByText('tariffs are not loaded')
    ).toBeInTheDocument();
  });

  it('names an error that has no message', async () => {
    renderLoaderThrowing(new TypeError(''));

    expect(await screen.findByText('TypeError')).toBeInTheDocument();
  });

  it('shows no detail when a loader throws null', async () => {
    renderLoaderThrowing(null);

    expect(
      await screen.findByRole('heading', {
        level: 1,
        name: 'Щось пішло не так',
      })
    ).toBeInTheDocument();
    expect(screen.queryByText('null')).not.toBeInTheDocument();
  });
});
