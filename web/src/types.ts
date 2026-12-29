export type Status = 'pending' | 'passed' | 'failed' | 'archived' | 'screened'
export type Priority = 'high' | 'normal' | 'low'

export interface Preview {
  id: number
  task_id: number
  version: number
  created_at: string
}

export interface Finding {
  text: string
  screenshot: string | null
}

export interface Screening {
  id: number
  task_id: number
  batch_id: number
  verdict: 'looks_right' | 'looks_wrong' | 'could_not_check'
  summary: string
  findings: Finding[]
  preview_version: number | null
  url: string | null
  commit_sha: string | null
  created_at: string
}

export interface Task {
  id: number
  /** Who gave the latest verdict; absent from older servers. */
  verdict_by?: 'human' | 'tester' | 'probe' | null
  /** The app role this check is judged as; null is "any role". Absent from older servers. */
  role?: string | null
  /** "probe" steps around the UI to check a backend gate; absent from older servers (a check). */
  kind?: 'check' | 'probe'
  /** The plan tier this check applies to; null is "any tier". Absent from older servers. */
  tier?: string | null
  /** The duties (sorted, unique) of the employee this check is judged as; null is "anyone". Absent from older servers. */
  duties?: string[] | null
  /** True when the check concerns a paid tier of the app. Absent from older servers: treat as free. */
  paid?: boolean
  /** True when the owner shared this task with testers. Absent from older servers: not shared. */
  shared?: boolean
  title: string
  path: string
  what_to_check: string
  status: Status
  note: string | null
  feature: string | null
  priority: Priority
  branch: string | null
  commit_sha: string | null
  files: string[]
  created_at: string
  updated_at: string
  resolved_at: string | null
  previews: Preview[]
  verdict_preview_id: number | null
  screenings: Screening[]
}

export interface Counts {
  pending: number
  passed: number
  failed: number
  archived: number
  screened: number
}

export interface RateLimitInfo {
  /** allowed | allowed_warning | rejected — all a headless session is told. */
  status: string
  rateLimitType?: string
  resetsAt?: number
}

export interface ScreenerBatch {
  id: number
  status: 'running' | 'finished' | 'failed' | 'timed_out'
  task_ids: number[]
  done_ids?: number[]
  tokens_so_far?: number
  rate_limit?: RateLimitInfo | null
  created_at: string
  finished_at: string | null
  usage: Record<string, unknown> | null
  cost_usd: number | null
}

export interface ScreenerInfo {
  available: boolean
  reason: string | null
  batch: ScreenerBatch | null
}

/** One outgoing bridge event, hard-captured by the meter from the
 * session stream. Incoming replies are not captured (they are not in the
 * stream); they appear only where the screener quotes them in reports. */
export interface BridgeEntry {
  kind: 'sent' | 'listed'
  to?: string
  text?: string
  summary?: string
}

export type VoiceStatus = 'ready' | 'loading' | 'unreachable' | 'error' | 'not_configured'

export interface Config {
  base_url: string
  port: number
  preview_port: number
  terminal: boolean
  /** The agents to chat with (owner only, where the terminal is on); absent from older servers. */
  chat_agents?: string[]
  /** The terminal's voice button is on (owner only); absent from older servers. */
  voice?: boolean
  /** Why voice is on or off (owner only, server run with --voice); absent otherwise. */
  voice_status?: VoiceStatus
  /** The transcribe install guide, present when voice is not ready. */
  voice_help?: string
  /** Why voice_status is `error` (owner only), when the server knows. */
  voice_reason?: string
  /** Must this client unlock the terminal first (remote owner); absent from older servers. */
  terminal_lock?: 'none' | 'required' | 'no_password'
  /** Which token this dashboard was opened with; absent from older servers. */
  role?: 'owner' | 'tester' | 'probe'
  /** The app roles the project declares; absent from older servers. */
  roles?: string[]
  /** The plan tiers the project declares, lowest first; absent from older servers. */
  tiers?: string[]
  /** Declared duties mapped to the lowest tier that has them; absent from older servers. */
  duties?: Record<string, string | null>
  /** Phone notifications and the inbox are on (default); absent from older servers. */
  buzz?: boolean
  /** The repo manager's port while one runs that this owner can reach; absent for others. */
  manager_port?: number | null
  /** How this device reaches it; absent or null where the server cannot tell. */
  manager_scheme?: 'http' | 'https' | null
}

/** A command Claude handed the owner to run in a tab of their own. */
export interface TerminalHandoff {
  id: string
  command: string
  reason: string | null
  state: 'waiting' | 'running' | 'finished'
  /** `exit` carries a status; `cancelled` is Ctrl-C at the Enter prompt;
   * `closed` is the tab closed before the command ended. */
  outcome: 'exit' | 'cancelled' | 'closed' | null
  exit_status: number | null
}

export interface TerminalSession {
  id: string
  created_at: string
  exited: boolean
  exit_status: number | null
  clients: number
  agent?: string | null
  label?: string | null
  /** Stays listed (read-only) after its child ends, until the owner closes
   * it or a newer tab needs the slot. */
  kept?: boolean
  /** Null for a plain tab. */
  handoff?: TerminalHandoff | null
}

