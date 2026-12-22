import { useCallback, useEffect, useRef, useState } from 'react'
import { errorCopy } from '../components/UnlockPrompt'
import { useGatedAction } from '../components/useGatedAction'
import { useSettled } from '../lib/useSettled'
import * as api from './api'
import { Dialog } from './Dialog'
import { PortsChanged } from './PortsChanged'
import { SetUpActions } from './SetUpActions'
import type { Added, Folders, Repo, SetUp } from './types'
import { useAction, type Action } from './useAction'

interface Props {
  /** The current list: whether the added repo still needs setting up. */
  repos: Repo[]
  onChanged: () => Promise<unknown>
  onClose: () => void
}

/** How long the typing must pause before the browser follows it. */
const FOLLOW_MS = 300

export function AddRepo({ repos, onChanged, onClose }: Props) {
  // Here, so that closing the dialog drops what waits for the password.
  const action = useAction(onChanged)
  const { sending } = action
  const [added, setAdded] = useState<Added | null>(null)
  const [byHand, setByHand] = useState(false)

  return (
    // Not closed while a request is on its way: its answer may hold a warning.
    <Dialog title="Add repo" busy={sending} unsaved={byHand && added === null} step={added} onClose={onClose}>
      {added === null
        ? <ChooseFolder action={action} onAdded={setAdded} onByHand={setByHand} />
        : <AfterAdding added={added} repo={repos.find(r => r.slug === added.slug)} action={action} />}
    </Dialog>
  )
}

function ChooseFolder({ action, onAdded, onByHand }: {
  action: Action
  onAdded: (added: Added) => void
  /** Whether the path was typed, and not put there by the browser. */
  onByHand: (byHand: boolean) => void
}) {
  const [typed, setTyped] = useState('')
  const [listing, setListing] = useState<Folders | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const { run, prompt, gated } = useGatedAction()
  const { act, doing, pending, shown } = action
  const settled = useSettled(listing)
  const list = useRef<HTMLDivElement>(null)
  // The folder last asked for; an answer about another one comes too late.
  const asked = useRef<string | undefined>(undefined)

  // A path the browser put in the field: exact, spaces in its name included.
  // A typed one may have brought some along when it was pasted.
  const picked = useRef<string | null>(null)
  const exact = (text: string) => text === picked.current ? text : text.trim()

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
          picked.current = found.path
          setTyped(current => current || found.path)
        }
      },
      e => { if (asked.current === path) setRefusal(errorCopy(e)) },
    )
  }, [run])

  useEffect(() => { browse() }, [browse])

  useEffect(() => {
    const path = exact(typed)
    // Behind the lock it would only be refused, and prompt a second time.
    if (path === '' || path === asked.current || gated || pending) return
    const timer = setTimeout(() => browse(path), FOLLOW_MS)
    return () => clearTimeout(timer)
  }, [typed, gated, pending, browse])

  function go(path: string) {
    if (!settled()) return
    picked.current = path
    setTyped(path)
    onByHand(false)
    browse(path)
    // The button pressed is about to go.
    list.current?.focus()
  }

  function type(text: string) {
    setTyped(text)
    onByHand(text.trim() !== '' && text !== picked.current)
  }

  function add() {
    const path = exact(typed)
    if (path === '') return
    act({ doing: 'Adding…', call: () => api.addRepo(path), onDone: onAdded })
  }

  return (
    <>
      <form className="add-form" onSubmit={event => { event.preventDefault(); add() }}>
        <label className="add-path">
          Folder
          <input value={typed} onChange={event => type(event.target.value)} placeholder="~/code/my-app"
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

function AfterAdding({ added, repo, action }: {
  added: Added
  repo: Repo | undefined
  action: Action
}) {
  const [did, setDid] = useState<SetUp | null>(null)
  const { act, doing, pending, shown } = action
  const name = repo?.name ?? added.slug

  return (
    <div className="add-result">
      <p role="status">{name} is in the list.</p>
      {added.warnings.map(warning => <p key={warning} className="add-warning">{warning}</p>)}
      <PortsChanged change={added.ports_changed} />
      {repo?.state === 'not_set_up' && did === null && (
        <>
          <p>It needs setting up before it can start.</p>
          <button type="button" className="button" disabled={pending} aria-label={`Set up ${name}`}
            onClick={() => act({
              doing: 'Setting up…', call: () => api.setUpRepo(added.slug), onDone: setDid,
            })}>
            {doing ?? 'Set up'}
          </button>
        </>
      )}
      {shown}
      <PortsChanged change={did?.ports_changed} />
      {did && <SetUpActions actions={did.actions} />}
    </div>
  )
}
