import type { AgentSession } from './api';
import { cardLine, claudeRunning } from './homeCard';
import type { ServerSummary } from './serverStatus';

const ok = (s: Partial<ServerSummary> = {}): ServerSummary => ({ status: 'ok', pending: 0, inbox: 0, room: 0, ...s });

describe('cardLine', () => {
  it('says connecting before the first poll', () => {
    expect(cardLine(undefined, null)).toBe('connecting…');
  });
  it('names each failed state', () => {
    expect(cardLine(ok({ status: 'offline' }), null)).toBe('offline');
    expect(cardLine(ok({ status: 'rejected' }), null)).toBe('token rejected');
    expect(cardLine(ok({ status: 'waiting' }), null)).toBe('waiting for approval');
    expect(cardLine(ok({ status: 'denied' }), null)).toBe('not allowed');
  });
  it('lists what is waiting and whether Claude runs', () => {
    expect(cardLine(ok({ pending: 3, inbox: 0 }), true)).toBe('online · 3 pending · Claude');
    expect(cardLine(ok(), null)).toBe('online');
    expect(cardLine(ok(), false)).toBe('online');
  });
  it('counts the catch-up items', () => {
    expect(cardLine(ok({ pending: 1, inbox: 2 }), false)).toBe('online · 1 pending · 2 to catch up');
  });
});

describe('claudeRunning', () => {
  const session = (s: Partial<AgentSession>): AgentSession => ({
    id: 'abcd1234', agent: null, exited: false, foreground_agent: null, at_prompt: false, label: null, handoff: null, ...s,
  });
  it('is true for a live Claude session', () => {
    expect(claudeRunning([session({ agent: 'claude' })])).toBe(true);
  });
  it('is false once it has exited, or for a plain shell', () => {
    expect(claudeRunning([session({ agent: 'claude', exited: true })])).toBe(false);
    expect(claudeRunning([session({})])).toBe(false);
    expect(claudeRunning([])).toBe(false);
  });
});
