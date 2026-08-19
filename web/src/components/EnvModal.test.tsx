import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { EnvModal } from './EnvModal'
import type { EnvFile } from '../types'

const noop = () => {}

function file(over: Partial<EnvFile> = {}): EnvFile {
  return {
    path: '/repo/apps/web/.env',
    exists: true,
    revision: 'abc123',
    entries: [
      { key: 'DB_HOST', value: 'localhost', editable: true, reason: '' },
      { key: 'API_KEY', value: 's3cr3t', editable: true, reason: '' },
    ],
    ...over,
  }
}

function render(over: Partial<EnvFile> | null = {}, props = {}) {
  return renderToStaticMarkup(
    <EnvModal
      file={over === null ? null : file(over)}
      error={null}
      busy={false}
      onSave={noop}
      onDelete={noop}
      onClose={noop}
      {...props}
    />,
  )
}

describe('EnvModal', () => {
  it('always shows which file it is editing', () => {
    expect(render()).toContain('/repo/apps/web/.env')
  })

  it('lists the keys', () => {
    const markup = render()
    expect(markup).toContain('DB_HOST')
    expect(markup).toContain('API_KEY')
  })

  it('does not put a secret on screen', () => {
    // The one new exposure this feature creates, and the whole reason
    // values are masked by default.
    const markup = render()
    expect(markup).not.toContain('s3cr3t')
    expect(markup).not.toContain('localhost')
  })

  it('says a change will not reach a running service until it restarts', () => {
    expect(render()).toContain('restart')
  })

  it('offers an empty row when the file does not exist yet', () => {
    const markup = render({ exists: false, entries: [], revision: 'absent' })
    expect(markup).toContain('<input')
    expect(markup).toContain('+')
  })

  it('explains a row it cannot edit instead of hiding it', () => {
    const markup = render({ entries: [
      { key: 'PRIVATE_KEY', value: '"-----BEGIN', editable: false,
        reason: 'value spans multiple lines' },
    ] })

    expect(markup).toContain('PRIVATE_KEY')
    expect(markup).toContain('value spans multiple lines')
  })

  it('shows a server error where the human is looking', () => {
    const markup = render({}, { error: 'changed since you opened it' })
    expect(markup).toContain('changed since you opened it')
  })
})
