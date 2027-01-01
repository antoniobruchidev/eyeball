import { router } from 'expo-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FlatList, ScrollView, StyleSheet, Text, TextInput, useWindowDimensions, View } from 'react-native';
import { sendMessage, spokenReply, stopChat, takeBack, type ChatState, type ReplyItem } from './agentChatApi';
import { notSent } from './agentChats';
import { ApiError, describeError, isApiError, type InboxItem } from './api';
import { ChatQuestionCard } from './ChatQuestionCard';
import { ChatRow } from './ChatRows';
import { noticesOf, rowsOf, type Row } from './chatRows';
import { voiceOffReason } from './claudeButton';
import { ClaudeVoiceCard } from './ClaudeVoiceCard';
import { readDraft, sendOnce, useDraft, useSending, writeDraft } from './drafts';
import { KeyboardSpace } from './KeyboardSpace';
import { Button, Card, IconButton } from './parts';
import { PlayerPanel, useStayAwake } from './PlayerPanel';
import type { OpenRepo } from './RepoScreen';
import { stateLine } from './repoStatus';
import { repoHref } from './serverRoutes';
import { useServers } from './ServersContext';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import { draftField } from './typed';
import { unlockErrorText } from './unlockText';
import { useAgentChat } from './useAgentChat';
import { useClaudeVoice, useTerminalFlags } from './useClaudeVoice';
import { useFollowEnd } from './useFollowEnd';
import { useItemCards } from './useItemCards';
import { useReadAloud } from './useReadAloud';
import { SEEN, useSeen } from './useSeen';
import { visible } from './visible';

/** The computer takes 64 KB. */
const MAX_TEXT = 16_000;

type Entry = Row | { kind: 'notice'; id: string; item: InboxItem };

interface Props {
  repo: OpenRepo;
  /** The chat's id. */
  id: string;
  /** A reply of the inbox to open at. */
  item?: string;
}

/** One chat of the dashboard with Claude or Codex, followed live. It has to be given the chat's id as its key. */
export function AgentChatPage(props: Props) {
  const { repo, id } = props;
  const colors = useColors();
  const chat = useAgentChat(repo, id);
  const spoken = useClaudeVoice(repo);
  const known = useRef<string | undefined>(undefined);
  known.current = chat.view.state?.agent_name ?? repo.status.chats?.find((c) => c.id === id)?.agent_name ?? known.current;
  const name = known.current ?? 'The agent';
  const why = chat.refusal && unlockErrorText({ kind: chat.refusal });
  return (
    <>
      {/* With the lock all of the chat goes, also what was unfolded here. */}
      {chat.phase === 'locked' ? (
        <View style={styles.locked}>
          <Text style={[styles.name, { color: colors.text }]}>{name}</Text>
          {why && <Text accessibilityLiveRegion="polite" style={[styles.line, { color: colors.text }]}>{why}</Text>}
          <Button title="Unlock" tone="go" onPress={() => void spoken.unlock()} />
        </View>
      ) : <Conversation {...props} name={name} chat={chat} spoken={spoken} />}
      {spoken.sheet}
    </>
  );
}

