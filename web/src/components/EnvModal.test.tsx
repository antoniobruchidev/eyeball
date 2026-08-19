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
    // Discriminates the empty-file add-row from the populated state, where
    // no key input is rendered at all (a bare '+' check cannot fail: the
    // "+ Add a key" button renders in every state).
    expect(markup).toContain('env-key-input')
  })

  it('explains a row it cannot edit instead of hiding it', () => {
    const markup = render({ entries: [
      { key: 'PRIVATE_KEY', value: '"-----BEGIN', editable: false,
        reason: 'value spans multiple lines' },
    ] })

    expect(markup).toContain('PRIVATE_KEY')
    expect(markup).toContain('value spans multiple lines')

    // Proves the locked row itself rendered, so the absence checks below
    // cannot pass simply because nothing rendered at all.
    expect(markup).toContain('env-locked')

    // A locked row must never offer the controls that let you reveal, edit
    // or delete a value the server will refuse to change. Checked as
    // '>Word<' rather than a bare substring: the dialog's own
    // aria-label="Edit environment file" contains "Edit", so a bare
    // not.toContain('Edit') would always pass regardless of the row.
    expect(markup).not.toContain('>Reveal<')
    expect(markup).not.toContain('>Edit<')
    expect(markup).not.toContain('>Delete<')
  })

  it('shows a server error where the human is looking', () => {
    const markup = render({}, { error: 'changed since you opened it' })
    expect(markup).toContain('changed since you opened it')
  })

  it('shows a loading state while the file has not arrived yet, not an editable empty file', () => {
    const markup = render(null)

    // Proves the loading branch itself rendered.
    expect(markup).toContain('modal-loading')

    // A null file must not look like an existing, empty file: no add-row
    // inputs and no '+ Add a key' control offering to create one.
    expect(markup).not.toContain('<input')
    expect(markup).not.toContain('+ Add a key')
  })

  it('still offers the add-row controls for an existing, empty file', () => {
    // Paired with the loading-state test above: together they prove the
    // component tells "still loading" apart from "loaded and empty".
    const markup = render({ exists: false, entries: [], revision: 'absent' })
    expect(markup).toContain('<input')
    expect(markup).toContain('+ Add a key')
  })
})
