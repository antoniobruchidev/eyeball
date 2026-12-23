import type { AgentSession } from './api';

/** Display names for the agents the server knows (its KNOWN_AGENTS). */
const AGENT_LABELS: Record<string, string> = { claude: 'Claude' };

export function agentSessions(list: AgentSession[]): AgentSession[] {
  return list.filter((s) => s.agent !== null && !s.exited);
}

/** Whether Claude still runs in one of them. */
export function claudeRunning(sessions: AgentSession[]): boolean {
  return sessions.some((s) => s.agent === 'claude' && !s.exited);
}

export function tabLabel(s: AgentSession): string {
  const name = s.agent ? AGENT_LABELS[s.agent] ?? s.agent : 'Terminal';
  return `${name} · ${s.id.slice(0, 4)}`;
}
