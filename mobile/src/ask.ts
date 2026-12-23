import type { InboxItem, Question } from './api';
import { visible, visibleParts } from './visible';

/** A permission question of Claude's as a card shows it. A wrong "Allow" runs a command on the owner's computer, so
 * every rule of the card is here, apart from its looks, and in doubt nothing can be allowed. */

export interface Field { name: string; text: string }
/** `more`: what else is in it, by name. */
export interface Option { label: string; description: string; preview: string; more: Field[] }
export interface Choice { question: string; header: string; several: boolean; options: Option[]; more: Field[] }

export type What =
  | { kind: 'command'; command: string; description: string | null; more: Field[] }
  | { kind: 'change'; file: string; before: string; after: string; more: Field[] }
  | { kind: 'write'; file: string; content: string; more: Field[] }
  | { kind: 'plan'; plan: string; more: Field[] }
  | { kind: 'options'; questions: Choice[]; more: Field[] }
  | { kind: 'fields'; fields: Field[] };
/** `allow` false: what would have to be read first is not there. */
export type Ask = What & { allow: boolean };

const isText = (v: unknown): v is string => typeof v === 'string';

function fieldsOf(input: Record<string, unknown>, shown: string[] = []): Field[] {
  return Object.entries(input).filter(([name]) => !shown.includes(name))
    .map(([name, v]) => ({ name, text: isText(v) ? v : JSON.stringify(v, null, 2) }));
}

/** The fields of `of` among `names` that are what they should be, so that a card has a place for them. */
const fitting = (of: Record<string, unknown>, names: string[], fits: (v: unknown) => boolean) => names.filter((n) => fits(of[n]));

function choicesOf(input: Record<string, unknown>): Choice[] | null {
  if (!Array.isArray(input.questions) || input.questions.length === 0) return null;
  const out: Choice[] = [];
  for (const q of input.questions as Record<string, unknown>[]) {
    if (!isText(q?.question) || !Array.isArray(q.options)) return null;
    const options = (q.options as Record<string, unknown>[]).map((o) => (isText(o?.label) && o.label.trim() !== ''
      ? { label: o.label, description: isText(o.description) ? o.description : '', preview: isText(o.preview) ? o.preview : '',
        more: fieldsOf(o, ['label', ...fitting(o, ['description', 'preview'], isText)]) } : null));
    if (options.includes(null)) return null;
    out.push({ question: q.question, header: isText(q.header) ? q.header : '', several: q.multiSelect === true, options: options as Option[],
      more: fieldsOf(q, ['question', 'options', ...fitting(q, ['header'], isText), ...fitting(q, ['multiSelect'], (v) => typeof v === 'boolean')]) });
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
    if (questions) return { kind: 'options', questions, more: fieldsOf(i, ['questions']), allow: true };
  }
  return { kind: 'fields', fields: fieldsOf(i), allow: tool !== 'AskUserQuestion' && tool !== 'ExitPlanMode' };
}

/** The most pieces, marked and not, that one question is drawn in: each further one would only slow the phone down. */
export const MAX_MARKS = 2000;

function textsOf(ask: Ask): string[] {
  const of = (fields: Field[]) => fields.flatMap((f) => [f.name, f.text]);
  switch (ask.kind) {
    case 'command': return [ask.command, ask.description ?? '', ...of(ask.more)];
    case 'change': return [ask.file, ask.before, ask.after, ...of(ask.more)];
    case 'write': return [ask.file, ask.content, ...of(ask.more)];
    case 'plan': return [ask.plan, ...of(ask.more)];
    case 'options': return [...ask.questions.flatMap((q) => [q.header, q.question, ...of(q.more), ...q.options.flatMap((o) => [o.label, o.description, o.preview, ...of(o.more)])]), ...of(ask.more)];
    case 'fields': return of(ask.fields);
  }
}

/** Whether so much of it is hidden characters that they can not all be marked as such. */
export function unreadable(ask: Ask): boolean {
  let n = 0;
  return textsOf(ask).some((t) => (n += visibleParts(t).length - 1) > MAX_MARKS);
}

/** Text from outside that could be written like words of the app: on one line, spelled out, and not long. */
export function oneLine(text: string, most: number): { text: string; whole: boolean } {
  const all = Array.from(visible(text.replace(/\n/g, '\\n').replace(/\t/g, '\\t')));
  return all.length <= most ? { text: all.join(''), whole: true } : { text: `${all.slice(0, most).join('')}…`, whole: false };
}

export const toolName = (tool: string) => oneLine(tool, 60);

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
  /** `offer`: it could be allowed here, if nothing of the moment is in the way. `terminal`: the way there is offered. */
  | { kind: 'open'; ask: Ask; allow: boolean; offer: boolean; deny: boolean; busy: boolean; note: string | null; terminal: boolean };

export const TERMINAL_ONLY = 'Only in the terminal now.';
export const TOO_LONG = 'Too long to show here: this is only a part of it. Allow it in the terminal.';

/** What the card shows and allows. `readAt`: when the reading that listed the question began, so what the phone did
 * after that is not in it yet. `unreadable`: what the function of that name says of it. */
