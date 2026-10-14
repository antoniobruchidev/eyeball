import { agentSessions, shouldPollSessions, showTerminalEntry, tabLabel } from './terminalSessions';

const claude = { id: '3f2a9c11aa00', agent: 'claude', exited: false };
const shell = { id: 'bb00cc11dd22', agent: null, exited: false };
const gone = { id: 'dd00ee11ff22', agent: 'claude', exited: true };
const on = { terminal: true, voice: true };

describe('agentSessions', () => {
  it('keeps live sessions running a known agent', () => {
    expect(agentSessions([claude, shell, gone])).toEqual([claude]);
  });
});

describe('showTerminalEntry', () => {
  it('needs the owner, both flags and at least one agent session', () => {
    expect(showTerminalEntry('owner', on, [claude])).toBe(true);
    expect(showTerminalEntry('tester', on, [claude])).toBe(false);
    expect(showTerminalEntry('probe', on, [claude])).toBe(false);
    expect(showTerminalEntry('owner', { terminal: true, voice: false }, [claude])).toBe(false);
    expect(showTerminalEntry('owner', { terminal: false, voice: true }, [claude])).toBe(false);
    expect(showTerminalEntry('owner', on, [])).toBe(false);
  });
});

describe('tabLabel', () => {
  it('names the agent and a short id', () => {
    expect(tabLabel(claude)).toBe('Claude · 3f2a');
  });
  it('falls back to the raw name for an agent it has no label for', () => {
    expect(tabLabel({ ...claude, agent: 'codex' })).toBe('codex · 3f2a');
  });
});

describe('shouldPollSessions', () => {
  const a = { host: 'a', port: 1, token: 't', secure: false };
  const b = { host: 'b', port: 1, token: 'u', secure: false };
  const cfg = { conn: a, role: 'owner' as const, flags: on };
  it('polls for the owner connection the config was read for', () => {
    expect(shouldPollSessions(cfg, a)).toBe(true);
  });
  it('does not poll a new connection on the strength of the old connection config', () => {
    expect(shouldPollSessions(cfg, b)).toBe(false);
  });
  it('does not poll without a config, a connection, the owner or both flags', () => {
    expect(shouldPollSessions(null, a)).toBe(false);
    expect(shouldPollSessions(cfg, null)).toBe(false);
    expect(shouldPollSessions({ ...cfg, role: 'tester' }, a)).toBe(false);
    expect(shouldPollSessions({ ...cfg, flags: { terminal: true, voice: false } }, a)).toBe(false);
  });
});
