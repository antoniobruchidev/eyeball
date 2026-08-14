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

/** Record a verdict.
 *
 * `previewVersion` is the version the pane was showing when the human
 * decided. The server pins it as `verdict_preview_id`, so passing the
 * displayed version — not letting the server guess "latest" — is what keeps
 * a Verified record meaning "someone looked at *that* document". Null for a
 * task with no previews; the server then pins nothing. */
export function setVerdict(
  id: number,
  verdict: 'pass' | 'fail',
  note?: string,
  previewVersion?: number | null,
) {
  return json<Task>(
    fetch(`/api/tasks/${id}/verdict`, {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({
        verdict,
        note: note ?? null,
        preview_version: previewVersion ?? null,
      }),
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

/** The raw document for the Source view, read from the dashboard's own
 * origin rather than the preview origin the iframe uses.
 *
 * The preview server sends no Access-Control-Allow-Origin — it exists to be
 * unreachable from anywhere else, dashboard included — so `fetch`ing it
 * directly is blocked by CORS even though `<iframe src>` navigation to the
 * same URL works fine (navigation is not subject to CORS). This route
 * serves the same bytes same-origin instead, so Source keeps working
 * without widening the preview origin at all. */
export function getPreviewSource(taskId: number, version: number) {
  return fetch(`/api/tasks/${taskId}/preview/${version}`, {
    headers: DASHBOARD_HEADERS,
  }).then(r => {
    if (!r.ok) throw new Error('could not load the document')
    return r.text()
  })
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
