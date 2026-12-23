import type { AgentSession } from './api';
import { claudeAction, claudeButton, orphanedTake, START_CLAUDE, voiceOffReason, type ClaudeButton } from './claudeButton';
import type { VoiceState } from './voiceState';

const base: AgentSession = {
  id: 'aa11bb22cc33', agent: null, exited: false, foreground_agent: null, at_prompt: false, label: null, handoff: null,
};

describe('claudeButton', () => {
  it('is the mic while Claude is in front', () => {
    expect(claudeButton({ ...base, agent: 'claude', foreground_agent: 'claude' })).toEqual({ kind: 'mic' });
  });

  it('starts Claude from a prompt with no Claude in the shell', () => {
    expect(claudeButton({ ...base, at_prompt: true })).toEqual({ kind: 'start' });
  });

  it('is off at a prompt with Claude suspended', () => {
    expect(claudeButton({ ...base, at_prompt: true, agent: 'claude' }))
      .toEqual({ kind: 'off', reason: 'Claude is suspended — type fg' });
  });

  it('is off once the shell has ended', () => {
    expect(claudeButton({ ...base, exited: true, at_prompt: true }))
      .toEqual({ kind: 'off', reason: 'This shell has ended' });
    expect(claudeButton({ ...base, exited: true, foreground_agent: 'claude' }))
      .toEqual({ kind: 'off', reason: 'This shell has ended' });
  });

  it('is off while a handed-over command runs', () => {
    expect(claudeButton({ ...base, agent: 'claude', handoff: { command: 'npm login' } }))
      .toEqual({ kind: 'off', reason: 'A command Claude handed over is running' });
  });

  it('is off while another program runs', () => {
    expect(claudeButton({ ...base, foreground_agent: 'vim' }))
      .toEqual({ kind: 'off', reason: 'Another program is running' });
    expect(claudeButton(base)).toEqual({ kind: 'off', reason: 'Another program is running' });
  });
});

describe('claudeAction', () => {
  const here = { server: 's1', session: 'abc' };
  const recording: VoiceState = { kind: 'recording', target: here, startedAt: 1, now: 2 };
  const off: ClaudeButton = { kind: 'off', reason: 'Another program is running' };

  it('stops a recording for this shell whatever the detection says now', () => {
    expect(claudeAction(off, recording, here)).toBe('stop');
    expect(claudeAction({ kind: 'start' }, recording, here)).toBe('stop');
    expect(claudeAction({ kind: 'mic' }, recording, here)).toBe('stop');
  });

  it('explains an off button and starts Claude from a prompt', () => {
    expect(claudeAction(off, { kind: 'idle' }, here)).toBe('explain');
    expect(claudeAction({ kind: 'start' }, { kind: 'idle' }, here)).toBe('start');
  });

  it('records when the recorder is free, waits while it is busy', () => {
    expect(claudeAction({ kind: 'mic' }, { kind: 'idle' }, here)).toBe('record');
    expect(claudeAction({ kind: 'mic' }, { kind: 'done', target: here, message: 'sent: hi' }, here)).toBe('record');
    expect(claudeAction({ kind: 'mic' }, { kind: 'asking', target: here }, here)).toBe('busy');
    expect(claudeAction({ kind: 'mic' }, { kind: 'stopping', target: here, durationMs: 1 }, here)).toBe('busy');
  });
});

describe('orphanedTake', () => {
  const target = { server: 's1', session: 'abc' };
  const shown = { server: 's1', current: 'abc', live: ['abc', 'def'], focused: true };
  const recording: VoiceState = { kind: 'recording', target, startedAt: 1, now: 2 };
  const review: VoiceState = { kind: 'review', target, take: { uri: 'file:///t', durationMs: 1 }, error: null };

  it('keeps a take while its shell is the one shown', () => {
    expect(orphanedTake(recording, shown)).toBe(false);
    expect(orphanedTake(review, shown)).toBe(false);
  });

  it('orphans a take whose shell is no longer shown, has gone, or whose tab lost focus', () => {
    expect(orphanedTake(recording, { ...shown, current: 'def' })).toBe(true);
    expect(orphanedTake(recording, { ...shown, current: null, live: [] })).toBe(true);
    expect(orphanedTake(review, { ...shown, live: ['def'] })).toBe(true);
    expect(orphanedTake(recording, { ...shown, focused: false })).toBe(true);
    expect(orphanedTake({ kind: 'asking', target }, { ...shown, focused: false })).toBe(true);
    expect(orphanedTake({ kind: 'stopping', target, durationMs: 1 }, { ...shown, current: 'def' })).toBe(true);
  });

  it('leaves alone a take being sent, a finished one, and one for another server', () => {
    expect(orphanedTake({ kind: 'sending', target, take: { uri: 'file:///t', durationMs: 1 } }, { ...shown, focused: false })).toBe(false);
    expect(orphanedTake({ kind: 'done', target, message: 'sent: hi' }, { ...shown, focused: false })).toBe(false);
    expect(orphanedTake({ kind: 'idle' }, { ...shown, focused: false })).toBe(false);
    expect(orphanedTake(recording, { ...shown, server: 's2' })).toBe(false);
  });
});

describe('START_CLAUDE', () => {
  it('kills a half-typed prompt line (Ctrl-U) before running claude --continue', () => {
    expect(START_CLAUDE).toBe('\x05\x15claude --continue\r');
  });
});

describe('voiceOffReason', () => {
  it('names why transcribe cannot take the clip', () => {
    expect(voiceOffReason('not_configured')).toBe('Voice needs transcribe on the computer');
    expect(voiceOffReason('unreachable')).toBe('transcribe is not running on the computer');
    expect(voiceOffReason('loading')).toBe('transcribe is loading; try again in a moment');
    expect(voiceOffReason('error')).toBe("transcribe reports a problem; see eyeball's log or run eyeball voice-setup");
  });

  it("shows the server's reason for an error, and only for an error", () => {
    const reason = "transcribe could not load its model; see transcribe's log";
    expect(voiceOffReason('error', reason)).toBe(reason);
    expect(voiceOffReason('something_new', reason)).toBe(reason);
    expect(voiceOffReason('error', '')).toBe(voiceOffReason('error'));
    expect(voiceOffReason('loading', reason)).toBe('transcribe is loading; try again in a moment');
    expect(voiceOffReason(undefined, reason)).toBe('Voice is off here. On the computer, start this repo with --voice');
  });

  it('keeps the --voice reason for an older server and treats an unknown status as an error', () => {
    expect(voiceOffReason(undefined)).toBe('Voice is off here. On the computer, start this repo with --voice');
    expect(voiceOffReason('something_new')).toBe(voiceOffReason('error'));
  });
});
