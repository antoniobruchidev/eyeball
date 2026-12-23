import type { AgentSession } from './api';
import { canRecord, type VoiceState, type VoiceTarget } from './voiceState';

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

/** Why the mic is greyed when the server's voice is off: transcribe's status, or the plain --voice reason when the server sends none.
 * `error` (or a status this app does not know) has several causes: the server's `reason` names it, else a neutral line. */
export function voiceOffReason(voiceStatus: string | undefined, reason?: string): string {
  switch (voiceStatus) {
    case undefined: return 'Voice is off here. On the computer, start this repo with --voice';
    case 'not_configured': return 'Voice needs transcribe on the computer';
    case 'unreachable': return 'transcribe is not running on the computer';
    case 'loading': return 'transcribe is loading; try again in a moment';
    default: return reason || "transcribe reports a problem; see eyeball's log or run eyeball voice-setup";
  }
}

/** What Start types: first Ctrl-E and Ctrl-U, so that a half-typed line is killed, not run with `claude` in it. In bash
 * Ctrl-U alone takes only what is left of the cursor. */
export const START_CLAUDE = '\x05\x15claude --continue\r';

/** What a tap on the Claude button does: a recording for this shell is always stoppable, whatever the detection says now. */
export type ClaudeAction = 'stop' | 'explain' | 'start' | 'record' | 'busy';

export function claudeAction(button: ClaudeButton, voice: VoiceState, here: VoiceTarget): ClaudeAction {
  if (voice.kind === 'recording' && voice.target.server === here.server && voice.target.session === here.session) return 'stop';
  if (button.kind === 'off') return 'explain';
  if (button.kind === 'start') return 'start';
  return canRecord(voice) ? 'record' : 'busy';
}

/** Where the Shells tab is: its server, the shell shown, the live shells, and whether the tab is in front. */
export interface ShellsView { server: string; current: string | null; live: string[]; focused: boolean }

/** A take of this server's (starting, recording, stopping or under review) whose controls are no longer on screen:
 * its shell is not the one shown, has closed or ended, or the tab lost focus. Such a take is thrown away. */
export function orphanedTake(voice: VoiceState, view: ShellsView): boolean {
  if (voice.kind !== 'asking' && voice.kind !== 'recording' && voice.kind !== 'stopping' && voice.kind !== 'review') return false;
  if (voice.target.server !== view.server) return false;
  return !view.focused || voice.target.session !== view.current || !view.live.includes(voice.target.session);
}
