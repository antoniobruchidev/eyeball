import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: { outDir: '../src/eyeball/static', emptyOutDir: true },
  server: { proxy: { '/api': 'http://localhost:7317' } },
})
