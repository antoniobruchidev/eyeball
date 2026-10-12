import type { Service } from '../types'

/** What /api/services sends: a whole row to the owner, a status light to a tester. */
export type ServerService =
  | (Omit<Service, 'has_logs'> & { has_logs?: boolean })
  | Pick<Service, 'name' | 'url' | 'state' | 'has_logs'>

/** A tester's row filled out to a Service with nothing to act on, so the
 *  strip renders one shape. The server omits the rest on purpose. */
export function fromServer(raw: ServerService): Service {
  return {
    start: [], stop: [], cwd: '', cwd_abs: '', ours: false, pid: null,
    started_at: null, exit_code: null, phase: null, step: null, failure: null,
    has_logs: true,
    ...raw,
  } as Service
}

export type ToggleAction = 'start' | 'stop' | 'none'

/** What the one button on a service row should do — or `none`, when the
 * honest answer is that eyeball has no button to offer.
 *
 * A sequence in flight outranks everything else: while eyeball is running a
 * service's steps, aborting is the only act left worth offering, and Stop is
 * what does it. Without the `phase` check this returned `start` for the
 * whole of a multi-step start — `ours` is false and the state is `starting`
 * until the final step spawns — so the row offered `Start` for a service
 * that was already starting, the POST behind it was deduped into a 202 that
 * did nothing, and a human watching `step 1/3` pull an image had no way to
 * abort for the rest of the ten-minute step timeout.
 *
 * `none` is the other case worth naming: the service is answering, eyeball
 * did not start it — the human ran it in their own terminal, or eyeball
 * restarted and could not re-adopt it — and the repo declared no stop steps.
 * Eyeball never kills a process it did not start, so there is nothing to run
 * and nothing to hand over; the row says where to go instead. Declared stop
 * steps change that: running them signals nothing eyeball did not spawn, so
 * the button offers a real stop. */
export function toggleAction(service: Service): ToggleAction {
  if (service.phase !== null) return 'stop'
  if (service.ours) return 'stop'
  if (service.state === 'up') return service.stop.length ? 'stop' : 'none'
  return 'start'
}

/** The label for the row's button, or null when the row has no button.
 *
 * Null rather than a third label, because the third label was the bug: a
 * button reading `Copy stop command` appeared exactly when `stop` was empty
 * and there was therefore no command to copy, so every click on it landed in
 * the branch that only apologised. */
export function toggleLabel(service: Service): string | null {
  const action = toggleAction(service)
  if (action === 'none') return null
  return action === 'stop' ? 'Stop' : 'Start'
}

/** What the row says in place of a button: the one true thing eyeball can
 * offer about a service it did not start and was told no way to stop. */
export const HAND_OFF_NOTE = 'stop it where you started it'

export function statusLabel(service: Service): string {
  if (service.state !== 'exited') return service.state
  // No code means it died while eyeball was not running to catch it.
  return service.exit_code === null ? 'exited' : `exited ${service.exit_code}`
}

export function progressLabel(service: Service): string | null {
  if (!service.step) return null
  const { index, total, cmd } = service.step
  return `step ${index}/${total} · ${cmd}`
}

/** What went wrong, counted against the sequence it belongs to.
 *
 * The failure carries an index but not a total, because the total is
 * whichever sequence it came from — a stop failure counted against the
 * start steps would read as a different step entirely.
 *
 * Except when no step failed at all: a sequence that raised outside its step
 * loop has `error` set, no step to number and no exit code, and counting it
 * as a step produced `step 0 of 3 timed out` — a step number that does not
 * exist and a cause that is wrong. The exception text is quoted instead,
 * because it is the only evidence of that failure the human can reach. */
export function failureLabel(service: Service): string | null {
  const failure = service.failure
  if (!failure) return null
  if (failure.error) return `${failure.phase} sequence failed: ${failure.error}`
  const total = failure.phase === 'stop' ? service.stop.length : service.start.length
  const prefix = failure.phase === 'stop' ? 'stop step' : 'step'
  const outcome =
    failure.exit_code === null ? 'timed out' : `failed (exit ${failure.exit_code})`
  return `${prefix} ${failure.index} of ${total} ${outcome}`
}
