import { useEffect, useRef } from 'react'
import { NoAnswerError, removeFile, uploadFile } from './chatApi'
import type { SentFile } from './chatApi'
import { MOST_FILES } from './chatDraft'
import type { Draft, DraftFile } from './chatDraft'
import { LockedError } from './terminalLock'

const MOST_BYTES = 50 * 1024 * 1024  // as in the server's `agentchat/attachments.py`
/** A browser has only a few connections to one server, and the rest of the page needs some. */
const AT_ONCE = 2
const LOCKED = 'The lock cut it off.'

/** The files for one chat's next message. What becomes of them is in its draft. */
export interface ChatUploads {
  /** Has the owner choose some. */
  pick: () => void
  /** `note`: what else to say of them. */
  attach: (files: File[], note?: string) => void
  again: (file: DraftFile) => void
  /** Whether that is possible: this page has what is in it. */
  known: (file: DraftFile) => boolean
  remove: (file: DraftFile) => void
  /** The server does not have those with these ids any more. */
  lost: (ids: string[]) => void
}

interface Job { chatId: string; key: string; file: File; stop: AbortController }

/** Uploads files, whether or not the view of their chat is there: a lock or another tab takes that away. It keeps the
 * files themselves until their chat is gone from this page, so that one can be uploaded again. */
