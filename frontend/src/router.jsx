import { createBrowserRouter } from 'react-router-dom';

import ErrorBoundary from './components/ErrorBoundary.jsx';
import DispatcherPage from './pages/DispatcherPage.jsx';
import HomePage from './pages/HomePage.jsx';
import NotFoundPage from './pages/NotFoundPage.jsx';

// Client routes must never start with /api/, /admin, /static/, /internal/ or
// /rt/: nginx sends those prefixes to the backend, so such a page would never
// reach the app.
//
// The route table is exported on its own so tests can mount the very same
// routes in a memory router instead of a hand-written copy.
export const routes = [
  {
    // Pathless root: it adds no URL segment and no UI of its own (only an
    // implicit <Outlet />), just one shared parent for every page. Its
    // errorElement is what any page below falls back to when it crashes,
    // instead of leaving a blank screen.
    errorElement: <ErrorBoundary />,
    children: [
      { path: '/', element: <HomePage /> },
      { path: '/dispatcher', element: <DispatcherPage /> },
      // Catch-all: any URL no route above matches.
      { path: '*', element: <NotFoundPage /> },
    ],
  },
];

export const router = createBrowserRouter(routes);
