import { useCallback, useEffect, useRef, useState } from 'react'
import { errorCopy } from '../components/UnlockPrompt'
import { useGatedAction } from '../components/useGatedAction'
import * as api from './api'
import { SetUpActions } from './SetUpActions'
import type { Added, Folders, Repo } from './types'
import { useAction } from './useAction'

interface Props {
  /** The current list: whether the added repo still needs setting up. */
  repos: Repo[]
  onChanged: () => Promise<unknown>
  onClose: () => void
}

/** How long the typing must pause before the browser follows it. */
const FOLLOW_MS = 300

export function AddRepo({ repos, onChanged, onClose }: Props) {
  const [added, setAdded] = useState<Added | null>(null)
  const panel = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => opener?.focus?.()
  }, [])

  // On the window: the focus is on nothing once a pressed button has gone.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') { onClose(); return }
      if (event.key !== 'Tab' || !panel.current) return
      // Tab goes round inside the dialog instead of into the page behind it.
      const items = [...panel.current.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled])')]
      const at = items.indexOf(document.activeElement as HTMLElement)
      const inside = panel.current !== document.activeElement && panel.current.contains(document.activeElement)
      if (inside && at !== (event.shiftKey ? 0 : items.length - 1)) return
      event.preventDefault()
      items.at(event.shiftKey ? -1 : 0)?.focus()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-label="Add repo" tabIndex={-1}
        ref={panel} onClick={event => event.stopPropagation()}>
        <div className="modal-head add-head">
          <h2 className="modal-title">Add repo</h2>
          <button type="button" className="button" onClick={onClose}>Close</button>
        </div>
        {added === null
          ? <ChooseFolder onChanged={onChanged} onAdded={next => { setAdded(next); panel.current?.focus() }} />
          : <AfterAdding added={added} repo={repos.find(r => r.slug === added.slug)} onChanged={onChanged} />}
      </div>
    </div>
  )
}

function ChooseFolder({ onChanged, onAdded }: {
  onChanged: () => Promise<unknown>
  onAdded: (added: Added) => void
}) {
  const [typed, setTyped] = useState('')
  const [listing, setListing] = useState<Folders | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const { run, prompt, gated } = useGatedAction()
  const { act, doing, pending, shown } = useAction(onChanged)
  const list = useRef<HTMLDivElement>(null)
  // The folder last asked for; an answer about another one comes too late.
  const asked = useRef<string | undefined>(undefined)

  const browse = useCallback((path?: string) => {
    asked.current = path
    run(
      () => api.fetchFolders(path),
      found => {
        if (asked.current !== path) return
        setListing(found)
        setRefusal(null)
        // Where the browser starts, unless something was typed meanwhile.
        if (path === undefined) {
          asked.current = found.path
          setTyped(current => current || found.path)
        }
      },
      e => { if (asked.current === path) setRefusal(errorCopy(e)) },
    )
  }, [run])

  useEffect(() => { browse() }, [browse])

  useEffect(() => {
    const path = typed.trim()
    // Behind the lock it would only be refused, and prompt a second time.
    if (path === '' || path === asked.current || gated || pending) return
    const timer = setTimeout(() => browse(path), FOLLOW_MS)
    return () => clearTimeout(timer)
  }, [typed, gated, pending, browse])

  function go(path: string) {
    setTyped(path)
    browse(path)
    // The button pressed is about to go.
    list.current?.focus()
  }

  function add() {
    // As the browser gave it, or without the spaces a paste brings along.
    const path = typed === listing?.path ? typed : typed.trim()
    if (path === '') return
    act({ doing: 'Adding…', call: () => api.addRepo(path), onDone: onAdded })
  }

  return (
    <>
      <form className="add-form" onSubmit={event => { event.preventDefault(); add() }}>
        <label className="add-path">
          Folder
          <input value={typed} onChange={event => setTyped(event.target.value)} placeholder="~/code/my-app"
            autoCapitalize="none" autoComplete="off" autoCorrect="off" spellCheck={false} />
        </label>
        <button type="submit" className="button" disabled={pending || gated || typed.trim() === ''}>
          {doing ?? 'Add'}
        </button>
      </form>
      {shown}
      {prompt}
      {refusal && <p className="modal-note add-note" role="status">{refusal}</p>}
      <div ref={list} tabIndex={-1} className="add-browser">
        {listing === null && !refusal && !prompt && <p className="modal-note">Loading…</p>}
        {listing && (
          <>
            <p className="modal-note add-note">Folders in <span className="add-where">{listing.path}</span></p>
            {listing.parent !== null && (
              <button type="button" className="add-folder" aria-label={`Up to ${listing.parent}`}
                onClick={() => go(listing.parent!)}>
                ↑ Up
              </button>
            )}
            <ul>
              {listing.folders.map(folder => (
                <li key={folder.name}>
                  <button type="button" className="add-folder" onClick={() => go(folder.path)}
                    aria-label={[folder.name, folder.git && 'git', folder.set_up && 'already set up']
                      .filter(Boolean).join(' ')}>
                    <span className="add-name">{folder.name}</span>
                    {folder.git && <span className="repo-tag">git</span>}
                    {folder.set_up && <span className="repo-tag">already set up</span>}
                  </button>
                </li>
              ))}
            </ul>
            {listing.folders.length === 0 && <p className="modal-note">No folders in here.</p>}
            {listing.truncated && (
              <p className="modal-note">
                Only the first {listing.folders.length === 1 ? 'folder is' : `${listing.folders.length} folders are`}
                {' '}shown. Type the path of one that is missing.
              </p>
            )}
          </>
        )}
      </div>
    </>
  )
}

function AfterAdding({ added, repo, onChanged }: {
  added: Added
  repo: Repo | undefined
  onChanged: () => Promise<unknown>
}) {
  const [actions, setActions] = useState<string[] | null>(null)
  const { act, doing, pending, shown } = useAction(onChanged)
  const name = repo?.name ?? added.slug

  return (
    <div className="add-result">
      <p role="status">{name} is in the list.</p>
      {added.warnings.map(warning => <p key={warning} className="add-warning">{warning}</p>)}
      {repo?.state === 'not_set_up' && actions === null && (
        <>
          <p>It needs setting up before it can start.</p>
          <button type="button" className="button" disabled={pending} aria-label={`Set up ${name}`}
            onClick={() => act({
              doing: 'Setting up…', call: () => api.setUpRepo(added.slug), onDone: r => setActions(r.actions),
            })}>
            {doing ?? 'Set up'}
          </button>
        </>
      )}
      {shown}
      {actions && <SetUpActions actions={actions} />}
    </div>
  )
}
