import type { ChatQuestion } from './agentChatApi';
import { askOf, cardOf, fieldsAsk, optionsAsk, planAsk, type Ask, type CardView, type Given } from './ask';
import { drawingOf, type Drawing, type FileChange } from './drawing';
import { visible } from './visible';

/** A question of a chat's as its card shows it. The rules are those of ask.ts; here is what a chat's question is. In
 * doubt nothing can be allowed. */

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);

const inputOf = (q: ChatQuestion): Record<string, unknown> => (isObject(q.input) ? q.input : { input: q.input });

/** The answers go by the text of an option. */
const distinct = (ask: Ask | null) => ask?.kind !== 'options'
  || ask.questions.every((c) => new Set(c.options.map((o) => o.label)).size === c.options.length);

/** By its kind, whatever the tool is called. */
export function chatAskOf(q: ChatQuestion): Ask {
  const input = inputOf(q);
  const known = isObject(q.input) && (q.folder === undefined || typeof q.folder === 'string') && (q.why === null || typeof q.why === 'string') && typeof q.title === 'string';
  let ask: Ask | null = null;
  if (q.kind === 'choice') ask = optionsAsk(input, true);
  else if (q.kind === 'plan') ask = planAsk(input);
  // A permission by these names would be taken for a plan or a choice.
  else if (q.kind === 'permission' && q.tool !== 'ExitPlanMode' && q.tool !== 'AskUserQuestion') ask = askOf(q.tool, input);
  return ask && known && distinct(ask) ? ask : fieldsAsk(input, false);
}

/** As the server's `codex_items.py` makes one: change them together. */
function isChange(v: unknown): v is FileChange {
  return isObject(v) && Object.keys(v).every((k) => ['path', 'kind', 'diff', 'moved_to'].includes(k))
    && typeof v.path === 'string' && typeof v.diff === 'string' && ['add', 'delete', 'update'].includes(v.kind as string)
    && (v.moved_to === undefined || typeof v.moved_to === 'string');
}

/** The changes of a Patch; null where not all of them are known in full, which are then shown field by field. */
export function patchOf({ tool, input }: { tool: string; input: unknown }): FileChange[] | null {
  const changes = tool === 'Patch' && isObject(input) ? input.changes : null;
  return Array.isArray(changes) && changes.length > 0 && changes.every(isChange) ? changes : null;
}

export function chatDrawing(q: ChatQuestion, agentName: string): Drawing {
  const text = (v: unknown) => (typeof v === 'string' ? v : undefined);
  let ask = chatAskOf(q);
  // The server drops them on approval. Last, so that the words about them stand under them.
  const prompts = (f: { name: string }) => Number(f.name === 'allowedPrompts');
  const asksMore = ask.kind === 'plan' && ask.more.some(prompts);
  if (ask.kind === 'plan') ask = { ...ask, more: [...ask.more].sort((a, b) => prompts(a) - prompts(b)) };
  const drawing = drawingOf(q.tool, inputOf(q), { ask, who: agentName, title: text(q.title), folder: text(q.folder), why: text(q.why), changes: ask.kind === 'fields' ? patchOf(q) : null });
  if (asksMore) drawing.blocks.push({ label: 'Approving the plan does not allow these.', name: null, text: [] });
  return drawing;
}

/** What a yes to a permission is called: it says so where it lasts longer than this once. */
export function allowWords(q: ChatQuestion): string {
  // As the server's `codex_questions.py` makes these: change them together.
  if (q.tool === 'Permissions') return 'Allow until this turn ends';
  return isObject(q.input) && 'also asks for, until this session ends' in q.input ? 'Allow until this session ends' : 'Allow once';
}

/** As `cardOf`. Only an open question has a card, and it is answered on the phone or on the computer. */
export function chatCardOf(q: ChatQuestion, { unlocked, given, readAt, drawing, agentName }: {
  unlocked: boolean; given: Given | undefined; readAt: number; drawing: Drawing; agentName: string;
}): CardView {
  if (q.state !== 'open') return { kind: 'gone' };
  const words = {
    tooMuch: 'Too much to show here, so a part is left out. Deny it, or allow it on the computer.',
    cannot: 'This can not be shown here. Answer it on the computer.',
    still: `Your answer may not have arrived: ${agentName} still asks.`,
  };
  const card = cardOf({ input: inputOf(q), cut: false, answerable: true }, { unlocked, given, readAt, drawing, words });
  if (card.kind !== 'open') return card;
  // Why there is no yes is said also beside what became of an answer.
  const why = !drawing.whole ? words.tooMuch : !drawing.ask.allow ? words.cannot : null;
  return !why || card.note === why ? card : { ...card, note: card.note ? `${card.note} ${why}` : why };
}

/** The names of the modes, as the server's `agentchat/claude.py` and `codex.py` have them: change them together. */
const MODES = new Map([
  ['default', 'Asks first'], ['acceptEdits', 'Accepts edits'], ['plan', 'Plans'], ['auto', 'Automatic'],
  ['workspace', 'Works in this repo'], ['read-only', 'Reads only'],
]);

export const modeName = (mode: string) => MODES.get(mode) ?? visible(mode);

/** What became of a question that is over, in short, in the words of the dashboard. */
export function outcomeOf(q: ChatQuestion): string {
  const { kind, state, answer } = q;
  if (state === 'answered' && answer) {
    const plan = kind === 'plan';
    switch (answer.answer) {
      case 'deny': return (plan ? 'Kept planning' : 'Denied') + (answer.reason ? `: ${answer.reason}` : '');
      case 'always': return 'Always allowed';
      case 'allow':
        if (answer.answers) return Object.values(answer.answers).join('; ');
        return plan ? 'Approved' : allowWords(q).replace('Allow', 'Allowed');
    }
  }
  return 'No longer asked';
}
