import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  // Relative asset paths: the installed app loads dist/index.html from a file,
  // where "/assets/..." would point at the root of the disk (blank window).
  base: './',
  server: {
    port: 5173,
  },
  build: {
    outDir: 'dist',
  },
});
