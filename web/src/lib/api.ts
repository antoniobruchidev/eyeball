import { refusalOf } from './access'
import type { PairAllInfo } from './phoneLink'
import { isLockedResponse, lock, LockedError, unlockHeaders, UnlockError } from './terminalLock'
import type { ServerService } from './services'
import type { DeviceList, RoomPage, TokenKind, Config, Counts, DocGroup, EnvFile, FileContent, FileTree, InboxItem, ScreenerBatch, ScreenerInfo, Service, Task, TaskFiles } from '../types'

/** Marks a request as coming from the dashboard itself.
 *
 * Not a secret and not authentication — a custom header is simply not on
 * the CORS-safelist, so a cross-origin page cannot send one without a
 * preflight, and the server answers no preflight. That is what keeps a
 * random page you visit from passing tasks on a well-known localhost port. */
export const DASHBOARD_HEADERS = {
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
    const refusal = refusalOf(detail)
    if (refusal) throw refusal
    const message = typeof detail === 'object' && detail !== null ? detail.message : detail
    throw new Error(message ?? 'request failed')
  }
  return response.json() as Promise<T>
}

/** `json` for the routes a terminal lock gates on a remote device: a locked
 * 403 drops the stale token and throws `LockedError` (type the password,
 * retry); a 423 throws `UnlockError('locked_out')` (a password cannot help). */
