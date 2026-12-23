import type { InboxItem, Question } from './api';

/** A permission question of Claude's as a card shows it. A wrong "Allow" runs a command on the owner's computer, so
 * every rule of the card is here, apart from its looks, and in doubt nothing can be allowed. */

export interface Field { name: string; text: string }
export interface Option { label: string; description: string; preview: string }
export interface Choice { question: string; header: string; several: boolean; options: Option[] }

export type What =
  | { kind: 'command'; command: string; description: string | null; more: Field[] }
  | { kind: 'change'; file: string; before: string; after: string; more: Field[] }
  | { kind: 'write'; file: string; content: string; more: Field[] }
  | { kind: 'plan'; plan: string; more: Field[] }
  | { kind: 'options'; questions: Choice[] }
  | { kind: 'fields'; fields: Field[] };
/** `allow` false: what would have to be read first is not there. */
export type Ask = What & { allow: boolean };

const isText = (v: unknown): v is string => typeof v === 'string';

function fieldsOf(input: Record<string, unknown>, shown: string[] = []): Field[] {
  return Object.entries(input).filter(([name]) => !shown.includes(name))
    .map(([name, v]) => ({ name, text: isText(v) ? v : JSON.stringify(v, null, 2) }));
}

function choicesOf(input: Record<string, unknown>): Choice[] | null {
  if (!Array.isArray(input.questions) || input.questions.length === 0) return null;
  const out: Choice[] = [];
  for (const q of input.questions as Record<string, unknown>[]) {
    if (!isText(q?.question) || !Array.isArray(q.options)) return null;
    const options = (q.options as Record<string, unknown>[]).map((o) => (isText(o?.label) && o.label.trim() !== ''
      ? { label: o.label, description: isText(o.description) ? o.description : '', preview: isText(o.preview) ? o.preview : '' } : null));
    if (options.includes(null)) return null;
    out.push({ question: q.question, header: isText(q.header) ? q.header : '', several: q.multiSelect === true, options: options as Option[] });
  }
  // The answers go by the text of the question.
  return new Set(out.map((q) => q.question)).size === out.length ? out : null;
}

/** What Claude wants to do, by the shape of its input, and every field of it. A shape that is not known is shown field by field. */
export function askOf(tool: string, input: Record<string, unknown>): Ask {
  const i = input;
  if (tool === 'Bash' && isText(i.command) && (i.description === undefined || isText(i.description))) {
    return { kind: 'command', command: i.command, description: i.description ?? null, more: fieldsOf(i, ['command', 'description']), allow: true };
  }
  if (tool === 'Edit' && isText(i.file_path) && isText(i.old_string) && isText(i.new_string)) {
    const shown = ['file_path', 'old_string', 'new_string', ...(i.replace_all === false ? ['replace_all'] : [])];
    return { kind: 'change', file: i.file_path, before: i.old_string, after: i.new_string, more: fieldsOf(i, shown), allow: true };
  }
  if (tool === 'Write' && isText(i.file_path) && isText(i.content)) {
    return { kind: 'write', file: i.file_path, content: i.content, more: fieldsOf(i, ['file_path', 'content']), allow: true };
  }
  if (tool === 'ExitPlanMode' && isText(i.plan) && i.plan.trim() !== '') {
    return { kind: 'plan', plan: i.plan, more: fieldsOf(i, ['plan']), allow: true };
  }
  if (tool === 'AskUserQuestion') {
    const questions = choicesOf(i);
    if (questions) return { kind: 'options', questions, allow: true };
  }
  return { kind: 'fields', fields: fieldsOf(i), allow: tool !== 'AskUserQuestion' && tool !== 'ExitPlanMode' };
}

/** What the person chose for one question. `own`: "Something else", with `text`. */
export interface Picked { picked: number[]; own: boolean; text: string }
export const NOTHING: Picked = { picked: [], own: false, text: '' };

/** The answers by question, as the computer takes them; null while one is missing. */
export function answersOf(questions: Choice[], picked: Picked[]): Record<string, string> | null {
  const out: [string, string][] = [];
  for (const [n, q] of questions.entries()) {
    const p = picked[n] ?? NOTHING;
    const own = p.own ? p.text.trim() : '';
    if (p.own && own === '') return null;
    const parts = [...q.options.filter((_, i) => p.picked.includes(i)).map((o) => o.label), ...(own ? [own] : [])];
    if (parts.length === 0) return null;
    out.push([q.question, parts.join(', ')]);
  }
  return Object.fromEntries(out);
}

/** What became of an answer given on this phone, and when that was known. */
export type Given =
  | { kind: 'sending' }
  | { kind: 'answered' | 'unknown'; at: number }
  | { kind: 'refused'; at: number; reason: string | null; text: string };

