export type Status = 'pending' | 'passed' | 'failed' | 'archived'
export type Priority = 'high' | 'normal' | 'low'

export interface Preview {
  id: number
  task_id: number
  version: number
  created_at: string
}

export interface Task {
  id: number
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
}

export interface Counts {
  pending: number
  passed: number
  failed: number
  archived: number
}

export interface Config {
  base_url: string
  port: number
  preview_port: number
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
  instructions: string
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
