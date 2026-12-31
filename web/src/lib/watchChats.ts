import { listChats } from './chatApi'
import type { ChatAgent, ChatRow } from './chatApi'

/** How often to look for chats that another window started. */
const LIST_MS = 5000

/** Reads the list of an agent's chats now and every few seconds. The next read waits for
 * the one before, however long that takes. Returns the function to stop. */
export function watchChats(
  agent: ChatAgent['id'], onChats: (chats: ChatRow[]) => void, onError: (error: unknown) => void = () => {},
): () => void {
  let left = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const read = async () => {
    try {
      const chats = await listChats(agent)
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
