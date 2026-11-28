/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import babel from '@rolldown/plugin-babel';

export default defineConfig({
  // React Compiler memoizes components and hooks at build time, so
  // hand-written useMemo / useCallback / React.memo are rarely needed.
  plugins: [react(), babel({ presets: [reactCompilerPreset()] })],
  server: {
    host: '0.0.0.0',
    port: 5173,
    strictPort: true,
  },
  test: {
    // Testing Library cleans up the DOM between tests through a global
    // afterEach, which it registers only when test globals are on.
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.js',
    coverage: {
      provider: 'v8',
      // lcov is what Codecov reads; text is for the terminal.
      reporter: ['text', 'lcov'],
      // Count everything shipped, not only the files a test happened to
      // import, so an untested module shows up as uncovered instead of
      // going unmentioned.
      include: ['src/**/*.{js,jsx}'],
      // Written out by hand: only files that never ship (tests and their
      // setup) or that only mount the app (main.jsx). Anything with logic
      // or routes stays in the count and gets a test instead.
      exclude: ['src/**/*.test.{js,jsx}', 'src/test/**', 'src/main.jsx'],
    },
  },
});
