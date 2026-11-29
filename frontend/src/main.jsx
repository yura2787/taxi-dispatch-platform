import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { RouterProvider } from 'react-router-dom';

// Tokens first, then the styles that use them (by convention: custom
// properties resolve at runtime, so the order is not load-bearing).
import './styles/variables.css';
import './styles/global.css';
import { router } from './router.jsx';

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>
);