export function useUploads({ unlocked, draftOf, onDraft, onPick }: {
  unlocked: boolean
  draftOf: (chatId: string) => Draft
  onDraft: (chatId: string, change: (draft: Draft) => Draft) => void
  onPick: (chatId: string) => void
}) {
  const kept = useRef(new Map<string, { chatId: string; file: File }>())  // by a draft file's key, and by the server's id
  const waiting = useRef<Job[]>([])
  const running = useRef(new Set<Job>())
  const locked = useRef(!unlocked)
  locked.current = !unlocked

  const change = (chatId: string, which: (file: DraftFile) => boolean, how: Partial<DraftFile>) => {
    onDraft(chatId, now => ({ ...now, files: now.files.map(file => (which(file) ? { ...file, ...how } : file)) }))
  }
  const failed = (job: Job, problem: string) => change(job.chatId, file => file.key === job.key, { state: 'failed', problem })

  const run = async (job: Job) => {
    const { chatId, key, file, stop } = job
    let shown = 0
    try {
      const sent = await uploadFile(chatId, file, bytes => {
        const percent = file.size === 0 ? 100 : Math.min(100, Math.floor(bytes / file.size * 100))
        if (percent === shown || stop.signal.aborted) return
        shown = percent
        change(chatId, each => each.key === key, { percent })
      }, stop.signal)
      if (stop.signal.aborted) {  // it was there just before it was stopped
        void removeFile(chatId, sent.id).catch(() => {})
        return
      }
      kept.current.set(sent.id, { chatId, file })
      change(chatId, each => each.key === key, { ...sent, state: 'here', problem: null })
    } catch (e) {
      if (stop.signal.aborted) return  // whoever stopped it has said so
      failed(job, e instanceof LockedError ? LOCKED : e instanceof NoAnswerError ? 'The connection broke off.'
        : e instanceof Error ? e.message : 'That did not work.')
    } finally {
      running.current.delete(job)
      goOn()
    }
  }
  const goOn = () => {
    while (running.current.size < AT_ONCE && waiting.current.length > 0) {
      const job = waiting.current.shift()!
      running.current.add(job)
      void run(job)
    }
  }
  const begin = (chatId: string, key: string, file: File) => {
    const job = { chatId, key, file, stop: new AbortController() }
    kept.current.set(key, { chatId, file })
    if (file.size > MOST_BYTES) {
      failed(job, tooLarge())
    } else if (locked.current) {
      failed(job, LOCKED)
    } else {
      change(chatId, each => each.key === key, { state: 'arriving', percent: 0, problem: null, id: null })
      waiting.current.push(job)
    }
  }
  /** Ends the uploads that `which` names. */
  const stop = (which: (job: Job) => boolean): Job[] => {
    const all = [...running.current, ...waiting.current].filter(which)
    waiting.current = waiting.current.filter(job => !all.includes(job))
    for (const job of all) {
      job.stop.abort()
      running.current.delete(job)
    }
    return all
  }

  const add = (chatId: string, files: File[], note?: string) => {
    const room = Math.max(0, MOST_FILES - draftOf(chatId).files.length)
    const left = files.length - room
    const notes = [note, left > 0 ? `A message can have at most ${MOST_FILES} files. ${left} ${left === 1 ? 'was' : 'were'} left out.` : '']
    const taken = files.slice(0, room).map(file => ({ file, draft: fresh(file.name, file.size) }))
    onDraft(chatId, now => ({
      ...now, files: [...now.files, ...taken.map(each => each.draft)], filesNote: notes.filter(Boolean).join(' ') || undefined,
    }))
    for (const { file, draft } of taken) begin(chatId, draft.key, file)
    goOn()
  }
  const of = (chatId: string): ChatUploads => {
    const its = (file: DraftFile) => kept.current.get(file.key) ?? kept.current.get(file.id ?? '')
    return {
      pick: () => onPick(chatId),
      attach: (files, note) => add(chatId, files, note),
      known: file => {
        const one = its(file)
        return one !== undefined && one.file.size <= MOST_BYTES
      },
      again: file => {
        const one = its(file)
        if (one) begin(chatId, file.key, one.file)
        goOn()
      },
      remove: file => {
        stop(job => job.key === file.key)
        // Best effort: one that stays goes after a day.
        if (file.id) void removeFile(chatId, file.id).catch(() => {})
        kept.current.delete(file.key)
        if (file.id) kept.current.delete(file.id)
        onDraft(chatId, now => ({ ...now, files: now.files.filter(each => each.key !== file.key), filesNote: undefined }))
        goOn()
      },
      lost: ids => change(chatId, file => file.id !== null && ids.includes(file.id),
        { state: 'failed', problem: 'It is not on the computer any more.' }),
    }
  }

  /** The chat is gone from this page. */
  const drop = (chatId: string) => {
    stop(job => job.chatId === chatId)
    for (const [key, each] of kept.current) if (each.chatId === chatId) kept.current.delete(key)
    goOn()
  }
  /** The files of an ended chat, for the one that goes on in its place, which can send only what was uploaded to it. */
  const move = (from: string, to: string, waited: SentFile[], drafted: DraftFile[]) => {
    const files = [...waited.map(file => ({ ...fresh(file.name, file.size), id: file.id })), ...drafted]
    const found = files.map(file => {
      const draft: DraftFile = { ...fresh(file.name, file.size), state: 'failed', problem: file.problem }
      return { draft, file: (kept.current.get(file.key) ?? kept.current.get(file.id ?? ''))?.file }
    })
    drop(from)
    onDraft(to, now => ({ ...now, files: [...now.files, ...found.map(({ draft, file }) => (
      file ? draft : { ...draft, problem: 'Only the chat that has ended has it. Attach it again.' }))] }))
    for (const { draft, file } of found) if (file) begin(to, draft.key, file)
    goOn()
  }

  const onLock = useRef(() => {})
  onLock.current = () => { for (const job of stop(() => true)) failed(job, LOCKED) }
  useEffect(() => { if (!unlocked) onLock.current() }, [unlocked])
  const onLeave = useRef(() => {})
  onLeave.current = () => { stop(() => true) }
  useEffect(() => () => onLeave.current(), [])

  return { of, drop, move }
}

const tooLarge = () => `A file can have at most ${MOST_BYTES / 1024 / 1024} MB.`

let count = 0
function fresh(name: string, size: number): DraftFile {
  count += 1
  return { key: `new_${count}`, id: null, name, size, state: 'arriving', percent: 0, problem: null }
}