export async function gatedJson<T>(responsePromise: Promise<Response>): Promise<T> {
  const response = await responsePromise
  if (!response.ok) {
    const body = await response.clone().json().catch(() => ({} as Record<string, unknown>))
    if (isLockedResponse(body)) { lock(); throw new LockedError(typeof body.detail === 'string' ? body.detail : undefined) }
    if (response.status === 423 || body.locked_out === true) {
      throw new UnlockError('locked_out', typeof body.detail === 'string' ? body.detail : 'locked out')
    }
  }
  return json<T>(Promise.resolve(response))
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

/** Share tasks with the tester token, or take them back. Owner only. */
export function shareTasks(ids: number[], shared: boolean) {
  return json<{ changed: number }>(
    fetch('/api/tasks/share', {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({ ids, shared }),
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

export function fetchScreener() {
  return json<ScreenerInfo>(fetch('/api/screener'))
}

export function startScreenings(taskIds: number[]) {
  return json<ScreenerBatch>(
    fetch('/api/screenings', {
      method: 'POST',
      headers: DASHBOARD_HEADERS,
      body: JSON.stringify({ task_ids: taskIds }),
    }),
  )
}

/** Evidence images live behind the dashboard header, which an <img src>
 * cannot send — so they travel as blobs. Callers own revoking the URL. */
export function fetchScreeningShot(screeningId: number, name: string) {
  return fetch(
    `/api/screenings/${screeningId}/shot/${encodeURIComponent(name)}`,
    { headers: DASHBOARD_HEADERS },
  ).then(async r => {
    if (!r.ok) throw new Error('could not load the screenshot')
    return URL.createObjectURL(await r.blob())
  })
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

/** The agent's contract and notebook — CLAUDE.md files and memory entries —
 * grouped by the scope (repo, or a service) they belong to. Guarded like
 * every other dashboard route: a cross-origin page cannot send the header. */
export function fetchDocs() {
  return json<{ groups: DocGroup[] }>(
    fetch('/api/docs', { headers: DASHBOARD_HEADERS }),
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

export function fetchServices() {
  return json<{ services: ServerService[]; error: string | null }>(fetch('/api/services'))
}

/** Start a declared service.
 *
 * No body, deliberately: the server takes the command from
 * `.eyeball/services.json`, and a request that could carry one would make
 * the dashboard a remote shell.
 *
 * Start, stop and the env routes are gated like the device actions: a
 * remote device needs the terminal unlock (a locked 403 throws
 * `LockedError`, a 423 `UnlockError('locked_out')`). The list and the
 * logs stay open. */
export function startService(name: string) {
  return gatedJson<Service>(
    fetch(`/api/services/${encodeURIComponent(name)}/start`, {
      method: 'POST',
      headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
    }),
  )
}

export function stopService(name: string) {
  return gatedJson<Service>(
    fetch(`/api/services/${encodeURIComponent(name)}/stop`, {
      method: 'POST',
      headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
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
  return gatedJson<EnvFile>(
    fetch(`/api/services/${encodeURIComponent(name)}/env`, {
      headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
    }),
  )
}

/** The revision sentinel for "no .env file exists yet". Mirrors
 * `ENV_ABSENT` in src/eyeball/api.py — the server sends this as `revision`
 * when there is nothing on disk yet, and expects it back unchanged to mean
 * "write assuming the file is still absent". One named constant so client
 * and server never drift apart on the literal. */
export const ENV_ABSENT = 'absent'

/** Set one key.
 *
 * `revision` is what the server checks before writing: it refuses rather
 * than clobbering a file that moved since the modal opened.
 *
 * Named fields, not positional `string` parameters: `key` and `value` sit
 * next to each other and TypeScript cannot tell them apart by position, so
 * a transposed call site used to compile, typecheck, and pass the whole
 * suite while writing the value into the key field of a real `.env`. An
 * object literal turns that swap into a compile error instead. */
export function saveEnvValue({ name, revision, key, value }: {
  name: string
  revision: string
  key: string
  value: string
}) {
  return gatedJson<EnvFile>(
    fetch(`/api/services/${encodeURIComponent(name)}/env`, {
      method: 'PUT',
      headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
      body: JSON.stringify({ revision, key, value }),
    }),
  )
}

export function deleteEnvKey({ name, revision, key }: {
  name: string
  revision: string
  key: string
}) {
  const query = `?revision=${encodeURIComponent(revision)}`
  return gatedJson<EnvFile>(
    fetch(
      `/api/services/${encodeURIComponent(name)}/env/${encodeURIComponent(key)}${query}`,
      { method: 'DELETE', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() } },
    ),
  )
}

/** Subscribe to server-pushed change notifications. Returns an unsubscribe fn.
 *
 * Event names on one stream (`sends` when Claude sends the owner a file, `terminals` when a terminal tab or a handoff changes state): `tasks` when the queue moves, `services`
 * when a service's status does, `screener` when a screening batch updates.
 * One EventSource, because the server pushes all off the same tick. */
export function subscribe(handlers: {
  tasks?: () => void
  services?: () => void
  screener?: () => void
  devices?: () => void
  room?: () => void
  sends?: () => void
  terminals?: () => void
}): () => void {
  const source = new EventSource('/api/events')
  if (handlers.tasks) source.addEventListener('tasks', handlers.tasks)
  if (handlers.services) source.addEventListener('services', handlers.services)
  if (handlers.screener) source.addEventListener('screener', handlers.screener)
  if (handlers.devices) source.addEventListener('devices', handlers.devices)
  if (handlers.room) source.addEventListener('room', handlers.room)
  if (handlers.sends) source.addEventListener('sends', handlers.sends)
  if (handlers.terminals) source.addEventListener('terminals', handlers.terminals)
  return () => source.close()
}

/** The git-tracked files of the repo, read-only (owner only): of the main
 * checkout, or of `checkout` (one of the repo's worktrees). */
export function fetchFileTree(checkout?: string) {
  const url = checkout ? `/api/files/tree?checkout=${encodeURIComponent(checkout)}` : '/api/files/tree'
  return json<FileTree>(fetch(url, { headers: DASHBOARD_HEADERS }))
}

export function fetchFile(path: string, checkout?: string) {
  return json<FileContent>(
    fetch(fileQuery('/api/files/content', path, checkout), { headers: DASHBOARD_HEADERS }),
  )
}

/** Where a media element can load the file's bytes: that route does not need
 * the dashboard header, which an <img> or <audio> could not send. */
export function rawFileUrl(path: string, checkout?: string): string {
  return fileQuery('/api/files/raw', path, checkout)
}

function fileQuery(route: string, path: string, checkout?: string): string {
  let url = `${route}?path=${encodeURIComponent(path)}`
  if (checkout) url += `&checkout=${encodeURIComponent(checkout)}`
  return url
}

export function fetchTaskFiles(id: number) {
  return json<TaskFiles>(fetch(`/api/tasks/${id}/files`, { headers: DASHBOARD_HEADERS }))
}

export function fetchInbox() {
  return json<{ items: InboxItem[] }>(fetch('/api/inbox', { headers: DASHBOARD_HEADERS }))
}

/** What the Connect phone dialog needs; 409 when the server is not reachable. */
export function phoneLink() {
  return gatedJson<{ hosts: string[]; port: number; secure: boolean; token: string; pair?: string }>(
    fetch('/api/phone-link', { headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() } }),
  )
}

/** Every repo's pairing on this host; null when the server refuses (a remote
 * viewer gets 403) or cannot answer, so the dialog just hides the option. */
export async function getPhoneLinkAll(host?: string): Promise<PairAllInfo | null> {
  try {
    const query = host ? `?host=${encodeURIComponent(host)}` : ''
    const response = await fetch(`/api/phone-link/all${query}`, { headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() } })
    if (!response.ok) return null
    return (await response.json()) as PairAllInfo
  } catch {
    return null
  }
}

/** The owner's device list. A 404 means a loopback-only server with no
 * remote access, so there is nothing to approve: callers hide the UI. */
export async function listDevices(): Promise<DeviceList | null> {
  const response = await fetch('/api/devices', { headers: DASHBOARD_HEADERS })
  if (response.status === 404) return null
  return json<DeviceList>(Promise.resolve(response))
}

export function allowDevice(id: string, name: string) {
  return gatedJson<unknown>(
    fetch(`/api/devices/${encodeURIComponent(id)}/allow`, {
      method: 'POST', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() }, body: JSON.stringify({ name }),
    }),
  )
}

export function denyDevice(id: string) {
  return json<unknown>(
    fetch(`/api/devices/${encodeURIComponent(id)}/deny`, {
      method: 'POST', headers: DASHBOARD_HEADERS,
    }),
  )
}

/** 204, so no body to parse. */
export async function forgetDevice(id: string) {
  const response = await fetch(`/api/devices/${encodeURIComponent(id)}`, {
    method: 'DELETE', headers: DASHBOARD_HEADERS,
  })
  if (!response.ok) await json<never>(Promise.resolve(response))
}

export function rotateToken(kind: TokenKind) {
  return gatedJson<{ kind: TokenKind; token: string }>(
    fetch(`/api/tokens/${kind}/rotate`, {
      method: 'POST', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
    }),
  )
}

/** Let a locked-out device try the terminal password again. 204. */
export async function clearLockout(id: string) {
  const response = await fetch(`/api/devices/${encodeURIComponent(id)}/clear-lockout`, {
    method: 'POST', headers: { ...DASHBOARD_HEADERS, ...unlockHeaders() },
  })
  if (!response.ok) await gatedJson<never>(Promise.resolve(response))
}

/** The room: messages and voice notes between the owner and testers. */
export function fetchRoom(after = 0) {
  return json<RoomPage>(fetch(`/api/room?after=${after}`, { headers: DASHBOARD_HEADERS }))
}

export function fetchRoomUnread() {
  return json<{ unread: number }>(fetch('/api/room/unread', { headers: DASHBOARD_HEADERS }))
}

export function sendRoomMessage(body: string, secret: boolean) {
  return json<unknown>(
    fetch('/api/room/messages', {
      method: 'POST', headers: DASHBOARD_HEADERS, body: JSON.stringify({ body, secret }),
    }),
  )
}

export function sendRoomVoice(clip: Blob, durationMs: number, secret: boolean) {
  return json<unknown>(
    fetch(`/api/room/voice?duration_ms=${Math.round(durationMs)}&secret=${secret ? 1 : 0}`, {
      method: 'POST',
      headers: { 'x-eyeball-dashboard': '1', 'content-type': 'audio/mp4' },
      body: clip,
    }),
  )
}

async function noContent(responsePromise: Promise<Response>): Promise<void> {
  const response = await responsePromise
  if (response.ok) return
  const body = await response.json().catch(() => ({ detail: response.statusText }))
  throw new Error(typeof body.detail === 'string' ? body.detail : 'request failed')
}

export function deleteRoomMessage(id: number) {
  return noContent(fetch(`/api/room/messages/${id}`, { method: 'DELETE', headers: DASHBOARD_HEADERS }))
}

export function markRoomRead(lastId: number) {
  return noContent(fetch('/api/room/read', {
    method: 'POST', headers: DASHBOARD_HEADERS, body: JSON.stringify({ last_id: lastId }),
  }))
}

export function clearRoom() {
  return noContent(fetch('/api/room', { method: 'DELETE', headers: DASHBOARD_HEADERS }))
}