export type CardView =
  | { kind: 'gone' }
  | { kind: 'locked'; note: string | null }
  | { kind: 'loading' }
  /** `terminal`: the way to the terminal is offered. */
  | { kind: 'open'; ask: Ask; allow: boolean; deny: boolean; busy: boolean; note: string | null; terminal: boolean };

export const TERMINAL_ONLY = 'Only in the terminal now.';
export const TOO_LONG = 'Too long to show here: this is only a part of it. Allow it in the terminal.';

/** What the card shows and allows. `readAt`: when the reading that listed the question began, so what the phone did
 * after that is not in it yet. */
export function cardOf(q: Question, { unlocked, given, readAt }: { unlocked: boolean; given: Given | undefined; readAt: number }): CardView {
  const mine = given && (given.kind === 'sending' || given.at >= readAt) ? given : undefined;
  if (mine?.kind === 'answered' || (mine?.kind === 'refused' && mine.reason === 'already_answered')) return { kind: 'gone' };
  if (!unlocked) return { kind: 'locked', note: mine?.kind === 'refused' ? mine.text : null };
  if (q.input === null) return { kind: 'loading' };
  const ask = askOf(q.tool, q.input);
  const closed = !q.answerable || (mine?.kind === 'refused' && mine.reason === 'terminal_only');
  const cut = q.cut || (mine?.kind === 'refused' && mine.reason === 'cut');
  const still = !closed && mine?.kind !== 'sending' && mine?.kind !== 'unknown';
  const note = mine?.kind === 'unknown' ? 'It is not known whether your answer arrived. Asking the computer…'
    : mine?.kind === 'refused' ? mine.text
    : closed ? TERMINAL_ONLY
    : cut ? TOO_LONG
    : !ask.allow ? 'This can not be shown here. Answer it in the terminal.'
    : given?.kind === 'unknown' ? 'Your answer may not have arrived: Claude still asks.' : null;
  return { kind: 'open', ask, allow: still && !cut && ask.allow, deny: still, busy: mine?.kind === 'sending', note, terminal: closed || cut || !ask.allow };
}

/** How long a card has to stand still before a tap on it counts. */
export const STILL_MS = 500;

/** Whether a tap is an answer: the finger went down (`down`) on this very card, after it had stood still. */
export function tapCounts(down: { key: string; at: number }, now: { key: string; stillSince: number }): boolean {
  return down.key === now.key && down.at - now.stillSince >= STILL_MS;
}

/** Whether the last line of something that scrolls is, or was, on the screen. */
export function sawEnd({ view, content, offset }: { view: number; content: number; offset: number }): boolean {
  return view > 0 && content > 0 && offset + view >= content - 2;
}

/** One reading of a terminal's questions, and the notices in the inbox that are of them. A notice does not name its
 * question, and stays in the inbox after the answer until Claude's next reply, so the phone puts it away. */
export interface AskRead {
  questions: Question[];
  at: number;
  /** The question of a notice. */
  of: Record<string, string>;
  goneSince: Record<string, number>;
  /** When each question was asked, also of those answered before the inbox brought their notice. */
  asked: Record<string, string>;
}

/** A notice is made as its question arrives. Claude Code's own late one comes some seconds after a question that nobody listed. */
const BEFORE_MS = 2000;
const AFTER_MS = 4500;
/** The computer lists a question again if nobody took its answer for five seconds. */
const OVER_MS = 6000;

export function readAsks(prev: AskRead | undefined, questions: Question[], items: InboxItem[], at: number): AskRead {
  if (prev && at < prev.at) return prev;
  const of: Record<string, string> = {};
  const goneSince: Record<string, number> = {};
  const asked = { ...prev?.asked, ...Object.fromEntries(questions.map((q) => [q.id, q.at])) };
  const notices = items.filter((i) => i.kind === 'permission');
  for (const i of notices) if (prev?.of[i.id]) of[i.id] = prev.of[i.id];
  const pairs = notices.filter((i) => !of[i.id]).flatMap((i) => Object.entries(asked).map(([q, when]) => ({ i, q, late: Date.parse(i.created_at) - Date.parse(when) })))
    .filter((p) => p.late >= -BEFORE_MS && p.late <= AFTER_MS).sort((a, b) => Math.abs(a.late) - Math.abs(b.late));
  for (const { i, q } of pairs) if (!of[i.id] && !Object.values(of).includes(q)) of[i.id] = q;
  for (const [item, q] of Object.entries(of)) if (!questions.some((x) => x.id === q)) goneSince[item] = prev?.goneSince[item] ?? at;
  return { questions, at, of, goneSince, asked };
}

/** The notices whose question is answered, wherever that was. */
export function overItems(r: AskRead): string[] {
  return Object.entries(r.goneSince).flatMap(([item, since]) => (r.at - since >= OVER_MS ? [item] : []));
}
