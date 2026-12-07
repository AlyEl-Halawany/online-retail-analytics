import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { fileURLToPath, URL } from 'node:url';

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    // Screen tests mount the real app against the real mock; 5s is a jsdom budget, not
    // a product budget, and these are the only tests that render a whole route.
    testTimeout: 20000,
    css: { modules: { classNameStrategy: 'non-scoped' } },
  },
});
