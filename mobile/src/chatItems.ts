import type { ActionItem, ChatItem } from './agentChatApi';
import type { InboxItem } from './api';
import { oneLine } from './ask';
import { firstLine } from './chat';
import { patchOf } from './chatAsk';
import type { ChatViewState } from './chatView';
import { changeLines, DONE_TO } from './drawing';
import { visible } from './visible';

/** What the list of a chat shows, and the words of it. */

type Of<T extends ChatItem['t']> = Extract<ChatItem, { t: T }>;

export type Row =
  | { kind: 'user'; id: string; item: Of<'user'> }
  | { kind: 'reply'; id: string; item: Of<'reply'> }
  | { kind: 'note'; id: string; item: Of<'note'> }
  | { kind: 'question'; id: string; item: Of<'question'> }
  /** Finished actions in a row, folded. */
  | { kind: 'steps'; id: string; actions: ActionItem[] }
  | { kind: 'running'; id: string; action: ActionItem };

/** The items in order, the newest at the end. An open question is not among them: it stands at the field. An item of a
 * kind that is not known here is skipped. */
export function rowsOf(view: ChatViewState): Row[] {
  const rows: Row[] = [];
  for (const item of view.items) {
    switch (item.t) {
      case 'action': {
        const last = rows.at(-1);
        if (!item.done) rows.push({ kind: 'running', id: item.id, action: item });
        else if (last?.kind === 'steps') {
          last.actions.push(item);
          // By the last, so that the row stays the same one when a page of earlier actions joins it.
          last.id = `steps ${item.id}`;
        } else rows.push({ kind: 'steps', id: `steps ${item.id}`, actions: [item] });
        break;
      }
      case 'user': rows.push({ kind: 'user', id: item.id, item }); break;
      case 'reply': rows.push({ kind: 'reply', id: item.id, item }); break;
      case 'note': rows.push({ kind: 'note', id: item.id, item }); break;
      case 'question':
        if (item.question.state !== 'open') rows.push({ kind: 'question', id: item.id, item });
    }
  }
  return rows;
}

export function stepsLine(actions: ActionItem[]): string {
  const failed = actions.filter((a) => a.failed && !a.denied).length;
  const denied = actions.filter((a) => a.denied).length;
  return [`${actions.length} ${actions.length === 1 ? 'step' : 'steps'}`, failed && `${failed} failed`, denied && `${denied} denied`].filter(Boolean).join(', ');
}

export function actionLine({ tool, input }: ActionItem): string {
  const given = [input?.command, input?.file_path, input?.pattern].find((v) => typeof v === 'string') as string | undefined;
  const name = oneLine(tool, 60).text;
  return given ? `${name}: ${oneLine(given, 80).text}` : name;
}

const plain = (text: string) => visible(text.replace(/\r\n/g, '\n'));

const named = ([name, value]: [string, unknown]) => {
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
  return `${name}:${text.includes('\n') ? '\n' : ' '}${text}`;
};

/** All that the tool was given, as text. */
export function inputText(action: ActionItem): string {
  const input = action.input ?? {};
  const changes = patchOf(action);
  const { command, changes: _, ...rest } = input;
  if (changes) {
    const files = changes.map((c) => [`${DONE_TO[c.kind]}: ${c.path}`, c.moved_to && `Moved to: ${c.moved_to}`, c.diff && changeLines(c)].filter(Boolean).join('\n'));
    return plain([...files, ...Object.entries(rest).map(named)].join('\n'));
  }
  if (action.tool === 'Bash' && typeof command === 'string') return plain([command, ...Object.entries(rest).map(named)].join('\n'));
  return plain(Object.entries(input).map(named).join('\n'));
}

export function resultText(action: ActionItem, background: { id: string }[] = []): string {
  if (action.result) return plain(action.result);
  if (!action.done) return 'Still running.';
  if (action.denied) return 'Was not run.';
  if (action.result === '') return 'No output.';
  return background.some((b) => b.id === action.id) ? 'Goes on in the background.' : 'Did not finish.';
}

/** The most of an input or a result that the phone shows. */
export const CUT_AT = 20_000;

export function cut(text: string): { text: string; cut: boolean } {
  if (text.length <= CUT_AT) return { text, cut: false };
  // Not between the two halves of a character.
  const code = text.charCodeAt(CUT_AT - 1);
  return { text: text.slice(0, code >= 0xd800 && code < 0xdc00 ? CUT_AT - 1 : CUT_AT), cut: true };
}

/** Which reply each reply notice of the inbox is (reply's id to notice's): the newest with the same first line. A
 * notice has the whole text of its reply, and the two do not name each other. */
export function noticesOf(items: ChatItem[], notices: InboxItem[]): Map<string, string> {
  const out = new Map<string, string>();
  const replies = items.filter((i): i is Of<'reply'> => i.t === 'reply' && i.done).reverse();
  const newest = notices.filter((n) => n.kind === 'reply').sort((a, b) => (Date.parse(b.created_at) || 0) - (Date.parse(a.created_at) || 0));
  for (const n of newest) {
    const reply = replies.find((r) => !out.has(r.id) && firstLine(r.text) === n.first_line);
    if (reply) out.set(reply.id, n.id);
  }
  return out;
}
