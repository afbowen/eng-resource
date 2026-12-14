import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  build: {
    outDir: '../src/eng_resource/web/static',
    emptyOutDir: true,
    rolldownOptions: { output: {
      entryFileNames: 'assets/[name].js',
      assetFileNames: 'assets/[name][extname]',
    } },
  },
});
