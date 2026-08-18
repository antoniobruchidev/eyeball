import { describe, expect, it } from 'vitest'
import { startCommand, statusLabel, stopCommand, toggleAction, toggleLabel } from './services'
import type { Service } from '../types'

function service(over: Partial<Service> = {}): Service {
  return {
    name: 'web', start: 'npm run dev', stop: '', cwd: 'apps/web',
    cwd_abs: '/repo/apps/web', url: 'http://localhost:3000', instructions: '',
    state: 'down', ours: false, pid: null, started_at: null, exit_code: null,
    ...over,
  }
}

describe('toggleAction', () => {
  it('offers to start a service that is down', () => {
    expect(toggleAction(service({ state: 'down' }))).toBe('start')
  })

  it('offers to start a service that died', () => {
    expect(toggleAction(service({ state: 'exited', exit_code: 1 }))).toBe('start')
  })

  it('offers to stop a service we own', () => {
    expect(toggleAction(service({ state: 'up', ours: true }))).toBe('stop')
  })

  it('offers to stop a service we own but is still starting', () => {
    expect(toggleAction(service({ state: 'starting', ours: true }))).toBe('stop')
  })

  it('never offers to kill a process we did not start', () => {
    expect(toggleAction(service({ state: 'up', ours: false }))).toBe('copy-stop')
    expect(toggleLabel(service({ state: 'up', ours: false }))).toBe('Copy stop command')
  })
})

describe('statusLabel', () => {
  it('names the exit code when there is one', () => {
    expect(statusLabel(service({ state: 'exited', exit_code: 7 }))).toBe('exited 7')
  })

  it('says plain "exited" when the code is unknown, as after a restart', () => {
    expect(statusLabel(service({ state: 'exited', exit_code: null }))).toBe('exited')
  })

  it('passes the other states through', () => {
    expect(statusLabel(service({ state: 'starting' }))).toBe('starting')
  })
})

describe('the copyable commands', () => {
  it('prefixes the absolute directory, because a human pastes this', () => {
    expect(startCommand(service())).toBe('cd /repo/apps/web && npm run dev')
  })

  it('is empty when no stop command was declared', () => {
    expect(stopCommand(service())).toBe('')
  })

  it('prefixes the stop command the same way', () => {
    expect(stopCommand(service({ stop: 'pkill -f vite' })))
      .toBe('cd /repo/apps/web && pkill -f vite')
  })
})
