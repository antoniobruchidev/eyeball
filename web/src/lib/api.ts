import type { Config, Counts, EnvFile, Service, Task } from '../types'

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
    // Every route sends `detail` as a string except the env routes' 409,
    // which sends `{ message, entries, revision }` — an object stringifies
    // to "[object Object]", so pull the message out when it is shaped that
    // way rather than changing what every other caller sees.
    const detail = body.detail
    const message = typeof detail === 'object' && detail !== null ? detail.message : detail
    throw new Error(message ?? 'request failed')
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

export function fetchServices() {
  return json<{ services: Service[]; error: string | null }>(fetch('/api/services'))
}

/** Start a declared service.
 *
 * No body, deliberately: the server takes the command from
 * `.eyeball/services.json`, and a request that could carry one would make
 * the dashboard a remote shell. */
export function startService(name: string) {
  return json<Service>(
    fetch(`/api/services/${encodeURIComponent(name)}/start`, {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
    }),
  )
}

export function stopService(name: string) {
  return json<Service>(
    fetch(`/api/services/${encodeURIComponent(name)}/stop`, {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
    }),
  )
}

export function fetchServiceLogs(name: string, lines = 200) {
  return fetch(
    `/api/services/${encodeURIComponent(name)}/logs?lines=${lines}`,
    { headers: DASHBOARD_HEADERS },
  ).then(r => {
    if (!r.ok) throw new Error('could not load the log')
    return r.text()
  })
}

export function fetchEnv(name: string) {
  return json<EnvFile>(
    fetch(`/api/services/${encodeURIComponent(name)}/env`, {
      headers: DASHBOARD_HEADERS,
    }),
  )
}

/** Set one key.
 *
 * `revision` is what the server checks before writing: it refuses rather
 * than clobbering a file that moved since the modal opened. */
export function saveEnvValue(
  name: string, revision: string, key: string, value: string,
) {
  return json<EnvFile>(
    fetch(`/api/services/${encodeURIComponent(name)}/env`, {
      method: 'PUT',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({ revision, key, value }),
    }),
  )
}

export function deleteEnvKey(name: string, revision: string, key: string) {
  const query = `?revision=${encodeURIComponent(revision)}`
  return json<EnvFile>(
    fetch(
      `/api/services/${encodeURIComponent(name)}/env/${encodeURIComponent(key)}${query}`,
      { method: 'DELETE', headers: DASHBOARD_HEADERS },
    ),
  )
}

/** Subscribe to server-pushed change notifications. Returns an unsubscribe fn.
 *
 * Two event names on one stream: `tasks` when the queue moves, `services`
 * when a service's status does. One EventSource, because the server pushes
 * both off the same tick. */
export function subscribe(handlers: {
  tasks?: () => void
  services?: () => void
}): () => void {
  const source = new EventSource('/api/events')
  if (handlers.tasks) source.addEventListener('tasks', handlers.tasks)
  if (handlers.services) source.addEventListener('services', handlers.services)
  return () => source.close()
}
