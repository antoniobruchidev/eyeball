export type Status = 'pending' | 'passed' | 'failed' | 'archived' | 'screened';
export type Priority = 'high' | 'normal' | 'low';
export type Verdict = 'pass' | 'fail';
export type Role = 'owner' | 'tester';

/** The subset of the server's Task the app reads. */
export interface Task {
  id: number;
  title: string;
  path: string;
  what_to_check: string;
  status: Status;
  feature: string | null;
  priority: Priority;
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
}
