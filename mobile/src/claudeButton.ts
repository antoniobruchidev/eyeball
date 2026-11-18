import type { AgentSession } from './api';

/** What the Claude button on a shell does: talk to Claude in front, start Claude at a prompt, or nothing (and why). */
export type ClaudeButton = { kind: 'mic' } | { kind: 'start' } | { kind: 'off'; reason: string };

/** The Claude button for a shell. `at_prompt` is also true with Claude suspended (Ctrl-Z), so starting needs no Claude in the shell. */
export function claudeButton(s: AgentSession): ClaudeButton {
  if (s.exited) return { kind: 'off', reason: 'This shell has ended' };
  if (s.foreground_agent === 'claude') return { kind: 'mic' };
  if (s.at_prompt && s.agent !== 'claude') return { kind: 'start' };
  if (s.at_prompt) return { kind: 'off', reason: 'Claude is suspended — type fg' };
  if (s.handoff !== null) return { kind: 'off', reason: 'A command Claude handed over is running' };
  return { kind: 'off', reason: 'Another program is running' };
}
