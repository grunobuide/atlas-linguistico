import { defineConfig } from 'vite';

// Em desenvolvimento, /api vai para o servidor Python (uv run isogloss serve, porta 8000).
export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000'
    }
  }
});