function Conversation({ repo, id, item: wanted, name, chat: { view, phase, loadEarlier }, spoken: { voice, locked, unlock } }: Props & {
  name: string; chat: ReturnType<typeof useAgentChat>; spoken: ReturnType<typeof useClaudeVoice>;
}) {
  const colors = useColors();
  const { height } = useWindowDimensions();
  const { key, conn, status } = repo;
  const { dismiss } = useServers();
  const { state: lock } = useTerminalLock();
  const flags = useTerminalFlags(repo);
  const aloud = useReadAloud(repo);
  const cards = useItemCards(repo, aloud);
  useStayAwake(aloud.state, voice.state);

  const { state } = view;
  const gone = phase === 'gone';
  const over = gone || state?.status === 'ended';
  const open = over ? [] : view.items.flatMap((i) => (i.t === 'question' && i.question.state === 'open' ? [i.question] : []));

  // The chat, and after it the notices of it that nothing there stands for.
  const notices = [...status.items.filter((i) => i.session_id === id), ...cards.kept.filter((k) => k.session_id === id && !status.items.some((i) => i.id === k.id))];
  const marked = noticesOf(view.items, notices.filter((n) => !cards.kept.some((k) => k.id === n.id)));
  const rows = useMemo(() => rowsOf(view), [view]);
  const stands = new Set(marked.values());
  const loose: Entry[] = state || gone
    ? notices.filter((n) => (n.kind === 'reply' ? !stands.has(n.id) : over)).map((n) => ({ kind: 'notice', id: `notice ${n.id}`, item: n }))
    : [];
  const entries: Entry[] = loose.length > 0 ? [...rows, ...loose] : rows;

  // A reply is read once it was on the screen.
  const onViewable = useSeen<Entry>(entries, (shown) => {
    for (const [reply, notice] of marked) if (shown.includes(reply)) dismiss(key, notice);
  });

  const last = entries.at(-1);
  const newest = !last ? '' : `${last.id} ${last.kind === 'reply' ? last.item.text.length : last.kind === 'steps' ? last.actions.length : ''}`;
  const { ref: list, listProps, toEnd, leave, showAt, unseen } = useFollowEnd<Entry>(newest);
  // The reply that a line of For you leads to, found once and then left to the reader.
  const target = useRef(wanted);
  const at = target.current ? entries.findIndex((e) => marked.get(e.id) === target.current || e.id === `notice ${target.current}`) : -1;
  useEffect(() => {
    if (at < 0) return;
    target.current = undefined;
    if (at !== entries.length - 1) showAt(at);
  }, [at, entries.length, showAt]);

  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set<string>());
  const toggle = useCallback((keys: string[], on: boolean) => setUnfolded((prev) => {
    const next = new Set(prev);
    for (const k of keys) if (on) next.add(k); else next.delete(k);
    return next;
  }), []);

  const [problem, setProblem] = useState<string | null>(null);
  /** The unlock of now, with which `work` is done: a refusal forgets that one only. */
  const withUnlock = async <T,>(work: (token: string | undefined) => Promise<T>): Promise<T> => {
    const token = lock.tokenFor(conn);
    try {
      return await work(token);
    } catch (e) {
      if (token !== undefined && isApiError(e, 'locked') && e.lockReason === 'locked') lock.forget(conn, token);
      throw e;
    }
  };
  /** One tap at a time for each thing, for this chat only. */
  const busy = useRef(new Set<string>());
  const once = (what: string, work: () => Promise<void>) => {
    if (busy.current.has(what)) return;
    busy.current.add(what);
    setProblem(null);
    work().catch((e) => setProblem(describeError(e))).finally(() => busy.current.delete(what));
  };

  const [loading, setLoading] = useState(false);
  const earlier = () => {
    // The reader is at the top: what is added must not take the list to its end.
    leave();
    once('earlier', async () => {
      setLoading(true);
      try {
        await loadEarlier();
      } finally {
        setLoading(false);
      }
    });
  };

  const play = useRef<(reply: ReplyItem) => void>(() => {});
  play.current = (reply) => once('play', () => aloud.readFrom(() => withUnlock((token) => spokenReply(conn, id, reply.id, token))));
  const onPlay = useCallback((reply: ReplyItem) => play.current(reply), []);

  const field = draftField(id);
  const [draft, setDraft] = useDraft(key, field, '');
  const sending = useSending(key, field);
  const send = () => {
    if (draft.trim() === '') return;
    toEnd(true);
    // It outlives the page, so that a page opened again does not send it twice.
    void sendOnce(key, field, async () => {
      const written = readDraft(key, field, '');
      try {
        await withUnlock((token) => sendMessage(conn, id, written.trim(), token));
      } catch (e) {
        throw new ApiError('server', notSent(e));
      }
      if (readDraft(key, field, '') === written) writeDraft(key, field, '', '');
    });
  };
  const take = (message: string) => once(`take ${message}`, async () => {
    const text = await withUnlock((token) => takeBack(conn, id, message, token));
    const since = readDraft(key, field, '');
    writeDraft(key, field, since === '' ? text : `${text}\n${since}`, '');
  });
  const stop = () => once('stop', () => withUnlock((token) => stopChat(conn, id, token)));

  const speaking = 'target' in voice.state && voice.state.target?.server === key && voice.state.target.session === id;
  const onMic = () => {
    if (!flags) return;
    if (!flags.voice) { setProblem(voiceOffReason(flags.voiceStatus, flags.voiceReason)); return; }
    aloud.dispatch({ type: 'close' });
    voice.record({ server: key, session: id });
  };

  // The cards stand between the list and the field, so that what is written meanwhile does not move them.
  const [moved, setMoved] = useState(0);
  const dock = useRef('');

  const line = (text: string, tone: 'muted' | 'error' | 'text' = 'muted') => <Text accessibilityLiveRegion="polite" style={[styles.line, { color: colors[tone] }]}>{text}</Text>;
  const between = (text: string, tone?: 'muted' | 'error' | 'text') => <View style={styles.between}>{line(text, tone)}</View>;
  const terminal = (handoff: string) => {
    const session = status.sessions?.find((s) => (s.handoff as { id?: unknown } | null)?.id === handoff)?.id;
    router.push(repoHref(key, 'terminal', { session }) as never);
  };

  return (
    <KeyboardSpace>
      {status.status !== 'ok' ? between(stateLine(status), 'error') : phase === 'away' && between('Connecting again…')}
      <View style={styles.fill}>
        <FlatList ref={list} data={entries} keyExtractor={(e) => e.id} extraData={unfolded} contentContainerStyle={styles.page} initialNumToRender={30} keyboardShouldPersistTaps="handled"
          maintainVisibleContentPosition={{ minIndexForVisible: 0 }}
          renderItem={({ item: e }) => (e.kind !== 'notice'
            ? <ChatRow row={e} agentName={name} unfolded={unfolded} onToggle={toggle} onPlay={onPlay} over={over} background={state?.background ?? NONE} />
            : e.item.kind === 'reply' ? cards.card(e.item)
            : <Asked text={e.item.message || e.item.first_line} onDismiss={() => dismiss(key, e.item.id)} />)}
          // Always there, so that what holds the place counts the same rows before and after the last page.
          ListHeaderComponent={<View style={styles.earlier}>{view.earlier && <Button title="Earlier messages" busy={loading} onPress={earlier} />}</View>}
          ListFooterComponent={<View style={styles.end} />}
          ListEmptyComponent={state ? line(`Nothing here yet. Write to ${name} below.`) : phase === 'connecting' ? line('Loading…') : null}
          onViewableItemsChanged={onViewable} viewabilityConfig={SEEN}
          {...listProps} />
        {unseen && <View style={styles.pill} pointerEvents="box-none"><Button title="New below" onPress={() => toEnd(true)} /></View>}
      </View>
      {!over && state?.status === 'working' && between(`${name} is working…`)}
      {!over && state?.status === 'starting' && between(`${name} is starting…`)}
      {cards.error && between(cards.error, 'error')}
      {/* With the keyboard open there may be less room than that: then it scrolls, and the field below stays in sight. */}
      <View testID="dock" style={{ maxHeight: height * 0.6, flexShrink: 1 }}
        onLayout={({ nativeEvent: { layout: { y, height: h } } }) => {
          if (dock.current !== '' && dock.current !== `${y} ${h}`) setMoved((n) => n + 1);
          dock.current = `${y} ${h}`;
        }}>
        {open.length > 0 && (
          <ScrollView contentContainerStyle={styles.dock} keyboardShouldPersistTaps="handled">
            {open.map((q) => <ChatQuestionCard key={q.id} repo={key} conn={conn} chat={id} agentName={name} question={q} moved={moved} onUnlock={() => void unlock()} />)}
          </ScrollView>
        )}
      </View>
      {over ? (
        <View style={[styles.foot, { borderColor: colors.border }]}>
          {line(gone ? 'This chat is gone.' : 'This chat has ended.', 'text')}
          {!gone && state?.reason && line(state.reason)}
          {line('Resume it on the computer')}
        </View>
      ) : state && (
        <View style={[styles.foot, { borderColor: colors.border }]}>
          {state.queue.length > 0 && <Waiting queue={state.queue} taking={draft !== '' || sending.busy} onTake={take} />}
          {state.handoffs.map((h) => <Button key={h.id} title={`${name} opened a command for you`} onPress={() => terminal(h.id)} />)}
          {sending.error && line(sending.error, 'error')}
          {problem && line(problem, 'error')}
          {(state.status === 'working' || state.status === 'asking') && <View style={styles.right}><Button title="Stop" tone="no" onPress={stop} /></View>}
          {speaking ? (
            <ClaudeVoiceCard serverKey={key} title={`Speak to ${name}`} agent={name} sessions={[]} session={id} onSession={() => {}} voice={voice} locked={locked}
              onUnlock={() => void unlock()} />
          ) : (
            <View style={styles.write}>
              <TextInput value={draft} onChangeText={setDraft} editable={!sending.busy} multiline maxLength={MAX_TEXT} placeholder={`Write to ${name}`} placeholderTextColor={colors.muted}
                accessibilityLabel={`Write to ${name}`} style={[styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }]} />
              <IconButton name="mic" label={`Speak to ${name}`} disabled={!flags} onPress={onMic} />
              <Button title="Send" tone="go" disabled={sending.busy || draft.trim() === ''} onPress={send} />
            </View>
          )}
        </View>
      )}
      <PlayerPanel state={aloud.state} dispatch={aloud.dispatch} />
    </KeyboardSpace>
  );
}

