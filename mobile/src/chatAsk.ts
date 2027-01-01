import type { ChatQuestion } from './agentChatApi';
import { askOf, cardOf, fieldsAsk, optionsAsk, planAsk, type Ask, type CardView, type Given } from './ask';
import { drawingOf, type Drawing } from './drawing';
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
  const known = isObject(q.input) && (q.folder === undefined || typeof q.folder === 'string') && (q.why === null || typeof q.why === 'string');
  let ask: Ask | null = null;
  if (q.kind === 'choice') ask = optionsAsk(input, true);
  else if (q.kind === 'plan') ask = planAsk(input);
  // A permission by these names would be taken for a plan or a choice.
  else if (q.kind === 'permission' && q.tool !== 'ExitPlanMode' && q.tool !== 'AskUserQuestion') ask = askOf(q.tool, input);
  return ask && known && distinct(ask) ? ask : fieldsAsk(input, false);
}

export function chatDrawing(q: ChatQuestion, agentName: string): Drawing {
  const text = (v: unknown) => (typeof v === 'string' ? v : undefined);
  return drawingOf(q.tool, inputOf(q), { ask: chatAskOf(q), who: agentName, folder: text(q.folder), why: text(q.why) });
}

/** As `cardOf`. Only an open question has a card, and it is answered on the phone or on the computer. */
export function chatCardOf(q: ChatQuestion, { unlocked, given, readAt, drawing, agentName }: {
  unlocked: boolean; given: Given | undefined; readAt: number; drawing: Drawing; agentName: string;
}): CardView {
  if (q.state !== 'open') return { kind: 'gone' };
  return cardOf({ input: inputOf(q), cut: false, answerable: true }, {
    unlocked, given, readAt, drawing,
    words: {
      tooMuch: 'Too much to show here, so a part is left out. Deny it, or allow it on the computer.',
      cannot: 'This can not be shown here. Answer it on the computer.',
      still: `Your answer may not have arrived: ${agentName} still asks.`,
    },
  });
}

/** The names of the modes, as the server's `agentchat/claude.py` and `codex.py` have them: change them together. */
const MODES = new Map([
  ['default', 'Asks first'], ['acceptEdits', 'Accepts edits'], ['plan', 'Plans'], ['auto', 'Automatic'],
  ['workspace', 'Works in this repo'], ['read-only', 'Reads only'],
]);

export const modeName = (mode: string) => MODES.get(mode) ?? visible(mode);

/** What became of a question that is over, in short, in the words of the dashboard. */
export function outcomeOf({ kind, state, answer }: ChatQuestion): string {
  if (state === 'answered' && answer) {
    const plan = kind === 'plan';
    switch (answer.answer) {
      case 'deny': return (plan ? 'Kept planning' : 'Denied') + (answer.reason ? `: ${answer.reason}` : '');
      case 'always': return 'Always allowed';
      case 'allow':
        if (answer.answers) return Object.values(answer.answers).join('; ');
        return plan ? 'Approved' : 'Allowed once';
    }
  }
  return 'No longer asked';
}
