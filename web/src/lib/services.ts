import type { Service, Step } from '../types'

export type ToggleAction = 'start' | 'stop' | 'copy-stop'

/** What the one button on a service row should do.
 *
 * `copy-stop` is the case worth naming: the service is answering, but
 * eyeball did not start it — the human ran it in their own terminal, or
 * eyeball restarted and could not re-adopt it. Eyeball never kills a
 * process it did not start — except when the repo declared stop steps of
 * its own, in which case running those steps signals nothing eyeball did
 * not spawn, so the button offers a real stop instead of just the command. */
export function toggleAction(service: Service): ToggleAction {
  if (service.ours) return 'stop'
  if (service.state === 'up') return service.stop.length ? 'stop' : 'copy-stop'
  return 'start'
}

export function toggleLabel(service: Service): string {
  const action = toggleAction(service)
  if (action === 'stop') return 'Stop'
  if (action === 'copy-stop') return 'Copy stop command'
  return 'Start'
}

export function statusLabel(service: Service): string {
  if (service.state !== 'exited') return service.state
  // No code means it died while eyeball was not running to catch it.
  return service.exit_code === null ? 'exited' : `exited ${service.exit_code}`
}

/** The command in the form a human pastes into a fresh terminal.
 *
 * Eyeball itself never runs this string — it sets the child's working
 * directory instead, so a path with a space in it needs no quoting. The
 * `cd` prefix exists only for the copy button. */
export function stepCommand(step: Step): string {
  return `cd ${step.cwd_abs} && ${step.cmd}`
}

export function allStepCommands(steps: Step[]): string {
  return steps.map(stepCommand).join('\n')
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
 * start steps would read as a different step entirely. */
export function failureLabel(service: Service): string | null {
  const failure = service.failure
  if (!failure) return null
  const total = failure.phase === 'stop' ? service.stop.length : service.start.length
  const prefix = failure.phase === 'stop' ? 'stop step' : 'step'
  const outcome =
    failure.exit_code === null ? 'timed out' : `failed (exit ${failure.exit_code})`
  return `${prefix} ${failure.index} of ${total} ${outcome}`
}