export function cardOf(q: Question, { unlocked, given, readAt, unreadable: blurred = false }: { unlocked: boolean; given: Given | undefined; readAt: number; unreadable?: boolean }): CardView {
  const mine = given && (given.kind === 'sending' || given.at >= readAt) ? given : undefined;
  if (mine?.kind === 'answered' || (mine?.kind === 'refused' && mine.reason === 'already_answered')) return { kind: 'gone' };
  if (!unlocked) return { kind: 'locked', note: mine?.kind === 'refused' ? mine.text : null };
  if (q.input === null) return { kind: 'loading' };
  const ask = askOf(q.tool, q.input);
  const closed = !q.answerable || (mine?.kind === 'refused' && mine.reason === 'terminal_only');
  const cut = q.cut || (mine?.kind === 'refused' && mine.reason === 'cut');
  const shown = ask.allow && !blurred;
  const still = !closed && mine?.kind !== 'sending' && mine?.kind !== 'unknown';
  const note = mine?.kind === 'unknown' ? 'It is not known whether your answer arrived. Asking the computer…'
    : mine?.kind === 'refused' ? mine.text
    : closed ? TERMINAL_ONLY
    : cut ? TOO_LONG
    : blurred ? 'Too many hidden characters to show here. Deny it, or answer it in the terminal.'
    : !ask.allow ? 'This can not be shown here. Answer it in the terminal.'
    : given?.kind === 'unknown' ? 'Your answer may not have arrived: Claude still asks.' : null;
  return { kind: 'open', ask, allow: still && !cut && shown, deny: still, busy: mine?.kind === 'sending', note, offer: shown && !cut, terminal: closed || cut || !shown };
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

/** What the box measures that a text scrolls in; 0 is not known. */
export interface Box { view: number; content: number; offset: number; width?: number }
/** The box and its text report one after the other, in either order, so nothing counts until both have had their say. */
export const SETTLE_MS = 250;

/** The box after a report, and whether it lies differently now, so that nothing of it counts as seen. */
export function measured(box: Box, now: Partial<Box>): { box: Box; changed: boolean } {
  const other = (['view', 'content', 'width'] as const).some((k) => now[k] !== undefined && Math.abs(now[k] - (box[k] ?? 0)) >= 1);
  return other ? { box: { ...box, ...now }, changed: true } : { box: { ...box, offset: now.offset ?? box.offset }, changed: false };
}

/** The box once it has settled: a text that became shorter was scrolled back without a word. */
export function settled(box: Box): Box {
  return { ...box, offset: Math.max(0, Math.min(box.offset, box.content - box.view)) };
}

/** One reading of a terminal's questions, and the notices in the inbox that are of them. A notice does not name its
 * question, and stays in the inbox after the answer until Claude's next reply, so the phone puts it away. */
export interface AskRead {
  questions: Question[];
  at: number;
  /** The question of a notice, by time. It only spares the notice a line of its own. */
  of: Record<string, string>;
  /** Since which reading no question at all has been open, by notice: for those that a question was once listed for. */
  goneSince: Record<string, number>;
  /** When each question was asked and each notice came, also of those that are over: they are not of another one. */
  asked: Record<string, string>;
  came: Record<string, string>;
}

/** A notice is made as its question arrives. Claude Code's own late one comes some seconds after a question that nobody listed. */
const BEFORE_MS = 2000;
const AFTER_MS = 4500;
/** The computer lists a question again if nobody took its answer for five seconds. */
const OVER_MS = 6000;

/** `reached`: when each notice came to this phone. A reading begun before that says nothing about it. */
export function readAsks(prev: AskRead | undefined, questions: Question[], items: InboxItem[], at: number, reached: Record<string, number> = {}): AskRead {
  if (prev && at < prev.at) return prev;
  const notices = items.filter((i) => i.kind === 'permission');
  const asked = { ...prev?.asked, ...Object.fromEntries(questions.map((q) => [q.id, q.at])) };
  const came = { ...prev?.came, ...Object.fromEntries(notices.map((i) => [i.id, i.created_at])) };
  const pairs = Object.entries(came).flatMap(([i, made]) => Object.entries(asked).map(([q, when]) => ({ i, q, late: Date.parse(made) - Date.parse(when) })))
    .filter((p) => p.late >= -BEFORE_MS && p.late <= AFTER_MS).sort((a, b) => Math.abs(a.late) - Math.abs(b.late));
  const all: Record<string, string> = {};
  const taken = new Set<string>();
  for (const { i, q } of pairs) if (!all[i] && !taken.has(q)) { all[i] = q; taken.add(q); }
  const of = Object.fromEntries(notices.flatMap((i) => (all[i.id] ? [[i.id, all[i.id]]] : [])));
  const goneSince: Record<string, number> = {};
  if (questions.length === 0) {
    for (const i of Object.keys(of)) {
      const since = prev?.goneSince[i] ?? (at >= (reached[i] ?? Infinity) ? at : undefined);
      if (since !== undefined) goneSince[i] = since;
    }
  }
  return { questions, at, of, goneSince, asked, came };
}

/** The notices to put away: nothing is asked in their terminal any more, and has not been for some seconds. One whose
 * question was never listed stays, since then the computer cannot tell whether Claude still waits. */
export function overItems(r: AskRead): string[] {
  return Object.entries(r.goneSince).flatMap(([item, since]) => (r.at - since >= OVER_MS ? [item] : []));
}
