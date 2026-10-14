import type { AgentSession } from './api';
import type { Connection, Role } from './types';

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

export interface TerminalConfig {
  conn: Connection;
  role: Role;
  flags: { terminal: boolean; voice: boolean };
}

/** The config only counts for the connection it was read for: after a
 * reconnect the old one is stale, and must not let a new token be asked. */
export function shouldPollSessions(cfg: TerminalConfig | null, conn: Connection | null): boolean {
  return cfg !== null && conn !== null && cfg.conn === conn
    && cfg.role === 'owner' && cfg.flags.terminal && cfg.flags.voice;
}
