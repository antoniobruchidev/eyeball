import type { AgentSession } from './api';
import type { ServerSummary } from './serverStatus';

/** The status line under a server's name on Home. `claude` is null when unknown (not an owner server, or the read failed). */
export function cardLine(summary: ServerSummary | undefined, claude: boolean | null): string {
  if (!summary) return 'connecting…';
  switch (summary.status) {
    case 'offline': return 'offline';
    case 'rejected': return 'token rejected';
    case 'waiting': return 'waiting for approval';
    case 'denied': return 'not allowed';
  }
  const parts = ['online'];
  if (summary.pending > 0) parts.push(`${summary.pending} pending`);
  if (summary.inbox > 0) parts.push(`${summary.inbox} to catch up`);
  if (claude) parts.push('Claude');
  return parts.join(' · ');
}

/** Whether a Claude session is still running among a server's terminal sessions. */
export function claudeRunning(sessions: AgentSession[]): boolean {
  return sessions.some((s) => s.agent === 'claude' && !s.exited);
}