export type ServiceState = 'down' | 'starting' | 'up' | 'exited'

export interface Step {
  cmd: string
  /** Empty means "inherit the service's directory" — not "the repo root". */
  cwd: string
  cwd_abs: string
  timeout: number | null
}

export type SequencePhase = 'start' | 'stop'

export interface StepProgress { index: number; total: number; cmd: string }

export interface StepFailure {
  phase: SequencePhase
  /** 0 means no step failed — see `error`. Real step numbers start at 1. */
  index: number
  cmd: string
  /** Null means the step was killed at its timeout, so it produced none. */
  exit_code: number | null
  /** Set only when the sequence itself failed outside any step (a spawn the
   *  kernel refused, a log directory that could not be created). Then
   *  `index` is 0, `cmd` is empty, `exit_code` is null for want of a step to
   *  have produced one, and this text — the exception — is the only account
   *  of what happened that reaches the human at all. */
  error: string | null
}

export interface Service {
  name: string
  start: Step[]
  stop: Step[]
  cwd: string
  cwd_abs: string
  url: string
  state: ServiceState
  /** True only while eyeball holds a verified live pid for this service. */
  ours: boolean
  pid: number | null
  started_at: string | null
  exit_code: number | null
  /** What eyeball is doing, as distinct from what the service is doing. */
  phase: SequencePhase | null
  step: StepProgress | null
  failure: StepFailure | null
  /** Whether there is a log to show. Owner rows always say yes. */
  has_logs: boolean
}

export interface EnvEntry {
  key: string
  value: string
  /** False for a value the server will not rewrite — see `reason`. */
  editable: boolean
  reason: string
  /** The entry's 0-based line index in the file. Unique per entry, even
   *  when two entries share a key — that uniqueness is what rows are
   *  keyed on, and the only thing this field is used for here. */
  line: number
}

export interface EnvFile {
  /** Absolute, and always shown: nobody should have to guess which file they edited. */
  path: string
  exists: boolean
  /** SHA-256 of the bytes, or "absent". Sent back on every write. */
  revision: string
  entries: EnvEntry[]
}

export interface DocInfo {
  id: string
  kind: 'claude_md' | 'memory_index' | 'memory'
  title: string
  description: string
  mtime: number
}

export interface DocGroup {
  scope: string
  docs: DocInfo[]
}

export type TokenKind = 'owner' | 'tester' | 'probe'

export interface Device {
  id: string
  name: string
  kind: TokenKind
  state: 'pending' | 'allowed' | 'denied'
  user_agent: string
  first_ip: string
  last_ip: string
  created_at: string
  last_seen: string
  /** How many records this entry stands for: one phone holds one per repo. */
  count?: number
  /** The ids of those records, `id` first. */
  ids?: string[]
  /** On owner entries: the browser that asks is one of them. */
  this_device?: boolean
  /** Too many wrong terminal passwords: this device cannot unlock until cleared. */
  locked_out?: boolean
}

export interface DeviceReturn {
  device_id: string
  name: string
  kind: TokenKind
  at: number
}

export interface DeviceList {
  devices: Device[]
  returns: DeviceReturn[]
  tokens: Record<TokenKind, boolean>
}

export interface RoomSender {
  id: string
  name: string
  kind: TokenKind
}

export interface RoomMessage {
  id: number
  created_at: string
  sender: RoomSender
  mine: boolean
  body: string | null
  audio: boolean
  duration_ms: number | null
  secret: boolean
  deleted: boolean
}

export interface RoomPage {
  messages: RoomMessage[]
  unread: number
  cleared_through: number
}

export type FileCategory =
  | 'python' | 'ts' | 'js' | 'css' | 'html' | 'markdown' | 'config'
  | 'image' | 'audio' | 'video' | 'lock' | 'other'

export interface TreeFile {
  path: string
  size: number
  category: FileCategory
  test: boolean
  summary: string | null
  stale: boolean
}

export interface FileTree {
  /** The checkout listed, absolute: what a file opened from the tree is read from. */
  checkout: string
  /** Null on a detached HEAD. */
  branch: string | null
  commit: string | null
  manifest: boolean
  files: TreeFile[]
}

export interface FileContent {
  path: string
  checkout: string
  /** Null on a detached HEAD, or (commit) outside a repo. */
  branch: string | null
  commit: string | null
  category: FileCategory
  test: boolean
  kind: 'text' | 'image' | 'audio' | 'video' | 'binary'
  size: number
  text: string | null
  lines: number | null
  truncated: boolean
}

export interface TaskFile {
  path: string
  declared: boolean
  openable: boolean
  reason: string | null
  category: FileCategory
  test: boolean
}

export interface TaskFiles {
  checkout: string
  anchored: boolean
  files: TaskFile[]
}

/** One entry of the owner's inbox: something Claude sent that waits to be seen. */
export interface InboxItem {
  /** `r_…`, `p_…` or `f_…`: text, never ordered. */
  id: string
  kind: 'reply' | 'permission' | 'file'
  session_id: string | null
  created_at: string
  first_line: string
  message: string | null
  path: string | null
  checkout: string | null
  reason: string | null
  is_dir: boolean
}
