import type { ChatFrame, ChatItem, ChatPage, ChatState } from './agentChatApi';

/** One chat as the phone knows it: `web/src/lib/chatState.ts`, copied, as the two are under other licences. */
export interface ChatViewState {
  /** Null until the first snapshot. */
  state: ChatState | null;
  items: ChatItem[];
  /** Whether there are items before these. */
  earlier: boolean;
}

export const EMPTY_VIEW: ChatViewState = { state: null, items: [], earlier: false };

export function reduce(view: ChatViewState, frame: ChatFrame): ChatViewState {
  switch (frame.f) {
    case 'snapshot': {
      const before = frame.earlier ? stillJoins(view, frame.items) : null;
      return {
        state: frame.state,
        items: before ? [...before, ...frame.items] : frame.items,
        earlier: before ? view.earlier : frame.earlier,
      };
    }
    case 'state':
      return { ...view, state: frame.state };
    case 'item':
      return { ...view, items: put(view.items, frame.item) };
    case 'piece': {
      const item = view.items.find(each => each.id === frame.id);
      if (item?.t !== 'reply') return view;
      return { ...view, items: put(view.items, { ...item, text: item.text + frame.text }) };
    }
    // A newer server may send a kind that is not known here.
    default:
      return view;
  }
}

function put(items: ChatItem[], item: ChatItem): ChatItem[] {
  return items.some(each => each.id === item.id)
    ? items.map(each => (each.id === item.id ? item : each))
    : [...items, item];
}

/** The items that stand right before a new snapshot, without a hole. Null if
 * there are none, or if one of them ended while this phone was away: how is
 * then known only to the server. */
function stillJoins(view: ChatViewState, snapshot: ChatItem[]): ChatItem[] | null {
  const start = firstLasting(snapshot);
  const place = view.items.findIndex(item => item.id === start);
  if (start === null || place === -1) return null;
  const known = new Set(snapshot.map(item => item.id));
  const before = view.items.slice(0, place).filter(item => !known.has(item.id));
  return before.every(isOver) ? before : null;
}

function isOver(item: ChatItem): boolean {
  if (item.t === 'reply' || item.t === 'action') return item.done;
  return item.t !== 'question' || item.question.state !== 'open';
}

/** Only a reply's or an action's id is the same in the session's own file. */
function firstLasting(items: ChatItem[]): string | null {
  return items.find(item => item.t === 'reply' || item.t === 'action')?.id ?? null;
}

/** What to ask for earlier items by. */
export function oldest(view: ChatViewState): string | null {
  return firstLasting(view.items.filter(item => !('unplaced' in item && item.unplaced)));
}

/** Puts the page that was asked for by `before` on top, unless the view has
 * moved on since. Of what stood before that one, it can lack open questions,
 * what has no place in the session's own file, and notes: those stay. The
 * owner's messages it has under other ids. */
export function addEarlier(view: ChatViewState, before: string, page: ChatPage): ChatViewState {
  if (oldest(view) !== before) return view;
  const place = view.items.findIndex(item => item.id === before);
  const ids = new Set(page.items.map(item => item.id));
  // A note may have another id there.
  const notes = new Set(page.items.map(item => (item.t === 'note' ? item.text : null)));
  const kept = view.items.filter((item, i) => {
    if (i >= place || item.t === 'question' && !isOver(item)) return true;
    if (ids.has(item.id)) return false;
    return item.t === 'note' ? !notes.has(item.text) : 'unplaced' in item && item.unplaced;
  });
  const known = new Set(kept.map(item => item.id));
  return { ...view, items: [...page.items.filter(item => !known.has(item.id)), ...kept], earlier: page.earlier };
}