const NONE: ChatState['background'] = [];

/** The notice of a question of a chat that is over. */
function Asked({ text, onDismiss }: { text: string | null; onDismiss: () => void }) {
  const colors = useColors();
  const said = visible(text ?? 'It asked you something');
  return (
    <Card>
      <Text style={[styles.line, { color: colors.text }]}>{said}</Text>
      <View style={styles.right}><Button title="Dismiss" label={`Dismiss: ${said}`} onPress={onDismiss} /></View>
    </Card>
  );
}

/** The messages that wait to be sent. `taking`: nothing can be taken back now, as the field has words. */
function Waiting({ queue, taking, onTake }: { queue: ChatState['queue']; taking: boolean; onTake: (id: string) => void }) {
  const colors = useColors();
  return (
    <ScrollView style={styles.queue} contentContainerStyle={styles.queued} keyboardShouldPersistTaps="handled">
      {queue.map((m) => (
        <View key={m.id} style={[styles.waiting, { backgroundColor: colors.card }]}>
          <Text style={[styles.small, { color: colors.muted }]}>{m.held ? 'Held back. Goes out with your next message.' : 'Waits for its turn.'}</Text>
          {m.text !== '' && <Text numberOfLines={3} style={[styles.line, { color: colors.text }]}>{m.text}</Text>}
          {m.files?.map((f) => <Text key={f.id} numberOfLines={1} ellipsizeMode="middle" style={[styles.small, { color: colors.muted }]}>{`File: ${visible(f.name)}`}</Text>)}
          {/* The phone can not attach files again, so taking it back would lose them. */}
          {m.files?.length ? <Text style={[styles.small, { color: colors.muted }]}>It has files: take it back on the computer.</Text>
            : <View style={styles.right}><Button title="Take back" disabled={taking} onPress={() => onTake(m.id)} /></View>}
        </View>
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  locked: { flex: 1, padding: 32, gap: 16, alignItems: 'center' },
  name: { fontSize: 18, fontWeight: '600' },
  page: { paddingHorizontal: 16, paddingTop: 16, gap: 16 },
  earlier: { alignItems: 'center' },
  line: { fontSize: 15, lineHeight: 21, paddingVertical: 4 },
  small: { fontSize: 13 },
  between: { paddingHorizontal: 16 },
  end: { height: 1 },
  pill: { position: 'absolute', left: 0, right: 0, bottom: 8, alignItems: 'center' },
  dock: { paddingHorizontal: 12 },
  foot: { borderTopWidth: StyleSheet.hairlineWidth, padding: 10, gap: 8 },
  queue: { maxHeight: 200, flexGrow: 0 },
  queued: { gap: 8 },
  waiting: { borderRadius: 10, padding: 10, gap: 4 },
  right: { flexDirection: 'row', justifyContent: 'flex-end' },
  write: { flexDirection: 'row', alignItems: 'flex-end', gap: 8 },
  input: { flex: 1, minWidth: 0, minHeight: 44, maxHeight: 140, borderWidth: 1, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
});
