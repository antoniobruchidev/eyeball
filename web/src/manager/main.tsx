import { createRoot } from 'react-dom/client'
import { CrashBoundary } from '../components/CrashBoundary'
import { ManagerApp } from './ManagerApp'

createRoot(document.getElementById('root')!).render(
  <CrashBoundary what="The repo manager"><ManagerApp /></CrashBoundary>,
)
