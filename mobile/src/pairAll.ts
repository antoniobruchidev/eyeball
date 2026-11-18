import { describeError, identityOf, isApiError } from './api';
import type { Connection } from './types';

export type PairOutcome =
  | { repo: string; state: 'ready'; conn: Connection; id: string; project: string }
  | { repo: string; state: 'waiting'; conn: Connection }
  | { repo: string; state: 'error'; message: string };

interface Deps {
  connect(conn: Connection): Promise<{ conn: Connection }>;
  getConfig(conn: Connection): Promise<unknown>;
}

/** Reach one repo of a pair-all link: ready to add, waiting for the owner to approve this phone, or failed. */
export async function checkEntry(entry: Connection & { repo: string }, deps: Deps): Promise<PairOutcome> {
  const { repo, ...conn } = entry;
  try {
    const result = await deps.connect(conn);
    const identity = identityOf(await deps.getConfig(result.conn));
    if (!identity) {
      return { repo, state: 'error', message: 'Update eyeball on the computer: this server does not say which repo it serves' };
    }
    return { repo, state: 'ready', conn: result.conn, ...identity };
  } catch (e) {
    if (isApiError(e, 'pending') && e.conn) return { repo, state: 'waiting', conn: e.conn };
    return { repo, state: 'error', message: isApiError(e, 'unauthorized') ? 'Token rejected' : describeError(e) };
  }
}

/** "2 added, 1 waiting for approval, 1 could not be reached", leaving out the parts that are zero. */
export function summarizeOutcomes(list: PairOutcome[]): string {
  const count = (s: PairOutcome['state']) => list.filter((o) => o.state === s).length;
  return [
    [count('ready'), 'added'],
    [count('waiting'), 'waiting for approval'],
    [count('error'), 'could not be reached'],
  ]
    .filter(([n]) => n)
    .map(([n, text]) => `${n} ${text}`)
    .join(', ');
}

interface SaveDeps {
  add(s: { id: string; project: string; conn: Connection }): Promise<void>;
  addPending(conn: Connection): Promise<unknown>;
  /** Strips the one-time pair code before anything is saved. */
  strip(conn: Connection): Connection;
}

/** Save each repo on its own: one that throws becomes its own error outcome and the others still complete. */
export async function saveOutcomes(outcomes: PairOutcome[], deps: SaveDeps): Promise<PairOutcome[]> {
  const result: PairOutcome[] = [];
  for (const o of outcomes) {
    try {
      if (o.state === 'ready') await deps.add({ id: o.id, project: o.project, conn: deps.strip(o.conn) });
      else if (o.state === 'waiting') await deps.addPending(deps.strip(o.conn));
      result.push(o);
    } catch (e) {
      result.push({ repo: o.repo, state: 'error', message: describeError(e) });
    }
  }
  return result;
}

/** One line per repo that did not make it, with the reason. */
export function failureLines(list: PairOutcome[]): string[] {
  return list.flatMap((o) => (o.state === 'error' ? [`${o.repo}: ${o.message}`] : []));
}
