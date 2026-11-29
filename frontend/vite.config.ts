import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';
import monacoEditorPlugin from 'vite-plugin-monaco-editor';
import { resolve } from 'path';

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [
    vue(),
    (monacoEditorPlugin as any).default({})
  ],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src')
    }
  },
  optimizeDeps: {
    exclude: ['lucide-vue-next'],
  },
  server: {
    host: true,
    port: 3000,
    strictPort: true,
    allowedHosts: true,
    watch: {
      // Ignore build output so `vite build` runs don't trigger dev-server
      // reload storms (breaks ES module fetches behind the preview proxy).
      ignored: ['**/dist/**', '**/node_modules/**'],
    },
    ...(process.env.BACKEND_URL && {
      proxy: {
        '/api': {
          target: process.env.BACKEND_URL,
          changeOrigin: true,
          ws: true,
        },
      },
    }),
  },
  // Production preview (`vite preview`): serve the built SPA on the same port
  // with the same proxy rules. The z.ai preview domain sits behind a WAF that
  // 403s the burst of unbundled module requests dev mode produces (blank page),
  // so the public URL must be served from the prebuilt dist.
  preview: {
    host: true,
    port: 3000,
    strictPort: true,
    allowedHosts: true,
    ...(process.env.BACKEND_URL && {
      proxy: {
        '/api': {
          target: process.env.BACKEND_URL,
          changeOrigin: true,
          ws: true,
        },
      },
    }),
  },
}); 