import { useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { AllReposLink } from './components/AllReposLink'
import { isRefusal } from './lib/access'
import { BaseUrlField } from './components/BaseUrlField'
import { ConnectPhone } from './components/ConnectPhone'
import type { PhoneLinkInfo } from './components/ConnectPhone'
import type { PairAllInfo } from './lib/phoneLink'
import { DevicePrompts } from './components/DevicePrompts'
import { DevicesPanel } from './components/DevicesPanel'
import { RoomPanel } from './components/RoomPanel'
import { CheckPane } from './components/CheckPane'
import { FilesPanel } from './components/FilesPanel'
import { FileViewer } from './components/FileViewer'
import { Dock } from './components/Dock'
import type { DockItem } from './components/Dock'
import { FlashToast } from './components/FlashToast'
import { FloatingWindow } from './components/FloatingWindow'
import { HeaderDocs } from './components/HeaderDocs'
import { Attribution } from './components/Attribution'
import { PreviewPane } from './components/PreviewPane'
import { QueueRail } from './components/QueueRail'
import { BuzzSwitch } from './components/BuzzSwitch'
import { RolesField } from './components/RolesField'
import { ServiceLogWindow } from './components/ServiceLogWindow'
import { ServicesStrip } from './components/ServicesStrip'
import { ChatMenu } from './components/chat/ChatMenu'
import { ChatPanel } from './components/chat/ChatPanel'
import { TerminalPanel } from './components/TerminalPanel'
import { useGatedAction } from './components/useGatedAction'
import { useHandoffWatch } from './lib/useHandoffWatch'
import type { VerdictPanelHandle } from './components/VerdictPanel'
import * as api from './lib/api'
import { isEdited } from './lib/config'
import { newReturns, waiting } from './lib/devices'
import type { Flash, FlashKind } from './lib/flash'
import { isTypingTarget } from './lib/hotkeys'
import { dockBadges, frameSrc, hasPreview, latestVersion, nextSelection } from './lib/queue'
import { displayOrder, nextAfterVerdict } from './lib/pages'
import { byRoutes } from './lib/groups'
import type { Declaration } from './lib/groups'
import { activeRoutes, loadRoutes, saveRoutes } from './lib/queuePrefs'
import { countsOf, keepOrFirst } from './lib/roles'
import { useWindowLayout } from './lib/useWindowLayout'
import { useFileSends } from './lib/useFileSends'
import { watchChats } from './lib/watchChats'
import type { ChatState } from './lib/chatApi'
import {
  PANEL_TITLES, clampRect, contentScale, isLogId, isPanel, isViewId, logId, logName, viewId, viewTarget,
  zIndexOf,
} from './lib/windows'
import type { PanelId, Rect, WindowId } from './lib/windows'
import { applyNoteIntent, filesAllowed, visiblePanels } from './lib/workspace'
import type { NoteIntent } from './lib/workspace'
import { fromServer } from './lib/services'
import { installHiddenLock } from './lib/terminalLock'
import type { Config, Counts, DeviceList, DeviceReturn, ScreenerInfo, Service, Task } from './types'
import './styles.css'

const NO_DECL: Declaration = { tiers: [], roles: [], duties: {} }

/** What the repo declared, from the config; older servers send none of it. */
function declarationOf(config: Config | null): Declaration {
  return {
    tiers: config?.tiers ?? [],
    roles: config?.roles ?? [],
    duties: config?.duties ?? {},
  }
}

const ALL_ACTIVE = 'pending,failed,passed,screened'

export default function App() {
  const [tasks, setTasks] = useState<Task[]>([])
  const [counts, setCounts] = useState<Counts>({
    pending: 0, passed: 0, failed: 0, archived: 0, screened: 0,
  })
  const [config, setConfig] = useState<Config | null>(null)
  // What the field holds and what we believe the server holds. Refs rather
  // than state because nothing renders from them, and because they must be
  // readable from an async continuation. State read
  // inside a `.then` is whatever the closure captured when it was made,
  // which is exactly the wrong question here: "has the human typed since I
  // asked?" can only be answered by looking at now. Without this, a GET or
  // a PUT resolving mid-word replaces the field under the cursor and marks
  // the lost edit as saved — the same silent class as the bug this fixes.
  // The field is compared against the saved value rather than against
  // itself, so a blur that changed nothing writes nothing — see `isEdited`.
  const baseUrlRef = useRef('')
  const savedRef = useRef('')

  const adoptServerConfig = useCallback((fresh: Config) => {
    setConfig(fresh)
    baseUrlRef.current = fresh.base_url
    savedRef.current = fresh.base_url
  }, [])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null)
  const [flash, setFlash] = useState<Flash | null>(null)
  const flashSeq = useRef(0)
  // null until fetched, and again when the server has no remote access (404).
  const [deviceList, setDeviceList] = useState<DeviceList | null>(null)
  const seenReturns = useRef<DeviceReturn[] | null>(null)
  const refreshDevicesRef = useRef<() => void>(() => {})
  const sendsRef = useRef<() => void>(() => {})
  const terminalsRef = useRef<() => void>(() => {})
  // The Room window refetches when `roomTick` moves; the dock badge is `roomUnread`.
  const [roomTick, setRoomTick] = useState(0)
  const [roomUnread, setRoomUnread] = useState(0)
  const refreshUnread = useCallback(() => {
    api.fetchRoomUnread().then(r => setRoomUnread(r.unread), () => {})
  }, [])
  const refreshUnreadRef = useRef(refreshUnread)
  refreshUnreadRef.current = refreshUnread
  const [services, setServices] = useState<Service[]>([])
  const [servicesError, setServicesError] = useState<string | null>(null)
  const [screener, setScreener] = useState<ScreenerInfo | null>(null)
  // The route chips the human turned on. What is stored is the choice;
  // `routes` below is what is in effect, so a chip whose route has gone
  // falls back to All without forgetting it.
  const [routePick, setRoutePick] = useState<Set<string>>(loadRoutes)
  // Read by `refresh`, which is created once and must see the current view.
  const viewRef = useRef<{ routes: Set<string>; decl: Declaration }>({ routes: new Set(), decl: NO_DECL })
  const shownRef = useRef<Task[]>([])

  const refreshScreener = useCallback(
    () => api.fetchScreener().then(setScreener).catch(() => {}),
    [],
  )

  const refreshServices = useCallback(async () => {
    try {
      const body = await api.fetchServices()
      setServices(body.services.map(fromServer))
      setServicesError(body.error)
    } catch {
      // A dashboard that cannot reach its own API has a louder problem,
      // already shown by the task refresh. Do not stack a second banner.
      setServicesError(null)
    }
  }, [])

  // A version choice belongs to the task it was made on.
  useEffect(() => { setSelectedVersion(null) }, [selectedId])
  // A remote dashboard locks the terminal again after being hidden a while.
  useEffect(() => installHiddenLock(), [])

  // Set just before the refresh that follows a verdict or an archive: that
  // task is done with, so the queue should move on to the next pending one.
  // Any other refresh (the SSE tick, an agent filing a task) must leave the
  // selection exactly where it is — including on a passed task the human
  // deliberately opened from the Verified zone. Deciding by status alone
  // cannot tell those two apart, because a passed task is still in the list.
  const advancing = useRef(false)

  const refresh = useCallback(async () => {
    try {
      const body = await api.fetchTasks(ALL_ACTIVE)
      setTasks(body.tasks)
      setCounts(body.counts)
      setError(null)
      // Read and clear the flag out here, never inside the updater. React
      // may invoke a state updater more than once for a single update —
      // StrictMode does it deliberately — so an updater that cleared the ref
      // itself would clear it on the first pass and fall straight through on
      // the second, silently restoring the bug with every test still green.
      const advance = advancing.current
      advancing.current = false
      const { routes: r, decl: d } = viewRef.current
      const view = byRoutes(body.tasks, activeRoutes(body.tasks, r))
      setSelectedId(current => advance
        ? nextAfterVerdict(view, current, d)
        : nextSelection(view, current, false))
    } catch (e) {
      // The refresh never reached the updater, so the pending advance would
      // otherwise sit armed and fire on the next unrelated SSE tick, moving
      // the selection off whatever the human is reading.
      advancing.current = false
      setError(e instanceof Error ? e.message : 'failed to load tasks')
    }
  }, [])

  useEffect(() => {
    refresh()
    refreshServices()
    refreshScreener()
    refreshUnreadRef.current()
    api.getConfig()
      .then(adoptServerConfig)
      .catch(e => setError(e instanceof Error ? e.message : 'failed to load config'))
    return api.subscribe({
      tasks: refresh,
      services: refreshServices,
      screener: () => { refresh(); refreshScreener() },
      devices: () => refreshDevicesRef.current(),
      room: () => { setRoomTick(t => t + 1); refreshUnreadRef.current() },
      sends: () => sendsRef.current(),
      terminals: () => terminalsRef.current(),
    })
  }, [refresh, refreshServices, refreshScreener, adoptServerConfig])

  const selected = tasks.find(t => t.id === selectedId) ?? null

  const decl = declarationOf(config)
  const routes = activeRoutes(tasks, routePick)
  const shown = byRoutes(tasks, routes)
  const shownCounts = routes.size === 0 ? counts : countsOf(shown, counts)
  useEffect(() => {
    viewRef.current = { routes: routePick, decl }
    shownRef.current = shown
  })
  // A chip change can hide the check on screen; move to one the list shows,
  // so `p` never passes a check the human cannot see in the queue.
  const routeKey = [...routes].join('\n')
  useEffect(() => {
    setSelectedId(current => keepOrFirst(shownRef.current, current))
  }, [routeKey])
  const chooseRoutes = useCallback((next: Set<string>) => {
    setRoutePick(next)
    saveRoutes(next)
  }, [])

  const saveRoles = useCallback(async (roles: string[]): Promise<boolean> => {
    try {
      const merged = await api.putConfig({ roles })
      setError(null)
      // Only the roles: adopting the whole PUT reply would also reset the
      // base URL field under someone typing in it.
      setConfig(current => current ? { ...current, roles: merged.roles ?? [] } : current)
      return true
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed to save roles')
      return false
    }
  }, [])

  const saveBaseUrl = useCallback(async () => {
    if (!config) return
    // The fix for the clobber, placed at the request rather than at the
    // blur: `onBlur` fires on focus loss whether or not anyone typed, so a
    // stale tab used to write its old value back over a newer one simply
    // for being clicked into and out of. Guarding here means no caller can
    // reintroduce that by wiring the event differently.
    const sent = config.base_url
    if (!isEdited(sent, savedRef.current)) return
    try {
      // Adopt what comes back rather than what we sent: the server strips a
      // trailing slash, so a field left holding the un-stripped text would
      // read as edited forever and re-write itself on every blur.
      const merged = await api.putConfig({ base_url: sent })
      setError(null)
      if (baseUrlRef.current === sent) {
        // Only the base URL: the reply holds what the file does, so adopting
        // it whole would lose what only a GET reports (the terminal, the
        // manager's port).
        baseUrlRef.current = savedRef.current = merged.base_url
        setConfig(current => current ? { ...current, base_url: merged.base_url } : current)
      } else {
        // Someone kept typing while the request was in flight. The server
        // does hold `merged` now, so record that — but putting it on screen
        // would throw away what they typed and call the loss a save.
        savedRef.current = merged.base_url
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'failed to save base URL')
    }
  }, [config])

  // A tab left open goes stale: nothing pushes config changes, and the SSE
  // stream deliberately carries only tasks and services. Re-read on focus so
  // returning to an old tab shows what is actually configured — but never
  // over an edit someone is halfway through.
  // While a save is failing the field stays edited, so this refresh stays
  // out of the way until the human reverts the text or a save succeeds —
  // deliberate: their unsaved text is worth more than a fresher read.
  useEffect(() => {
    function refreshConfig() {
      if (isEdited(baseUrlRef.current, savedRef.current)) return
      api.getConfig()
        .then(fresh => {
          // Asked again on arrival. The check above answered at request
          // time, and a GET resolving mid-word would otherwise replace what
          // someone is typing and mark the loss as saved.
          if (isEdited(baseUrlRef.current, savedRef.current)) return
          adoptServerConfig(fresh)
        })
        // A transient failure must leave the field alone rather than blank
        // it; the value on screen is still the best thing we know.
        .catch(() => {})
    }
    window.addEventListener('focus', refreshConfig)
    return () => window.removeEventListener('focus', refreshConfig)
    // Refs, so this attaches once instead of on every keystroke.
  }, [adoptServerConfig])

  const announce = useCallback((kind: FlashKind, title: string) => {
    flashSeq.current += 1
    setFlash({ id: flashSeq.current, kind, title })
  }, [])

  const refreshDevices = useCallback(() => {
    api.listDevices().then(
      fresh => {
        setDeviceList(fresh)
        if (!fresh) return
        // The first fetch only records what is already there: a page load
        // must not announce a return that happened before it.
        const prev = seenReturns.current
        seenReturns.current = fresh.returns
        if (!prev) return
        const latest = newReturns(prev, fresh.returns).at(-1)
        if (latest) announce('info', `${latest.name} connected (${latest.kind})`)
      },
      // A transient failure keeps what is on screen; the next event retries.
      () => {},
    )
  }, [announce])
  refreshDevicesRef.current = refreshDevices

  // Keyed on the id rather than on the object so a second verdict restarts
  // the clock instead of inheriting the remains of the first one's.
  useEffect(() => {
    if (!flash) return
    const timer = setTimeout(() => setFlash(null), 2800)
    return () => clearTimeout(timer)
  }, [flash])

  const noteRef = useRef<HTMLTextAreaElement>(null)
  const verdictPanelRef = useRef<VerdictPanelHandle>(null)

  const canvasRef = useRef<HTMLDivElement>(null)
  const windows = useWindowLayout(canvasRef)
  const openWindow = windows.open
  const queueOpen = windows.layout.open.includes('queue')

  // `f` acts on the note, which does not exist while the Queue window is
  // docked. Open it, then act once it has mounted —
  // this effect runs after the commit that mounts it, so the refs are set.
  const [noteIntent, setNoteIntent] = useState<NoteIntent | null>(null)
  useEffect(() => {
    if (!noteIntent || !queueOpen) return
    applyNoteIntent(noteIntent, {
      focus: () => noteRef.current?.focus(),
      adopt: text => verdictPanelRef.current?.adoptNote(text),
    })
    setNoteIntent(null)
  }, [noteIntent, queueOpen])

  const pending = shown.filter(t => t.status === 'pending')

  // The version on screen — the same value the frame is showing — so a
  // verdict pins what the human actually looked at rather than whatever
  // happens to be newest by the time the request lands.
  const displayedVersion = selected
    ? selectedVersion ?? latestVersion(selected)
    : null

  const handleVerdict = useCallback(
    async (verdict: 'pass' | 'fail', note?: string) => {
      if (selectedId === null) return
      const title = selected?.title ?? 'task'
      await api.setVerdict(selectedId, verdict, note, displayedVersion)
      // After the request, never before: a verdict the server rejected is
      // one the panel reports as an error, and two contradictory answers to
      // one click is worse feedback than none.
      announce(verdict, title)
      advancing.current = true
      await refresh()
    },
    [selectedId, selected, displayedVersion, refresh, announce],
  )

  const handleArchive = useCallback(
    async (reason: string) => {
      if (selectedId === null) return
      const title = selected?.title ?? 'task'
      await api.archive(selectedId, reason)
      announce('archive', title)
      advancing.current = true
      await refresh()
    },
    [selectedId, selected, refresh, announce],
  )

  const handleScreen = useCallback(
    async (ids: number[]) => {
      try {
        await api.startScreenings(ids)
        await refreshScreener()
      } catch (e) {
        setError(e instanceof Error ? e.message : 'could not start screening')
      }
    },
    [refreshScreener],
  )

  // A preview is judged in the Preview window, so picking one brings it out
  // of the dock. A page check opens in a real tab from the pane instead.
  const selectTask = useCallback((id: number) => {
    setSelectedId(id)
    const task = tasks.find(t => t.id === id)
    if (task && hasPreview(task)) openWindow('preview')
  }, [tasks, openWindow])

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (isTypingTarget(event.target)) return

      const order = displayOrder(shown, decl)
      const index = selectedId === null ? -1 : order.indexOf(selectedId)

      if (event.key === 'j' && index < order.length - 1) {
        selectTask(order[index + 1])
        openWindow('queue')
      } else if (event.key === 'k' && index > 0) {
        selectTask(order[index - 1])
        openWindow('queue')
      } else if (event.key === 'p') {
        // Through the panel when it is mounted, so the drafted note goes
        // with the pass; the panel reports its own errors.
        if (verdictPanelRef.current) verdictPanelRef.current.pass()
        else handleVerdict('pass').catch(e => {
          setError(e instanceof Error ? e.message : 'could not record verdict')
        })
      } else if (event.key === 'f') {
        event.preventDefault()
        openWindow('queue')
        setNoteIntent({ kind: 'focus' })
      } else if (event.key === 'o' && selected && config) {
        // Same URL the frame and Open ↗ use, including the selected
        // version. Rebuilding base_url + path here opened
        // "/(hosted preview)" — the literal label a hosted-preview task
        // carries as its path — which is a 404 on the dev server.
        window.open(
          frameSrc(selected, config, window.location.hostname, selectedVersion, window.location.protocol),
          '_blank',
        )
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [tasks, shown, decl, selectedId, selected, selectedVersion, config, handleVerdict, openWindow, selectTask])

  const badges = dockBadges(shown)
  const selectedHasPreview = selected !== null && hasPreview(selected)
  const terminalOn = config?.terminal === true
  const claudeListed = config?.chat_agents?.includes('claude') === true
  // While Claude Code is updated it is not found for a moment. That must not
  // take an open window away, with the drafts in it.
  const [claudeWasListed, setClaudeWasListed] = useState(false)
  if (claudeListed && !claudeWasListed) setClaudeWasListed(true)
  const isTester = config?.role === 'tester' || config?.role === 'probe'
  const claudeOn = claudeListed
    || (claudeWasListed && terminalOn && !isTester && windows.mounted.includes('claude'))
  // The Claude window reads the list of chats itself once it has been open.
  const [claudeAsks, setClaudeAsks] = useState(false)
  const claudeUnseen = claudeOn && !windows.mounted.includes('claude')
  useEffect(() => {
    if (claudeUnseen) return watchChats(chats => setClaudeAsks(chats.some(chat => chat.status === 'asking')))
  }, [claudeUnseen])
  // The Claude chip's menu, and what it asked the two windows to show.
  const [claudeMenu, setClaudeMenu] = useState(false)
  const [startedChat, setStartedChat] = useState<ChatState | null>(null)
  const [wantedTerminal, setWantedTerminal] = useState<string | null>(null)
  const showTerminal = (id: string) => { setWantedTerminal(id); openWindow('terminal') }
  const forgetStartedChat = useCallback(() => setStartedChat(null), [])
  const forgetWantedTerminal = useCallback(() => setWantedTerminal(null), [])
  // A handoff tab Claude opened must be seen without anyone going looking.
  const { tick: terminalTick, onEvent: onTerminalsEvent } = useHandoffWatch(terminalOn, () => openWindow('terminal'))
  terminalsRef.current = onTerminalsEvent
  const [phone, setPhone] = useState<{ link: PhoneLinkInfo | null; error: string | null; all?: PairAllInfo | null } | null>(null)
  const { run: runPhone, prompt: phonePrompt, reset: resetPhone } = useGatedAction(refreshDevices)
  const openPhone = () => {
    setPhone({ link: null, error: null })
    runPhone(
      () => api.phoneLink(),
      link => {
        setPhone({ link, error: null })
        api.getPhoneLinkAll().then(all => setPhone(p => (p && p.link === link ? { ...p, all } : p)))
      },
      (e: unknown) => setPhone({ link: null, error: e instanceof Error ? e.message : String(e) }),
    )
  }
  // Both restricted tokens get the same reduced dashboard; only the owner
  // sees host controls. Probe visibility is decided by the server.
  // Device approval is the owner's alone; a tester never even asks.
  const configLoaded = config !== null
  useEffect(() => {
    if (configLoaded && !isTester) refreshDevices()
  }, [configLoaded, isTester, refreshDevices])
  const devicesOn = !isTester && deviceList !== null
  const filesOn = filesAllowed(config)
  // A directory Claude sent narrows the Files window to it.
  // ...and to the checkout it was sent from, cleared together with it.
  const [filesPrefix, setFilesPrefix] = useState<string | undefined>()
  const [filesCheckout, setFilesCheckout] = useState<string | undefined>()
  const clearFilesPrefix = useCallback(() => {
    setFilesPrefix(undefined)
    setFilesCheckout(undefined)
  }, [])
  const filesOpen = windows.layout.open.includes('files')
  useEffect(() => {
    if (!filesOpen) clearFilesPrefix()
  }, [filesOpen, clearFilesPrefix])
  sendsRef.current = useFileSends(filesOn, item => {
    if (!item.path) return
    if (item.is_dir) {
      setFilesPrefix(item.path)
      setFilesCheckout(item.checkout ?? undefined)
      openWindow('files')
    } else {
      openWindow(viewId(item.checkout, item.path))
    }
  })
  const ctx = {
    hasPreview: selectedHasPreview, terminal: terminalOn, devices: devicesOn, files: filesOn,
    claude: claudeOn,
  }
  const rendered = visiblePanels(windows.mounted, ctx)
  const openPanels = windows.layout.open.filter(isPanel)
  const shownPanels = visiblePanels(openPanels, ctx)
  // Only for services that still exist: a log detached before a service was
  // renamed or removed stays in the saved layout but draws nothing.
  const detached = windows.layout.open.filter(isLogId).map(logName)
  const logWindows = detached.filter(name => services.some(s => s.name === name))
  const viewWindows = filesOn ? windows.layout.open.filter(isViewId) : []

  const dockItems: DockItem[] = [
    { id: 'queue' as const, badge: badges.queue },
    {
      id: 'preview' as const, badge: badges.preview, disabled: !selectedHasPreview,
      hint: selectedHasPreview ? undefined : 'The selected task has no preview',
    },
    { id: 'services' as const },
    ...(terminalOn ? [{ id: 'terminal' as const }] : []),
    ...(claudeOn ? [{
      id: 'claude' as const, waiting: claudeAsks, menuOpen: claudeMenu,
      menu: (
        <ChatMenu
          open={claudeMenu} onOpenChange={setClaudeMenu} terminalLock={config?.terminal_lock}
          onChat={chat => { setStartedChat(chat); openWindow('claude') }}
          onTerminal={showTerminal}
          onWindow={() => openWindow('claude')}
        />
      ),
    }] : []),
    ...(devicesOn ? [{ id: 'devices' as const, badge: waiting(deviceList.devices).length }] : []),
    ...(filesOn ? [{ id: 'files' as const }] : []),
    // Owner and testers alike; the badge is a count, never a preview of text.
    ...(configLoaded ? [{ id: 'room' as const, badge: roomUnread }] : []),
  ].map(item => ({ title: PANEL_TITLES[item.id], ...item }))

  /** A dock chip: the Claude one opens its menu, the others their window. */
  const activateChip = (id: PanelId) => (id === 'claude' ? setClaudeMenu(open => !open) : openWindow(id))

  const nothingToEyeball = (
    <span>
      Nothing to eyeball.{' '}
      {pending.length === 0 && shownCounts.failed > 0
        ? `${shownCounts.failed} awaiting a fix from the agent.`
        : 'Queue is clear.'}
    </span>
  )

  function panelContent(id: PanelId, scale: number) {
    switch (id) {
      case 'files':
        return (
          <FilesPanel
            prefix={filesPrefix}
            checkout={filesCheckout}
            onClearPrefix={clearFilesPrefix}
            onOpen={(path, checkout) => openWindow(viewId(checkout, path))}
          />
        )
      case 'queue':
        return (
          <div className="queue-window">
            <QueueRail
              tasks={tasks} selectedId={selectedId}
              onSelect={selectTask} screener={isTester ? null : screener} onScreen={handleScreen}
              decl={decl} routes={routes} onRoutes={chooseRoutes}
              canShare={configLoaded && !isTester} onShared={refresh}
            />
            <CheckPane
              task={selected}
              showRole={decl.roles.length > 0}
              empty={pending.length > 0 ? 'Pick a check to verdict it.' : nothingToEyeball}
              src={selected && config
                ? frameSrc(selected, config, window.location.hostname, selectedVersion, window.location.protocol)
                : null}
              onVerdict={handleVerdict}
              onArchive={handleArchive}
              noteRef={noteRef}
              verdictRef={verdictPanelRef}
              canArchive={!isTester}
              canShare={configLoaded && !isTester} onShared={refresh}
              canSeeFiles={filesOn}
              onOpenFile={(path, checkout) => openWindow(viewId(checkout, path))}
            />
          </div>
        )
      case 'preview':
        return selected && config ? (
          <PreviewPane
            src={frameSrc(selected, config, window.location.hostname, selectedVersion, window.location.protocol)}
            task={selected}
            selectedVersion={displayedVersion}
            onSelectVersion={setSelectedVersion}
          />
        ) : null
      case 'services':
        return (
          <ServicesStrip
            services={services} error={servicesError} onChanged={refreshServices}
            detached={detached}
            onDetach={name => openWindow(logId(name))}
            onAttach={name => windows.close(logId(name))}
            readOnly={isTester}
          />
        )
      case 'devices':
        return deviceList ? (
          <DevicesPanel list={deviceList} onChanged={refreshDevices} onConnectPhone={openPhone} />
        ) : null
      case 'room':
        return (
          <RoomPanel
            isTester={isTester} active={windows.layout.open.includes('room')}
            tick={roomTick} onRead={refreshUnread}
          />
        )
      case 'claude':
        return (
          <ChatPanel
            terminalLock={config?.terminal_lock} voice={config?.voice === true} onAsking={setClaudeAsks}
            started={startedChat} onShown={forgetStartedChat} onTerminal={showTerminal}
          />
        )
      case 'terminal':
        return (
          <TerminalPanel
            fontSize={Math.round(13 * scale)} voice={config?.voice === true}
            voiceStatus={config?.voice_status} voiceHelp={config?.voice_help}
            voiceReason={config?.voice_reason}
            terminalLock={config?.terminal_lock}
            refreshTick={terminalTick}
            show={wantedTerminal} onShown={forgetWantedTerminal}
          />
        )
    }
  }

  // The page under review and xterm are never zoomed; see FloatingWindow.
  const zooms = (id: PanelId) => id !== 'preview' && id !== 'terminal'

  function floating(id: WindowId, stored: Rect, opts: {
    title: string; zoomed: boolean; hidden?: boolean; closeLabel?: string
    content: (scale: number) => ReactNode
  }) {
    // Clamped where it is drawn, never where it is stored: see
    // useWindowLayout for why a browser resize must not rewrite it.
    const rect = clampRect(stored, windows.canvas)
    const scale = contentScale(rect, id)
    return (
      <FloatingWindow
        key={id}
        title={opts.title}
        rect={rect}
        z={zIndexOf(windows.layout, id)}
        zoom={opts.zoomed ? scale : undefined}
        hidden={opts.hidden}
        bounds={windows.bounds}
        onFocus={() => windows.focus(id)}
        onClose={() => windows.close(id)}
        closeLabel={opts.closeLabel}
        onRect={r => windows.move(id, r)}
        onGesture={windows.setGesture}
      >
        {opts.content(scale)}
      </FloatingWindow>
    )
  }

  return (
    <div className="app">
      <header className="header">
        <h1>Eyeball</h1>
        <AllReposLink port={config?.manager_port} scheme={config?.manager_scheme} />
        {config && !isTester && (
          <BaseUrlField
            value={config.base_url}
            onChange={value => {
              setConfig({ ...config, base_url: value })
              baseUrlRef.current = value
            }}
            onSave={saveBaseUrl}
          />
        )}
        {config && !isTester && (
          <RolesField roles={config.roles ?? []} onSave={saveRoles} />
        )}
        {config && !isTester && (
          <button type="button" onClick={openPhone}>Connect phone</button>
        )}
        {config && !isTester && (
          <BuzzSwitch
            buzz={config.buzz}
            onSaved={buzz => { setError(null); setConfig(c => c ? { ...c, buzz } : c) }}
            onError={setError}
          />
        )}
        {phone && (
          <ConnectPhone link={phone.link} error={phone.error} prompt={phonePrompt} all={phone.all} onClose={() => { resetPhone(); setPhone(null) }} />
        )}
        {config && <HeaderDocs config={config} />}
        {error && <span className="error">{error}</span>}
        {isRefusal(error) && <button type="button" className="button" onClick={() => window.location.reload()}>Reload</button>}
        {flash && <FlashToast key={flash.id} flash={flash} />}
        <Attribution />
      </header>
      {devicesOn && (
        <DevicePrompts devices={waiting(deviceList.devices)} onAnswered={refreshDevices} />
      )}

      <div className="canvas" ref={canvasRef}>
        {shownPanels.length === 0 && logWindows.length === 0 && viewWindows.length === 0 && (
          <p className="canvas-hint">Nothing open — pick a panel from the dock below.</p>
        )}
        {rendered.map(id => {
          const stored = windows.layout.rects[id]
          if (!stored) return null
          return floating(id, stored, {
            title: PANEL_TITLES[id], zoomed: zooms(id), hidden: !shownPanels.includes(id),
            content: scale => panelContent(id, scale),
          })
        })}
        {logWindows.map(name => {
          const id = logId(name)
          const stored = windows.layout.rects[id]
          if (!stored) return null
          return floating(id, stored, {
            title: name, zoomed: true, closeLabel: 'Back into Services',
            content: () => <ServiceLogWindow name={name} />,
          })
        })}
        {viewWindows.map(id => {
          const stored = windows.layout.rects[id]
          if (!stored) return null
          const { checkout, path } = viewTarget(id)
          return floating(id, stored, {
            title: path.split('/').pop() ?? path, zoomed: true,
            content: () => <FileViewer path={path} checkout={checkout} />,
          })
        })}
      </div>

      <Dock items={dockItems} open={openPanels} onActivate={activateChip} />

      {windows.gesture && <div className="drag-shield" />}
    </div>
  )
}
