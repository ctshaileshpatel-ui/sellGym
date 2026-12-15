import { resolve } from 'path';
import { defineConfig } from 'vite';

export default defineConfig({
  build: {
    rollupOptions: {
      input: {
        main: resolve(__dirname, 'index.html'),
        guide: resolve(__dirname, 'guide/index.html'),
        privacy: resolve(__dirname, 'privacy/index.html'),
        terms: resolve(__dirname, 'terms/index.html'),
        acceptableUse: resolve(__dirname, 'acceptable-use/index.html'),
        dataDeletion: resolve(__dirname, 'data-deletion/index.html'),
        security: resolve(__dirname, 'security/index.html'),
        contact: resolve(__dirname, 'contact/index.html'),
      },
    },
  },
});
