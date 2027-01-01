import type { ChatQuestion } from './agentChatApi';
import { askOf, type Ask, type Field } from './ask';
import { visibleParts, type Part } from './visible';

/** What a card draws of a question, and whether that is all of it. One function makes both, so that nothing can be
 * allowed that the card leaves out. */

/** `label`: the app's words. `name`: that of a field, from outside. */
export interface Block { label: string | null; name: Part[] | null; text: Part[]; large?: boolean }
export interface DrawnOption { label: Part[]; description: Part[]; preview: Part[]; more: Block[] }
export interface DrawnChoice { header: Part[]; question: Part[]; more: Block[]; options: DrawnOption[] }
/** `whole` false: something is left out, which is said where it stood. */
/** `title`, `folder` and `why`: only a chat's question has them. */
export interface Drawing { ask: Ask; whole: boolean; title: Part[] | null; folder: Part[] | null; why: Part[] | null; blocks: Block[]; choices: DrawnChoice[] }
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

/** `who`: the agent. `ask`: where it is not for `askOf` to say, as in a chat. */
export function drawingOf(tool: string, input: Record<string, unknown>, { ask = askOf(tool, input), who = 'Claude', title, folder, why }: {
  ask?: Ask; who?: string; title?: string; folder?: string; why?: string | null;
} = {}): Drawing {
  const page = pen();
  const draw = page.draw;
  // First, so that they are there whatever else is too much. A title and a folder stand on one line.
  const line = (text: string | undefined) => (text ? draw(text.replace(/\n/g, '\\n').replace(/\t/g, '\\t')) : null);
  const heading = line(title);
  const runsIn = line(folder);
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
  blocks.push(...fields(ask.kind === 'fields' ? ask.fields : ask.more));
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
