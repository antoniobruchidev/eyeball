import { createRoot } from 'react-dom/client'
import App from './App.tsx'
import { CrashBoundary } from './components/CrashBoundary'

createRoot(document.getElementById('root')!).render(
  // Last resort for an error outside any window: a message, not a blank page.
  <CrashBoundary what="The dashboard"><App /></CrashBoundary>,
)
