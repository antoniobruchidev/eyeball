import { useEffect, useRef, useState } from 'react'
import { speak } from './chatApi'
import { LockedError } from './terminalLock'

/** What becomes of one chat's recordings, whether or not its view is there. */
export interface Speech {
  /** From the start of a recording until its words are in the draft, or are known to be lost. */
  busy: boolean
  /** Why the last recording brought no words, if nothing else could say so. */
  lost: string | null
  /** Each true is followed by one false. */
  onBusy: (busy: boolean) => void
  /** A clip that was refused because the device is locked. */
  onKeep: (clip: Blob) => void
  onLost: (why: string) => void
}

/** Holds what a lock or the end of a chat would take away with the chat's view: which recordings are on their way, and
 * the clips that wait for an unlock, whose words it then fetches. */
export function useSpeech(unlocked: boolean, onWords: (chatId: string, words: string) => void) {
  const [running, setRunning] = useState<Record<string, number>>({})
  const [kept, setKept] = useState<{ chatId: string; clip: Blob }[]>([])
  const [lost, setLost] = useState<Record<string, string | null>>({})
  const sent = useRef(new Set<Blob>())
  const wordsRef = useRef(onWords)
  wordsRef.current = onWords

  useEffect(() => {
    if (!unlocked) return
    const fetchWords = async (chatId: string, clip: Blob) => {
      try {
        const words = (await speak(chatId, clip)).trim()
        if (words) wordsRef.current(chatId, words)
        else setLost(all => ({ ...all, [chatId]: 'nothing heard' }))
      } catch (e) {
        if (e instanceof LockedError) {  // again, so it waits for the next unlock
          sent.current.delete(clip)
          return
        }
        setLost(all => ({ ...all, [chatId]: e instanceof Error ? e.message : 'voice input failed' }))
      }
      setKept(all => all.filter(each => each.clip !== clip))
    }
    for (const { chatId, clip } of kept) {
      if (sent.current.has(clip)) continue
      sent.current.add(clip)
      void fetchWords(chatId, clip)
    }
  }, [unlocked, kept])

  const of = (chatId: string): Speech => ({
    busy: (running[chatId] ?? 0) > 0 || kept.some(each => each.chatId === chatId),
    lost: lost[chatId] ?? null,
    onBusy: busy => {
      setRunning(all => ({ ...all, [chatId]: (all[chatId] ?? 0) + (busy ? 1 : -1) }))
      if (busy) setLost(all => ({ ...all, [chatId]: null }))
    },
    onKeep: clip => setKept(all => [...all, { chatId, clip }]),
    onLost: why => setLost(all => ({ ...all, [chatId]: why })),
  })
  return { of, waits: !unlocked && kept.length > 0 }
}
