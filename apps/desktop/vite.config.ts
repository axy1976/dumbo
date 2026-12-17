import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { tauriPlugin } from '@tauri-apps/cli/vite';
import { resolve } from 'path';

export default defineConfig({
  plugins: [react(), tauriPlugin()],
  resolve: {
    alias: {
      '@': resolve(__dirname, './src'),
    },
  },
  build: {
    outDir: '../src-tauri/gen/dist',
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    strictPort: true,
  },
});
