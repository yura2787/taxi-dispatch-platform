// NotFoundPage: what a user sees on a URL that does not exist. The page is
// mounted in a memory router because its link needs one; which URLs reach it
// is covered by router.test.jsx.
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';

import NotFoundPage from './NotFoundPage.jsx';

function renderPage() {
  const router = createMemoryRouter(
    [{ path: '*', element: <NotFoundPage /> }],
    { initialEntries: ['/nope'] }
  );
  return render(<RouterProvider router={router} />);
}

describe('NotFoundPage', () => {
  it('says the page was not found and why', () => {
    renderPage();

    expect(
      screen.getByRole('heading', { level: 1, name: 'Сторінку не знайдено' })
    ).toBeInTheDocument();
    expect(screen.getByText(/посилання застаріло/)).toBeInTheDocument();
  });

  it('offers a way back to the home page', () => {
    renderPage();

    expect(screen.getByRole('link', { name: 'На головну' })).toHaveAttribute(
      'href',
      '/'
    );
  });
});
