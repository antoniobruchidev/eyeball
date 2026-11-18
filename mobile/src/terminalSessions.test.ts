import type { AgentSession } from './api';
import { agentSessions, tabLabel } from './terminalSessions';

const base = { foreground_agent: null, at_prompt: false, label: null, handoff: null };

const claude: AgentSession = { ...base, id: '3f2a9c11aa00', agent: 'claude', exited: false };
const shell: AgentSession = { ...base, id: 'bb00cc11dd22', agent: null, exited: false };
const gone: AgentSession = { ...base, id: 'dd00ee11ff22', agent: 'claude', exited: true };

describe('agentSessions', () => {
  it('keeps live sessions running a known agent', () => {
    expect(agentSessions([claude, shell, gone])).toEqual([claude]);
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
