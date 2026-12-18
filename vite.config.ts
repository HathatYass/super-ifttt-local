import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

// Tauri espera un puerto fijo y no debe ocultar errores de Rust.
export default defineConfig(({ mode }) => ({
  plugins: [svelte()],
  clearScreen: false,
  server: { port: 5173, strictPort: true },
  envPrefix: ['VITE_', 'TAURI_ENV_'],
  define: {
    // `vite --mode mock`: la UI funciona en un navegador normal con datos simulados
    __MOCK_IPC__: JSON.stringify(mode === 'mock'),
  },
  build: {
    target: 'chrome105', // WebView2 en Windows 10/11
    minify: 'esbuild',
    sourcemap: false,
  },
  test: { environment: 'node', include: ['tests/frontend/**/*.test.ts'] },
}));
