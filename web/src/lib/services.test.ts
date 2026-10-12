import { describe, expect, it } from 'vitest'
import {
  failureLabel, fromServer, progressLabel, statusLabel, toggleAction, toggleLabel,
} from './services'
import type { Service, Step } from '../types'

function step(cmd: string, cwd = '', cwd_abs = '/repo'): Step {
  return { cmd, cwd, cwd_abs, timeout: null }
}

function service(over: Partial<Service> = {}): Service {
  return {
    name: 'web',
    start: [step('npm run dev', '', '/repo/apps/web')],
    stop: [],
    cwd: 'apps/web', cwd_abs: '/repo/apps/web',
    url: 'http://localhost:3000',
    state: 'down', ours: false, pid: null, started_at: null, exit_code: null,
    phase: null, step: null, failure: null, has_logs: true,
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

  it('never offers to kill a process we did not start when no stop steps are declared', () => {
    // No button at all, rather than one labelled `Copy stop command` that
    // appeared exactly when `stop` was empty and so could never copy
    // anything. What the row shows instead is HAND_OFF_NOTE.
    const s = service({ state: 'up', ours: false, stop: [] })

    expect(toggleAction(s)).toBe('none')
    expect(toggleLabel(s)).toBeNull()
  })

  it('offers Stop while a sequence of its own is in flight', () => {
    // Mid-sequence a service is not ours yet (the last start step has not
    // spawned) and reads `starting`, which used to mean the row offered
    // `Start` — a POST the supervisor deduped into a 202 that did nothing,
    // leaving no way at all to abort a start from the dashboard.
    expect(toggleAction(service({
      state: 'starting', ours: false, phase: 'start',
      step: { index: 1, total: 3, cmd: 'docker compose up -d db' },
    }))).toBe('stop')
  })

  it('offers Stop while its stop steps are still running', () => {
    // `down` rather than `up`: mid-stop the container may already be gone
    // and the probe silent, and without the phase check that reads as a
    // service to Start — offering to race the stop that is still running.
    expect(toggleAction(service({
      state: 'down', ours: false, phase: 'stop', stop: [step('docker compose down')],
      step: { index: 1, total: 1, cmd: 'docker compose down' },
    }))).toBe('stop')
  })

  it('offers a real stop for a service we do not own when it declares stop steps', () => {
    expect(toggleAction(service({ state: 'up', ours: false, stop: [step('pkill -f vite')] })))
      .toBe('stop')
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

describe('progressLabel', () => {
  it('names the step and how far along it is', () => {
    expect(progressLabel(service({
      phase: 'start', step: { index: 2, total: 4, cmd: 'python manage.py migrate' },
    }))).toBe('step 2/4 · python manage.py migrate')
  })

  it('is null when nothing is running', () => {
    expect(progressLabel(service())).toBeNull()
  })
})

describe('failureLabel', () => {
  it('names the failing step out of the sequence it belongs to', () => {
    expect(failureLabel(service({
      start: [step('a'), step('b'), step('c')],
      failure: { phase: 'start', index: 2, cmd: 'b', exit_code: 4, error: null },
    }))).toBe('step 2 of 3 failed (exit 4)')
  })

  it('says timed out when there is no exit code', () => {
    expect(failureLabel(service({
      start: [step('a')],
      failure: { phase: 'start', index: 1, cmd: 'a', exit_code: null, error: null },
    }))).toBe('step 1 of 1 timed out')
  })

  it('quotes the exception when the sequence itself failed, rather than inventing a step', () => {
    // index 0 and no exit code used to render as `step 0 of 2 timed out`:
    // a step number that does not exist, a cause that is wrong, and the
    // exception text — the only evidence there is — shown nowhere at all.
    expect(failureLabel(service({
      start: [step('a'), step('b')],
      failure: {
        phase: 'start', index: 0, cmd: '', exit_code: null,
        error: 'PermissionError: [Errno 1] Operation not permitted',
      },
    }))).toBe(
      'start sequence failed: PermissionError: [Errno 1] Operation not permitted',
    )
  })

  it('counts a stop failure against the stop sequence', () => {
    expect(failureLabel(service({
      stop: [step('x'), step('y')],
      failure: { phase: 'stop', index: 2, cmd: 'y', exit_code: 1, error: null },
    }))).toBe('stop step 2 of 2 failed (exit 1)')
  })

  it('is null when there is no failure', () => {
    expect(failureLabel(service())).toBeNull()
  })
})

describe('fromServer', () => {
  it('fills a tester row out to a whole Service with nothing to act on', () => {
    const s = fromServer({ name: 'web', url: 'http://x', state: 'up', has_logs: true })
    expect(s).toMatchObject({
      name: 'web', url: 'http://x', state: 'up', has_logs: true,
      start: [], stop: [], ours: false, pid: null, phase: null, step: null, failure: null,
    })
  })

  it('leaves an owner row as it is', () => {
    const owner = {
      name: 'web', start: [], stop: [], cwd: '.', cwd_abs: '/r', url: '', state: 'down' as const,
      ours: true, pid: 4, started_at: 'now', exit_code: null, phase: null, step: null, failure: null,
    }
    expect(fromServer(owner)).toMatchObject({ ...owner, has_logs: true })
  })
})
