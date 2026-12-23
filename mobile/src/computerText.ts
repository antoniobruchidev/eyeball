import type { ComputerView, Computer, RepoList, RepoRow, RepoState, ScanPlan } from './computers';
import { relativeTime } from './devices';
import type { ServerStatus } from './serverStatus';
import type { Connection } from './types';

const NO_REPOS = 'No repos yet. Add one in the repo manager on the computer, and it appears here.';

const repoCount = (n: number) => (n === 0 ? NO_REPOS : `${n} ${n === 1 ? 'repo' : 'repos'}`);

export const LOSES_HTTPS = 'This computer was reached over https so far, and this code would drop that protection. '
  + 'If you turned https off yourself, remove the computer here first, then scan again.';

/** What Connect asks before a scanned computer is added. */
export function scanQuestion(
  { kind, replaces }: ScanPlan, computers: Computer[], conn: Connection, list: RepoList,
): { title: string; lines: string[]; button: string } {
  const lines = [`${conn.host}:${conn.port}`, repoCount(list.repos.length)];
  const former = computers.find((c) => c.id === replaces);
  if (former) lines.unshift(`${former.name} at this address has a new identity. This replaces the one you have.`);
  const known = computers.find((c) => c.id === list.machine.id);
  if (kind === 'moved' && known) {
    return {
      title: `${known.name}, so far at ${known.conn.host}, will be reached at ${conn.host}.`,
      lines: [
        'Go on only if you know that its address changed. Anyone can claim to be a computer you know.',
        ...(known.conn.secure && !conn.secure ? ['It was reached over https so far. The new address does not have that protection.'] : []),
        ...lines,
      ],
      button: 'Use the new address',
    };
  }
  if (kind === 'again') return { title: `Connect ${list.machine.name} again?`, lines, button: 'Connect' };
  return { title: `Add ${list.machine.name}?`, lines, button: 'Add' };
}

/** The line under a computer's name. */
export function computerLine(c: ComputerView, now: number = Date.now()): string {
  switch (c.status) {
    case undefined: return 'Connecting…';
    case 'rejected': return 'Scan its code again: Connect phone in the repo manager on the computer';
    case 'waiting': return 'It has not let this phone in yet. Allow it on the computer: the repo manager lists it under Devices';
    case 'denied': return 'This phone is not allowed. Change that on the computer, in the repo manager under Devices';
    case 'offline':
      return c.seenAt === 0 ? 'Does not answer' : `Does not answer, last seen ${relativeTime(new Date(c.seenAt).toISOString(), now)}`;
    case 'ok': return repoCount(c.repos.length);
  }
}

const STATE_LINES: Record<RepoState, string> = {
  running: 'Connecting…',
  running_elsewhere: 'Connecting…',
  starting: 'Starting…',
  stopped: 'Stopped',
  failed: 'Could not start',
  missing: 'Its folder is missing',
  not_set_up: 'Not set up yet',
};

/** Why a computer's repo is not contacted now. */
export function offLine(state: RepoState | undefined, computer: ServerStatus | undefined): string {
  switch (computer) {
    case undefined: return 'Connecting…';
    case 'rejected': return 'Scan the computer’s code again';
    case 'waiting': return 'Waiting for approval on the computer';
    case 'denied': return 'This phone is not allowed on the computer';
    default: return STATE_LINES[state ?? 'stopped'];
  }
}

/** Why a repo of a computer can't be opened at all: the phone knows no address for it. */
export function noAddress(r: RepoRow): string {
  if (r.state === 'missing') return 'Its folder is missing';
  if (r.state === 'not_set_up') return 'Not set up yet. Do that in the repo manager on the computer';
  if (!r.remote) return 'Listens only on the computer';
  return 'Never started yet. Start it in the repo manager on the computer';
}
