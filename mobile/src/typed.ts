import { landed, refusalOf, type Chat, type Mine, type Note } from './chat';
import { readDraft, useDraft, writeDraft } from './drafts';

/** Typed messages to Claude on their way, by repo and terminal. They outlive the page, as the drafts do, so that a
 * page opened again neither loses one nor sends it twice. `spent`: see `landed`; only of use while one waits. */
export interface Typed { mine: Mine[]; note: Note | null; spent: string[] }
const NONE: Typed = { mine: [], note: null, spent: [] };

export const draftField = (session: string): string => `chat ${session}`;
const typedField = (session: string): string => `typed ${session}`;

export const readTyped = (repo: string, session: string): Typed => readDraft<Typed>(repo, typedField(session), NONE);
const put = (repo: string, session: string, t: Typed) => writeDraft<Typed>(repo, typedField(session), t.mine.length > 0 ? t : t.note === null ? NONE : { ...t, spent: [] }, NONE);
export const useTyped = (repo: string, session: string): Typed => useDraft<Typed>(repo, typedField(session), NONE)[0];

export function setNote(repo: string, session: string, note: Note | null): void {
  const t = readTyped(repo, session);
  if (t.note !== note) put(repo, session, { ...t, note });
}

let count = 0;

/** Sends what stands in the field, once. `how`: what makes the repo ready for the chat. */
export async function sendTyped({ repo, session, chat, how, send }: {
  repo: string; session: string; chat: Chat; how: string; send: (text: string) => Promise<void>;
}): Promise<void> {
  const text = readDraft(repo, draftField(session), '').trim();
  const { mine: before, spent } = readTyped(repo, session);
  if (text === '' || before.some((m) => m.state === 'sending')) return;
  const id = (count += 1);
  const after = chat.messages.reduce((n, m) => Math.max(n, m.seq), 0);
  // It leaves the field in the same step, so a second tap finds nothing to send.
  writeDraft(repo, draftField(session), '', '');
  put(repo, session, { mine: [...before.filter((m) => m.state !== 'unknown'), { id, text, state: 'sending', after, chat: chat.id }], note: null, spent });
  /** Gone only if the repo left the phone. */
  const now = () => readTyped(repo, session).mine.find((m) => m.id === id);
  const change = (state: Mine['state'] | null, note: Note | null) => {
    const t = readTyped(repo, session);
    put(repo, session, { ...t, mine: t.mine.flatMap((m) => (m.id !== id ? [m] : state === null ? [] : [{ ...m, state }])), note });
  };
  try {
    await send(text);
    // Claude Code's own commands are never reported as messages.
    if (now()) change(now()!.shown || text.startsWith('/') ? null : 'sent', null);
  } catch (e) {
    const mine = now();
    if (!mine) return;
    const { known, note } = refusalOf(e, how);
    // No answer came, but the message did.
    if (!known && mine.shown) { change(null, null); return; }
    const since = readDraft(repo, draftField(session), '');
    writeDraft(repo, draftField(session), since === '' ? text : `${text}\n${since}`, '');
    change(known ? null : 'unknown', note);
  }
}

/** Takes away what the chat shows as messages by now. One still being sent is only marked: it may yet be refused, and
 * then the message was somebody else's. */
export function takeLanded(repo: string, session: string, chat: Chat): void {
  const t = readTyped(repo, session);
  const { ids, spent } = landed(t.mine, chat, t.spent);
  if (ids.length === 0) return;
  const unknown = t.mine.find((m) => m.state === 'unknown' && ids.includes(m.id));
  // It did arrive: neither its text nor the doubt about it stays, unless the person has written on.
  if (unknown && readDraft(repo, draftField(session), '') === unknown.text) writeDraft(repo, draftField(session), '', '');
  const mine = t.mine.flatMap((m) => (!ids.includes(m.id) ? [m] : m.state === 'sending' ? [{ ...m, shown: true }] : []));
  put(repo, session, { mine, note: unknown ? null : t.note, spent });
}
