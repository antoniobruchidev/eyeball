import { listChats } from './chatApi'
import type { ChatRow } from './chatApi'

/** How often to look for chats that another window started. */
const LIST_MS = 5000

/** Reads the list of chats now and every few seconds. The next read waits for
 * the one before, however long that takes. Returns the function to stop. */
export function watchChats(onChats: (chats: ChatRow[]) => void, onError: (error: unknown) => void = () => {}): () => void {
  let left = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const read = async () => {
    try {
      const chats = await listChats()
      if (left) return
      onChats(chats)
    } catch (error) {
      if (left) return
      onError(error)
    }
    timer = setTimeout(() => void read(), LIST_MS)
  }
  void read()
  return () => {
    left = true
    clearTimeout(timer)
  }
}
