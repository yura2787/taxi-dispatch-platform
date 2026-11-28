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
});
