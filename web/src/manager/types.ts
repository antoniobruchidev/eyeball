/** What the repo manager's API answers; see src/eyeball/manager_app.py. */

export type RepoState =
  | 'running' | 'running_elsewhere' | 'starting' | 'stopped' | 'failed' | 'not_set_up' | 'missing'

/** One row of the catalogue. */
export interface Repo {
  slug: string
  server_id: string | null
  name: string
  path: string
  state: RepoState
  port: number | null
  preview_port: number | null
  /** Whether other devices reach it over https. */
  secure: boolean
  /** Whether other devices reach it at all. */
  remote: boolean
  /** null: the repo's database could not be read. */
  to_check: number | null
  failed: number | null
  at_boot: boolean
  /** Runs an older eyeball than the manager. */
  outdated: boolean
  /** Its settings changed since it started. */
  restart_needed: boolean
  custom_address: boolean
  log: string[]
}

export interface Machine {
  id: string
  name: string
  boot_supported: boolean
  terminal_lock: 'none' | 'required' | 'no_password'
  /** Why the manager does not listen where its settings say. */
  network_error: string | null
  restart_needed: boolean
  /** Another one after every start of the manager. */
  instance: string
}

export interface RepoList { machine: Machine; repos: Repo[] }

export interface Folder { name: string; path: string; git: boolean; set_up: boolean }

export interface Folders {
  path: string
  parent: string | null
  folders: Folder[]
  truncated: boolean
}

export interface Added { slug: string; warnings: string[] }

export interface SetUp { actions: string[]; port: number; preview_port: number }
