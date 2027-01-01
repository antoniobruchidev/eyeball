import type { ChatQuestion } from './agentChatApi';
import { askOf, type Ask, type Field } from './ask';
import { visibleParts, type Part } from './visible';

/** What a card draws of a question, and whether that is all of it. One function makes both, so that nothing can be
 * allowed that the card leaves out. */

/** `label`: the app's words. `name`: that of a field, from outside. */
/** `lines`: a change of a file, of which each line stands by itself. */
export interface Block { label: string | null; name: Part[] | null; text: Part[]; large?: boolean; lines?: boolean }
export interface DrawnOption { label: Part[]; description: Part[]; preview: Part[]; more: Block[] }
export interface DrawnChoice { header: Part[]; question: Part[]; more: Block[]; options: DrawnOption[] }
/** `whole` false: something is left out, which is said where it stood. */
/** `title`, `folder` and `why`: only a chat's question has them. */
export interface Drawing { ask: Ask; whole: boolean; title: Part[] | null; folder: Part[] | null; why: Part[] | null; blocks: Block[]; choices: DrawnChoice[] }
/** What Codex does to one file. `diff` is the text of a file that is new or deleted, and a unified diff of any other. */
export interface FileChange { path: string; kind: 'add' | 'delete' | 'update'; moved_to?: string; diff: string }
export const DONE_TO = { add: 'New file', delete: 'Deleted file', update: 'Changed file' };
const SIGN = { add: '+ ', delete: '- ', update: '' };

/** The lines of a file's change, each with its sign. */
export function changeLines({ kind, diff }: FileChange): string {
  return diff.replace(/\n$/, '').split('\n').map((l) => SIGN[kind] + l).join('\n');
}
export interface DrawnRules { rules: Part[][]; saved: Part[]; whole: boolean }

/** The most pieces of one card, marked and not. Each more would only slow the phone down. An
 * honest file reaches it too: every line end of Windows is two. */
export const MAX_PIECES = 2000;
const REST: Part = { text: '[The rest is not shown]', mark: true };
/** A name that fits its line on every screen and can not be taken for anything else. */
const PLAIN_NAME = /^[A-Za-z]{1,20}$/;

export const textOf = (parts: Part[]) => parts.map((p) => p.text).join('');

/** Draws texts until the pieces of one card are used up. */
function pen() {
  let room = MAX_PIECES;
  const of = {
    whole: true,
    draw(text: string): Part[] {
      const parts = visibleParts(text);
      if (parts.length <= room) { room -= parts.length; return parts; }
      const some = parts.slice(0, room);
      room = 0;
      of.whole = false;
      return [...some, REST];
    },
  };
  return of;
}

/** `who`: the agent. `ask`: where it is not for `askOf` to say, as in a chat. `changes`: those of a chat's `Patch`, which
 * are drawn as files and lines in place of their field. */
export function drawingOf(tool: string, input: Record<string, unknown>, { ask = askOf(tool, input), who = 'Claude', title, folder, why, changes }: {
  ask?: Ask; who?: string; title?: string; folder?: string; why?: string | null; changes?: FileChange[] | null;
} = {}): Drawing {
  const page = pen();
  const draw = page.draw;
  // First, so that they are there whatever else is too much. A title and a folder stand on one line.
  const line = (text: string) => text.replace(/\n/g, '\\n').replace(/\t/g, '\\t');
  const heading = title ? draw(line(title)) : null;
  const runsIn = folder ? draw(line(folder)) : null;
  const reason = why ? draw(why) : null;
  const said = (label: string | null, text: string): Block => ({ label, name: null, text: draw(text) });
  const fields = (list: Field[]): Block[] => list.map((f) => ({ label: null, name: draw(f.name), text: draw(f.text) }));
  const blocks = PLAIN_NAME.test(tool) ? [] : [said('The whole name of the tool', tool)];
  let choices: DrawnChoice[] = [];
  switch (ask.kind) {
    case 'command':
      blocks.push({ ...said(null, ask.command), large: true });
      if (ask.description !== null) blocks.push(said(`${who} says about it`, ask.description));
      break;
    case 'change':
      blocks.push(said('Changes the file', ask.file), said('Takes out', ask.before), said(ask.after === '' ? 'Puts in nothing' : 'Puts in', ask.after));
      break;
    case 'write':
      blocks.push(said('Writes the file', ask.file), said(ask.content === '' ? 'Leaves it empty' : 'Puts in', ask.content));
      break;
    case 'plan':
      blocks.push(said(null, ask.plan));
      break;
    case 'options':
      choices = ask.questions.map((q) => ({
        header: draw(q.header), question: draw(q.question), more: fields(q.more),
        options: q.options.map((o) => ({ label: draw(o.label), description: draw(o.description), preview: draw(o.preview), more: fields(o.more) })),
      }));
      break;
    case 'fields':
      if (ask.fields.length === 0) blocks.push(said('It says nothing more about it.', ''));
  }
  for (const c of changes ?? []) {
    blocks.push(said(DONE_TO[c.kind], line(c.path)));
    if (c.moved_to !== undefined) blocks.push(said('Moved to', line(c.moved_to)));
    if (c.diff === '') blocks.push(said(c.kind === 'update' ? 'No line is changed.' : 'An empty file.', ''));
    else blocks.push({ ...said(null, changeLines(c)), lines: true });
  }
  const rest = ask.kind === 'fields' ? ask.fields : ask.more;
  blocks.push(...fields(changes ? rest.filter((f) => f.name !== 'changes') : rest));
  return { ask, whole: page.whole, title: heading, folder: runsIn, why: reason, blocks, choices };
}

/** What "always" would set. Null if it is not clearly that, so that there is no such button. */
export function rulesOf(always: ChatQuestion['always'] | undefined): DrawnRules | null {
  const { rules, saved } = always ?? {};
  if (!Array.isArray(rules) || rules.length === 0 || !rules.every((r) => typeof r === 'string' && r.trim() !== '') || typeof saved !== 'string') return null;
  const page = pen();
  const drawn = { saved: page.draw(saved), rules: rules.map(page.draw) };
  return { ...drawn, whole: page.whole };
}
