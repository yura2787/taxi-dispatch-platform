// Dev token: which token the realtime sockets authenticate with until login
// exists, and that a production build has none.
import { afterEach, describe, it, expect, vi } from 'vitest';

import { getToken } from './devToken.js';

describe('getToken', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('gives the dev admin token in development', () => {
    // Vitest runs with DEV on, as the Vite dev server does.
    expect(import.meta.env.DEV).toBe(true);

    expect(getToken()).toBe('dev:admin:1');
  });

  it('gives no token outside development', () => {
    vi.stubEnv('DEV', false);

    // The stub took effect: this is the production branch, not the dev one.
    expect(import.meta.env.DEV).toBe(false);
    expect(getToken()).toBeNull();
  });
});
