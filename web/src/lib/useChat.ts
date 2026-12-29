import { useCallback, useEffect, useRef, useState } from 'react'
import { chatTicket, earlier, GoneError, openChatSocket } from './chatApi'
import type { ChatFrame } from './chatApi'
import { addEarlier, EMPTY_VIEW, oldest, reduce } from './chatState'
import type { ChatViewState } from './chatState'
import { lock, LOCKED_CLOSE_CODE, LockedError } from './terminalLock'

const RETRY_SECONDS = [1, 2, 5]

/** Follows one chat over a socket, and comes back when that drops.
 *
 * `gone`: the server has no such chat any more; the view keeps what was said.
 * When the device is locked it stops: the owner of this hook goes away with
 * the unlock and is made anew after the next one. `views` outlives it: there
 * it leaves what it shows, and begins with what it finds there. */
export function useChat(id: string, views: Map<string, ChatViewState>) {
  const [view, setView] = useState<ChatViewState>(views.get(id) ?? EMPTY_VIEW)
  const [connected, setConnected] = useState(false)
  const [gone, setGone] = useState(false)
  const latest = useRef(view)
  latest.current = view

  useEffect(() => {
    setView(views.get(id) ?? EMPTY_VIEW)
    setGone(false)
    let left = false
    let tries = 0
    let timer: ReturnType<typeof setTimeout> | undefined
    let socket: WebSocket | null = null

    const again = () => {
      const seconds = RETRY_SECONDS[Math.min(tries, RETRY_SECONDS.length - 1)]
      tries += 1
      timer = setTimeout(() => void connect(), seconds * 1000)
    }
    const connect = async () => {
      let ticket: string
      try {
        ticket = await chatTicket(id)
      } catch (error) {
        if (left || error instanceof LockedError) return
        if (error instanceof GoneError) setGone(true)
        else again()
        return
      }
      if (left) return
      socket = openChatSocket(ticket)
      socket.onmessage = event => {
        if (left) return
        const frame = JSON.parse(event.data) as ChatFrame
        // Not once it is shown: the lock can fall before that.
        views.set(id, reduce(views.get(id) ?? EMPTY_VIEW, frame))
        setView(views.get(id)!)
        if (frame.f !== 'snapshot') return
        tries = 0
        setConnected(true)
      }
      // An error is always followed by a close.
      socket.onclose = event => {
        if (left) return
        setConnected(false)
        if (event.code === LOCKED_CLOSE_CODE) lock()
        else again()
      }
    }
    void connect()
    return () => {
      left = true
      clearTimeout(timer)
      socket?.close()
      setConnected(false)
    }
  }, [id, views])

  /** Fetches the page before what is shown. Gives the function that shows
   * it, for the caller to hold the scroll position meanwhile. */
  const loadEarlier = useCallback(async () => {
    const before = oldest(latest.current)
    if (before === null) return () => {}
    const page = await earlier(id, before)
    return () => {
      views.set(id, addEarlier(views.get(id) ?? EMPTY_VIEW, before, page))
      setView(views.get(id)!)
    }
  }, [id, views])

  return { view, connected, gone, loadEarlier }
}
