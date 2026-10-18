import { afterEach, describe, expect, it } from 'vitest'
import {
  activeRoutes, loadCollapsed, loadRoutes, saveCollapsed, saveRoutes,
} from './queuePrefs'
import type { Task } from '../types'

const t = (path: string): Task => ({
  id: 1, title: 't', path, what_to_check: '', status: 'pending', note: null,
  feature: null, priority: 'normal', branch: null, commit_sha: null, files: [],
  created_at: '', updated_at: '', resolved_at: null, previews: [],
  verdict_preview_id: null, screenings: [],
})

afterEach(() => localStorage.clear())

describe('queue prefs', () => {
  it('round-trips collapsed groups and routes as JSON arrays', () => {
    saveCollapsed(new Set(['who:a']))
    saveRoutes(new Set(['path:/x']))
    expect(localStorage.getItem('eyeball.collapsed')).toBe('["who:a"]')
    expect([...loadCollapsed()]).toEqual(['who:a'])
    expect([...loadRoutes()]).toEqual(['path:/x'])
    saveRoutes(new Set())
    expect(localStorage.getItem('eyeball.routes')).toBeNull()
  })

  it('reads garbage as empty', () => {
    localStorage.setItem('eyeball.routes', '{nope')
    expect(loadRoutes().size).toBe(0)
    localStorage.setItem('eyeball.routes', '{"a":1}')
    expect(loadRoutes().size).toBe(0)
  })

  it('drops saved routes no task is filed against', () => {
    const on = activeRoutes([t('/a')], new Set(['path:/a', 'path:/gone']))
    expect([...on]).toEqual(['path:/a'])
  })
})
