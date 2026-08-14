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
