import { memo } from 'react';
import { Platform, Pressable, StyleSheet, Text, View } from 'react-native';
import type { ActionItem, ChatState, NoteItem, ReplyItem, UserItem } from './agentChatApi';
import { ClosedQuestion } from './ChatQuestionCard';
import { actionLine, cut, inputText, resultText, stepsLine, type Row } from './chatItems';
import { Markdown } from './Markdown';
import { Button } from './parts';
import { useColors } from './theme';
import { visible } from './visible';

/** The rows of a chat of the dashboard. */

const OFFERS: Record<NonNullable<NoteItem['offer']>, string> = {
  sign_in: 'Sign in on the computer.', resume: 'Resume it on the computer.', terminal: 'Open it on the computer.',
};

interface Props {
  row: Row;
  agentName: string;
  /** What is unfolded, of the actions. */
  unfolded: ReadonlySet<string>;
  onToggle: (keys: string[], open: boolean) => void;
  onPlay: (reply: ReplyItem) => void;
  /** This reply is being fetched to be read. */
  fetching: boolean;
  /** The chat is over: a reply that is not done will not be. */
  over: boolean;
  /** The chat is gone: nothing of it can be asked for. */
  gone: boolean;
  background: ChatState['background'];
}

export const ChatRow = memo(function ChatRow({ row, agentName, unfolded, onToggle, onPlay, fetching, over, gone, background }: Props) {
  const colors = useColors();
  switch (row.kind) {
    case 'user':
      return <Own item={row.item} />;
    case 'reply':
      return (
        <View style={styles.reply}>
          <Markdown text={row.item.text} document copy={row.item.done || over} />
          {row.item.done && !gone && <View style={styles.buttons}><Button title="Play" busy={fetching} onPress={() => onPlay(row.item)} /></View>}
        </View>
      );
    case 'note':
      return (
        <View style={styles.note}>
          <Text selectable style={[styles.text, { color: colors.muted }]}>{row.item.text}</Text>
          {row.item.offer && OFFERS[row.item.offer] && <Text style={[styles.text, { color: colors.muted }]}>{OFFERS[row.item.offer]}</Text>}
        </View>
      );
    case 'question':
      return <ClosedQuestion question={row.item.question} agentName={agentName} />;
    case 'running':
      return <Action action={row.action} open={unfolded.has(`a:${row.action.id}`)} onToggle={onToggle} background={background} />;
    case 'steps': {
      // By the actions, not by the row: a run that others join stays open.
      const keys = row.actions.map((a) => `g:${a.id}`);
      // Also open where one of them was, as one opened while it ran and then folded in.
      const own = row.actions.map((a) => `a:${a.id}`);
      const open = [...keys, ...own].some((k) => unfolded.has(k));
      return (
        <View style={styles.steps}>
          <Fold label={stepsLine(row.actions)} open={open} onPress={() => onToggle(open ? [...keys, ...own] : keys, !open)} />
          {open && row.actions.map((a) => <Action key={a.id} action={a} open={unfolded.has(`a:${a.id}`)} onToggle={onToggle} background={background} />)}
        </View>
      );
    }
  }
}, sameRow);

/** A piece of one reply must not draw the others again: the view keeps the items that did not change. */
function sameRow(a: Props, b: Props): boolean {
  if (a.row.kind !== b.row.kind || a.over !== b.over || a.gone !== b.gone || a.agentName !== b.agentName || a.onPlay !== b.onPlay || a.fetching !== b.fetching) return false;
  if (a.row.kind === 'steps' || a.row.kind === 'running') {
    if (a.unfolded !== b.unfolded || a.background !== b.background) return false;
  }
  if (a.row.kind === 'steps') {
    const other = (b.row as typeof a.row).actions;
    return a.row.actions.length === other.length && a.row.actions.every((x, i) => x === other[i]);
  }
  if (a.row.kind === 'running') return a.row.action === (b.row as typeof a.row).action;
  return a.row.item === (b.row as typeof a.row).item;
}

function Own({ item }: { item: UserItem }) {
  const colors = useColors();
  return (
    <View style={[styles.own, { backgroundColor: colors.card }]}>
      {item.from === 'eyeball' && <Text style={[styles.small, { color: colors.muted }]}>From Eyeball</Text>}
      {item.text.trim() !== '' && <Text selectable style={[styles.text, { color: colors.text }]}>{item.text}</Text>}
      {item.files?.map((f, i) => <Text key={i} numberOfLines={1} ellipsizeMode="middle" style={[styles.small, { color: colors.muted }]}>{`File: ${visible(f.name)}`}</Text>)}
    </View>
  );
}

function Fold({ label, open, onPress, tone = 'muted' }: { label: string; open: boolean; onPress: () => void; tone?: 'muted' | 'error' }) {
  const colors = useColors();
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ expanded: open }} style={styles.fold}>
      <Text style={[styles.small, { color: colors.muted }]}>{open ? '▾' : '▸'}</Text>
      <Text numberOfLines={2} style={[styles.foldText, { color: colors[tone] }]}>{label}</Text>
    </Pressable>
  );
}

/** One action: its line, and on a tap all that it was given and what came of it. */
function Action({ action, open, onToggle, background }: { action: ActionItem; open: boolean; onToggle: Props['onToggle']; background: ChatState['background'] }) {
  const state = !action.done ? 'Still running' : action.denied ? 'Denied' : action.failed ? 'Failed' : null;
  return (
    <View style={styles.action}>
      <Fold label={[actionLine(action), state].filter(Boolean).join(', ')} open={open} tone={action.failed ? 'error' : 'muted'}
        onPress={() => onToggle([`a:${action.id}`], !open)} />
      {open && (
        <>
          <Given text={inputText(action)} />
          <Given text={resultText(action, background)} />
        </>
      )}
    </View>
  );
}

function Given({ text }: { text: string }) {
  const colors = useColors();
  const shown = cut(text);
  if (shown.text === '') return null;
  return (
    <View style={[styles.box, { borderColor: colors.border, backgroundColor: colors.card }]}>
      <Text selectable style={[styles.mono, { color: colors.text }]}>{shown.text}</Text>
      {shown.cut && <Text style={[styles.text, { color: colors.muted }]}>Cut here. The whole is on the computer.</Text>}
    </View>
  );
}

const styles = StyleSheet.create({
  text: { fontSize: 16, lineHeight: 23 },
  small: { fontSize: 13 },
  own: { alignSelf: 'flex-end', maxWidth: '88%', borderRadius: 14, paddingHorizontal: 14, paddingVertical: 10, gap: 2 },
  reply: { gap: 8 },
  buttons: { flexDirection: 'row' },
  note: { gap: 2 },
  steps: { gap: 2 },
  fold: { minHeight: 44, flexDirection: 'row', alignItems: 'center', gap: 8 },
  foldText: { flex: 1, minWidth: 0, fontSize: 15 },
  action: { paddingLeft: 12, gap: 6 },
  box: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 8, padding: 10, gap: 6 },
  mono: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 13, lineHeight: 19 },
});
