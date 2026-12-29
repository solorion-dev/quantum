import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// base: './' is required so Electron (file://) and Capacitor Android resolve assets cleanly.
export default defineConfig({
  base: './',
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5178,
  },
  preview: {
    host: '127.0.0.1',
    port: 4173,
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
});
