import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import type { ChatAgent, ChatState } from '../../lib/chatApi'
import { watchChats } from '../../lib/watchChats'
import type { Config } from '../../types'
import type { DockItem } from '../Dock'
import { ChatMenu } from './ChatMenu'
import { ChatPanel } from './ChatPanel'

/** One agent's chip in the dock, with its menu, and its window. `mounted`: the window has been open. */
export function useChatWindow(agent: ChatAgent, { config, mounted, openWindow, showTerminal }: {
  config: Config | null
  mounted: boolean
  openWindow: () => void
  showTerminal: (terminalId: string) => void
}): { on: boolean; chip: Omit<DockItem, 'title'>; toggleMenu: () => void; panel: ReactNode } {
  const { id } = agent
  const listed = config?.chat_agents?.includes(id) === true
  // While the agent's program is updated it is not found for a moment. That must not
  // take an open window away, with the drafts in it.
  const [wasListed, setWasListed] = useState(false)
  if (listed && !wasListed) setWasListed(true)
  const isTester = config?.role === 'tester' || config?.role === 'probe'
  const on = listed || (wasListed && config?.terminal === true && !isTester && mounted)

  // The window reads the list of chats itself once it has been open.
  const [asks, setAsks] = useState(false)
  const unseen = on && !mounted
  useEffect(() => {
    if (unseen) return watchChats(id, chats => setAsks(chats.some(chat => chat.status === 'asking')))
  }, [unseen, id])

  const [menuOpen, setMenuOpen] = useState(false)
  const [started, setStarted] = useState<ChatState | null>(null)
  const forgetStarted = useCallback(() => setStarted(null), [])

  return {
    on,
    toggleMenu: () => setMenuOpen(open => !open),
    chip: {
      id, waiting: asks, menuOpen,
      menu: (
        <ChatMenu
          agent={agent} open={menuOpen} onOpenChange={setMenuOpen} terminalLock={config?.terminal_lock}
          onChat={chat => { setStarted(chat); openWindow() }} onTerminal={showTerminal} onWindow={openWindow}
        />
      ),
    },
    panel: (
      <ChatPanel
        agent={agent} terminalLock={config?.terminal_lock} voice={config?.voice === true} onAsking={setAsks}
        started={started} onShown={forgetStarted} onTerminal={showTerminal}
      />
    ),
  }
}
