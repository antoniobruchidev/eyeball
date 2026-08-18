import type { Service } from '../types'

export type ToggleAction = 'start' | 'stop' | 'copy-stop'

/** What the one button on a service row should do.
 *
 * `copy-stop` is the case worth naming: the service is answering, but
 * eyeball did not start it — the human ran it in their own terminal, or
 * eyeball restarted and could not re-adopt it. Eyeball never kills a
 * process it did not start, so the button hands over the command instead
 * of pretending it can do it. */
export function toggleAction(service: Service): ToggleAction {
  if (service.ours) return 'stop'
  if (service.state === 'up') return 'copy-stop'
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
export function startCommand(service: Service): string {
  return `cd ${service.cwd_abs} && ${service.start}`
}

export function stopCommand(service: Service): string {
  return service.stop ? `cd ${service.cwd_abs} && ${service.stop}` : ''
}
