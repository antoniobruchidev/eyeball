export type Status = 'pending' | 'passed' | 'failed' | 'archived' | 'screened';
export type Priority = 'high' | 'normal' | 'low';
export type Verdict = 'pass' | 'fail';
export type Role = 'owner' | 'tester' | 'probe';

/** The subset of the server's Task the app reads. */
export interface Task {
  id: number;
  title: string;
  path: string;
  what_to_check: string;
  status: Status;
  /** What the last verdict and any reopening since said. */
  note?: string | null;
  feature: string | null;
  priority: Priority;
  /** The app role this check is judged as; null or absent is "any role". */
  role?: string | null;
  /** The workplace tier this check applies to; null or absent is "any tier". */
  tier?: string | null;
  /** The duties (sorted) of the employee this check is judged as; null or absent is "anyone". */
  duties?: string[] | null;
  /** Legacy flag from before tiers were declared; the grouping reads `tier`. */
  paid?: boolean;
  /** "probe" checks a backend gate from a computer's dev console; absent counts as a check. */
  kind?: 'check' | 'probe';
  /** Hosted preview versions; non-empty means the check is a preview, not a route. */
  previews?: unknown[];
}

export interface Counts {
  pending: number;
  screened: number;
  passed: number;
  failed: number;
  archived: number;
}

export interface Connection {
  host: string;
  port: number;
  token: string;
  /** https (TLS mode) or http; undefined until a connect has found out. */
  secure?: boolean;
  /** This phone's secret on that server, minted by it on first contact; the owner approves the device it names. */
  device?: string;
  /** A one-time pairing code from the dashboard's QR link. Never saved: it rides the first requests only. */
  pair?: string;
}

export interface RoomSender {
  id: string;
  name: string;
  kind: Role;
}

export interface RoomMessage {
  id: number;
  created_at: string;
  sender: RoomSender;
  mine: boolean;
  body: string | null;
  audio: boolean;
  duration_ms: number | null;
  secret: boolean;
  deleted: boolean;
}

export interface RoomPage {
  messages: RoomMessage[];
  unread: number;
  cleared_through: number;
}

/** The file shapes the server returns; mirrors web/src/types.ts. */
export type FileCategory =
  | 'python' | 'ts' | 'js' | 'css' | 'html' | 'markdown' | 'config'
  | 'image' | 'audio' | 'video' | 'lock' | 'other';

export interface TreeFile {
  path: string;
  size: number;
  category: FileCategory;
  test: boolean;
  summary: string | null;
  stale: boolean;
}

export interface FileTree {
  /** The checkout listed, absolute: a file opened from the tree is read from it. */
  checkout: string;
  /** Null on a detached HEAD. */
  branch: string | null;
  commit: string | null;
  manifest: boolean;
  files: TreeFile[];
}

export interface FileContent {
  path: string;
  checkout: string;
  /** Null on a detached HEAD, or (commit) outside a repo. */
  branch: string | null;
  commit: string | null;
  category: FileCategory;
  test: boolean;
  kind: 'text' | 'image' | 'audio' | 'video' | 'binary';
  size: number;
  text: string | null;
  lines: number | null;
  truncated: boolean;
}

export interface TaskFile {
  path: string;
  declared: boolean;
  openable: boolean;
  reason: string | null;
  category: FileCategory;
  test: boolean;
}

export interface TaskFiles {
  checkout: string;
  anchored: boolean;
  files: TaskFile[];
}
