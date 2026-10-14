import type { AgentSession } from './api';
import type { Role } from './types';

/** Display names for the agents the server knows (its KNOWN_AGENTS). */
const AGENT_LABELS: Record<string, string> = { claude: 'Claude' };

export function agentSessions(list: AgentSession[]): AgentSession[] {
  return list.filter((s) => s.agent !== null && !s.exited);
}

export function showTerminalEntry(
  role: Role,
  flags: { terminal: boolean; voice: boolean },
  sessions: AgentSession[],
): boolean {
  return role === 'owner' && flags.terminal && flags.voice && sessions.length > 0;
}

export function tabLabel(s: AgentSession): string {
  const name = s.agent ? AGENT_LABELS[s.agent] ?? s.agent : 'Terminal';
  return `${name} · ${s.id.slice(0, 4)}`;
}
