import type { AgentSession } from './api';
import { claudeButton } from './claudeButton';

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
