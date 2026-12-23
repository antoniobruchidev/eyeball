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
  /** The name or address other devices use, bare (an IPv6 one has no
   * brackets). null: the one they reached the manager at. */
  host: string | null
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
  /** "old": set up by an eyeball that installed fewer hooks for Claude Code. */
  hooks: 'ok' | 'old'
}

export interface Machine {
  id: string
  name: string
  boot_supported: boolean
  terminal_lock: 'none' | 'required' | 'no_password'
  /** Why the manager does not listen where its settings say. */
  network_error: string | null
  restart_needed: boolean
  /** The host the running manager listens on, 127.0.0.1 after a fallback. */
  network_host: string
  /** This computer's Tailscale address now; null while it is not connected. */
  tailscale: string | null
  /** Whether other devices reach the manager; only then has it any to list. */
  remote: boolean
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

/** `old` is empty where they were no ports at all. */
export interface PortsChange { old: number[]; new: number[] }

export interface Added { slug: string; warnings: string[]; ports_changed?: PortsChange | null }

/** Where a server listens, and what other devices call it. */
export interface Network {
  host: string
  allowed_hosts: string[]
  tls_cert: string | null
  tls_key: string | null
}

export interface MachineSettings {
  network: Network
  /** The repos that other devices reach by an address of their own. */
  open_by_themselves: string[]
  terminal: boolean
  voice: boolean
  /** null: none saved, or, with a `service_path_problem`, not known. */
  service_path: string | null
  service_path_problem: string | null
  voice_service: 'ready' | 'not_set_up' | 'invalid'
  /** Whether there is one; other devices need it for all but looking. */
  terminal_password: boolean
  /** As in `Machine`. */
  tailscale: string | null
}

/** What to change; the server leaves the rest as it is. */
export type MachineChanges = Partial<Pick<MachineSettings, 'network' | 'terminal' | 'voice'>>
  & { service_path?: string }

export interface RepoSettings {
  tester: boolean
  probe: boolean
  /** null: as the machine; so are `voice` and `network`. */
  terminal: boolean | null
  voice: boolean | null
  network: Network | null
  /** Names only: the server never tells the values. */
  env_names: string[]
}

export type RepoChanges = Partial<Omit<RepoSettings, 'env_names'>>
  & { env_set?: Record<string, string>; env_remove?: string[] }

/** An Eyeball service the owner set up by hand, and what the manager would
 * make of it. Where it is `blocked`, the rest may be incomplete. */
export interface OldService {
  unit: string
  /** Its unit file. */
  fragment: string
  repo: {
    slug: string
    path: string
    at_boot: boolean
    tester: boolean
    probe: boolean
    /** null: as the machine; so are `terminal` and `voice`. */
    network: Network | null
    terminal: boolean | null
    voice: boolean | null
  }
  ports: number[]
  /** Names only: the server never tells the values. */
  env_names: string[]
  /** What it does that the manager's own service does not, to be accepted. */
  drops: string[]
  notes: string[]
  blocked: string | null
  was_enabled: boolean
  was_active: boolean
  /** null: cannot be told. */
  sessions: number | null
}

export interface MoveResult {
  /** The name of its repo, or the unit where that is not known. */
  name: string
  moved: boolean
  /** Not moved: why. Moved: what is left to do. */
  message: string | null
  /** When, which tells it from an earlier result of the same unit. */
  at: number
}

export interface Adoption {
  units: OldService[]
  /** Why there is no list of them. */
  units_error: string | null
  /** The address settings they all have, if the machine has others. */
  common_network: Network | null
  /** Whether the manager may move any; ready with a message is only a note. */
  manager_service: { ready: boolean; message: string | null; command: string | null }
  busy: boolean
  /** The unit that is being moved or put back, and those still to come. */
  running: string | null
  waiting: string[]
  /** The name of the repo of every unit in this batch; empty while not busy. */
  batch: Record<string, string>
  /** What became of each unit when it was last moved. */
  results: Record<string, MoveResult>
  /** A move that could not be brought to an end. */
  problem: string | null
}

export interface AdoptRequest {
  units: string[]
  accepted_drops: Record<string, string[]>
  /** How many open sessions of each the owner agreed to end, as shown to them. */
  sessions: Record<string, number | null>
  use_for_machine?: true
  common_network?: Network
}

export interface SetUp {
  actions: string[]
  port: number
  preview_port: number
  ports_changed?: PortsChange | null
}
