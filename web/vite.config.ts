import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: '../src/eyeball/static', emptyOutDir: true,
    // The dashboard, and the repo manager's page.
    rolldownOptions: { input: { index: 'index.html', manager: 'manager.html' } },
  },
  server: { proxy: { '/api': process.env.EYEBALL_DEV_API ?? 'http://localhost:7317' } },
  // jsdom only: most components still test via renderToStaticMarkup with no
  // DOM at all. QueueRail's checkbox/select-all interactions need a real
  // document to fire events against, which is what pulls this in.
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'] },
})
