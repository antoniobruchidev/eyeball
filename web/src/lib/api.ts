import type { Config, Counts, Task } from '../types'

/** Marks a request as coming from the dashboard itself.
 *
 * Not a secret and not authentication — a custom header is simply not on
 * the CORS-safelist, so a cross-origin page cannot send one without a
 * preflight, and the server answers no preflight. That is what keeps a
 * random page you visit from passing tasks on a well-known localhost port. */
const DASHBOARD_HEADERS = {
  'content-type': 'application/json',
  'x-eyeball-dashboard': '1',
}

async function json<T>(responsePromise: Promise<Response>): Promise<T> {
  const response = await responsePromise
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: response.statusText }))
    throw new Error(body.detail ?? 'request failed')
  }
  return response.json() as Promise<T>
}

export function fetchTasks(status?: string) {
  const query = status ? `?status=${encodeURIComponent(status)}` : ''
  return json<{ tasks: Task[]; counts: Counts }>(fetch(`/api/tasks${query}`))
}

export function setVerdict(id: number, verdict: 'pass' | 'fail', note?: string) {
  return json<Task>(
    fetch(`/api/tasks/${id}/verdict`, {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({ verdict, note: note ?? null }),
    }),
  )
}

export function archive(id: number, reason: string) {
  return json<Task>(
    fetch(`/api/tasks/${id}/archive`, {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({ reason }),
    }),
  )
}

export function getConfig() {
  return json<Config>(fetch('/api/config'))
}

export function putConfig(values: Partial<Config>) {
  return json<Config>(
    fetch('/api/config', {
      method: 'PUT',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(values),
    }),
  )
}

/** Subscribe to server-pushed change notifications. Returns an unsubscribe fn. */
export function subscribe(onChange: () => void): () => void {
  const source = new EventSource('/api/events')
  source.addEventListener('tasks', () => onChange())
  return () => source.close()
}
