import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: { outDir: '../src/eyeball/static', emptyOutDir: true },
  server: { proxy: { '/api': 'http://localhost:7317' } },
  // jsdom only: most components still test via renderToStaticMarkup with no
  // DOM at all. QueueRail's checkbox/select-all interactions need a real
  // document to fire events against, which is what pulls this in.
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'] },
})
