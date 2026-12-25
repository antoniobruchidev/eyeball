import { router, useFocusEffect } from 'expo-router';
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { AppState, FlatList, ScrollView, StyleSheet, Text, TextInput, useWindowDimensions, View, type ViewToken } from 'react-native';
import { isApiError, sendText, type ChatMessage } from './api';
import { atEnd, blockOf, claudeIn, gapText, readyText, timeline, type Entry } from './chat';
import { claudeButton, voiceOffReason } from './claudeButton';
import { ClaudeBeforeChat } from './ClaudeBeforeChat';
import { ClaudeVoiceCard } from './ClaudeVoiceCard';
import { useDraft } from './drafts';
import { KeyboardSpace } from './KeyboardSpace';
import { Markdown } from './Markdown';
import { NoticeCard } from './NoticeCard';
import { Button, IconButton } from './parts';
import { PlayerPanel, useStayAwake } from './PlayerPanel';
import { QuestionCard } from './QuestionCard';
import type { OpenRepo } from './RepoScreen';
import { stateLine } from './repoStatus';
import { useRepoStatus } from './RepoStatusContext';
import { repoHref } from './serverRoutes';
import { useServers } from './ServersContext';
import { startsNow } from './startClaude';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import { draftField, sendTyped, setNote, takeLanded, useTyped } from './typed';
import { useChat } from './useChat';
import { useClaudeVoice, useTerminalFlags } from './useClaudeVoice';
import { useItemCards } from './useItemCards';
import { useReadAloud } from './useReadAloud';
import { useStartClaude } from './useStartClaude';

/** The computer takes 64 KB. */
const MAX_TEXT = 16_000;
const SAID_MS = 6000;
/** Seen for this long, and either whole or over a third of the screen. */
const SEEN = { minimumViewTime: 500, viewAreaCoveragePercentThreshold: 33 };

interface Props {
  repo: OpenRepo;
  session: string;
  /** A reply of the inbox to open at. */
  item?: string;
  /** Claude was started from here, in this terminal. */
  onStarted: (session: string) => void;
}

/** The chat with Claude in one terminal. */
export function ChatPage(props: Props) {
  const read = useChat(props.repo, props.session);
  return read.end === 'old' ? <ClaudeBeforeChat repo={props.repo} /> : <Conversation {...props} read={read} />;
}

function Conversation({ repo, session, item: wanted, onStarted, read: { chat, end, error: unread, again } }: Props & { read: ReturnType<typeof useChat> }) {
  const colors = useColors();
  const { height } = useWindowDimensions();
  const { key, conn, status, computer, row } = repo;
  const { dismiss } = useServers();
  const { sawAsks, lines } = useRepoStatus();
  const { state: lock } = useTerminalLock();
  const flags = useTerminalFlags(repo);
  const { voice, sheet, locked, unlock, ask } = useClaudeVoice(repo);
  const aloud = useReadAloud(repo);
  const cards = useItemCards(repo, aloud);
  const starting = useStartClaude(repo, ask, onStarted);
  const typed = useTyped(key, session);
  const [draft, setDraft] = useDraft(key, draftField(session), '');
  useStayAwake(aloud.state, voice.state);

  const how = readyText(computer?.name ?? null);
  const terminal = () => router.push(repoHref(key, 'terminal', { session }) as never);

  // The messages, with what the inbox has of this terminal among them.
  const items = useMemo(() => {
    const here = status.items.filter((i) => i.session_id === session);
    return [...here, ...cards.kept.filter((k) => !here.some((i) => i.id === k.id))];
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `kept` is new each time, its length is not
  }, [status.items, session, cards.kept.length]);
  const elsewhere = status.items.filter((i) => i.session_id !== session).length;
  const entries = useMemo(() => timeline(chat?.messages ?? [], chat || unread ? items : [], typed.mine), [chat, unread, items, typed.mine]);
  useEffect(() => { if (chat) takeLanded(key, session, chat); }, [key, session, chat]);
  // Before the page is drawn, so that a question listed just now does not show as its notice too.
  useLayoutEffect(() => { if (chat) sawAsks(key, session, chat.questions, chat.read.at); }, [key, session, chat, sawAsks]);

  // A reply is read once it was on the screen.
  const front = useRef(false);
  const inView = useRef<string[]>([]);
  const latest = useRef({ entries, dismiss, key });
  latest.current = { entries, dismiss, key };
  const markRead = useCallback(() => {
    if (!front.current || AppState.currentState !== 'active') return;
    for (const e of latest.current.entries) if (e.kind === 'message' && e.item && inView.current.includes(e.id)) latest.current.dismiss(latest.current.key, e.item);
  }, []);
  const onViewable = useCallback(({ viewableItems }: { viewableItems: ViewToken<Entry>[] }) => {
    inView.current = viewableItems.map((v) => v.item.id);
    markRead();
  }, [markRead]);
  useEffect(markRead, [entries, markRead]);
  useFocusEffect(useCallback(() => {
    front.current = true;
    markRead();
    const sub = AppState.addEventListener('change', markRead);
    return () => { front.current = false; sub.remove(); };
  }, [markRead]));

  // The list follows its end while the reader is there, and otherwise stays where it is.
  const list = useRef<FlatList<Entry>>(null);
  const size = useRef({ offset: 0, view: 0, content: 0 });
  const follow = useRef(true);
  const [away, setAway] = useState<string | null>(null);
  const newest = entries.at(-1)?.id ?? '';
  const moving = useRef<{ until: number; again?: ReturnType<typeof setTimeout> }>({ until: 0 });
  useEffect(() => () => clearTimeout(moving.current.again), []);
  // The list only guesses the height of what it has not drawn, so it may stop short and has to go on from there.
  const keepEnd = useCallback((animated = false) => {
    moving.current.until = Date.now() + (animated ? 600 : 200);
    list.current?.scrollToEnd({ animated });
    clearTimeout(moving.current.again);
    moving.current.again = setTimeout(() => { if (follow.current) list.current?.scrollToEnd({ animated: false }); }, animated ? 500 : 100);
  }, []);
  const toEnd = useCallback((animated: boolean) => {
    follow.current = true;
    setAway(null);
    keepEnd(animated);
  }, [keepEnd]);
  // The reply that a line of For you leads to, found once and then left to the reader.
  const target = useRef(wanted);
  useEffect(() => {
    if (!target.current || !chat) return;
    const index = entries.findIndex((e) => (e.kind === 'message' && e.item === target.current) || e.id === target.current);
    if (index < 0) return;
    target.current = undefined;
    if (index === entries.length - 1) return;
    follow.current = false;
    setAway(newest);
    list.current?.scrollToIndex({ index, animated: false, viewPosition: 0 });
  }, [chat, entries, newest]);

  // The cards stand between the list and the field, so that what Claude writes meanwhile does not move them.
  const [moved, setMoved] = useState(0);
  const dock = useRef('');
  const [said, setSaid] = useState<string | null>(null);
  useEffect(() => {
    if (said === null) return;
    const timer = setTimeout(() => setSaid(null), SAID_MS);
    return () => clearTimeout(timer);
  }, [said]);
  const questions = chat && end === null ? [...chat.questions].sort((a, b) => Date.parse(a.at) - Date.parse(b.at)) : [];
  const open = questions.filter((q) => !q.hidden);
  // Claude asks, but the computer does not know what: without the new hooks, or too long to be reported.
  const unlisted = (chat || unread) && end === null ? lines.asks.filter((l) => l.key === key && l.session === session && l.question === null) : [];
  const block = blockOf(questions);

  const send = async () => {
    if (!chat || block) return;
    const token = lock.tokenFor(conn);
    if (token === undefined) return;
    toEnd(true);
    await sendTyped({
      repo: key, session, chat, how, send: async (text) => {
        try {
          await sendText(conn, session, text, token);
        } catch (e) {
          if (isApiError(e, 'locked') && e.lockReason === 'locked') lock.forget(conn, token);
          throw e;
        }
      },
    });
    again();
  };

  const place = end === 'gone' ? 'ended' : startsNow(session) ? 'here' : claudeIn(status.sessions, session);
  const here = place === 'left' ? status.sessions?.find((s) => s.id === session) : undefined;
  const waits = place === 'here' && startsNow(session) && claudeIn(status.sessions, session) !== 'here';
  const speaking = 'target' in voice.state && voice.state.target?.server === key && voice.state.target.session === session;
  const gap = chat && gapText({ complete: chat.complete, messages: chat.messages.length, old: row?.hooks === 'old', replies: entries.filter((e) => e.kind === 'reply').length }, how);
  const sending = typed.mine.some((m) => m.state === 'sending');
  const line = (text: string, tone: 'muted' | 'error' | 'text' = 'muted') => <Text accessibilityLiveRegion="polite" style={[styles.line, { color: colors[tone] }]}>{text}</Text>;
  /** One between the list and the edge of the page, which has no space of its own. */
  const between = (text: string, tone?: 'muted' | 'error' | 'text') => <View style={styles.between}>{line(text, tone)}</View>;

  const onMic = () => {
    if (!flags) return;
    if (!flags.voice) { setNote(key, session, { text: voiceOffReason(flags.voiceStatus, flags.voiceReason), to: null, reason: null }); return; }
    if (locked) { void unlock(); return; }
    aloud.dispatch({ type: 'close' });
    voice.record({ server: key, session });
  };

  return (
    <KeyboardSpace>
      {status.status !== 'ok' ? between(stateLine(status), 'error') : unread && between(unread, 'error')}
      {elsewhere > 0 && <View style={styles.bar}><Button title={`${elsewhere} more from other terminals`} onPress={() => router.push(repoHref(key, 'claude', { all: '1' }) as never)} /></View>}
      <View style={styles.fill}>
        <FlatList ref={list} data={entries} keyExtractor={(e) => e.id} contentContainerStyle={styles.page} initialNumToRender={30} keyboardShouldPersistTaps="handled"
          renderItem={({ item: e }) => (e.kind === 'message' ? <Bubble message={e.message} item={e.item} onListen={aloud.read} />
            : e.kind === 'mine' ? <Own text={e.mine.text} note={e.mine.state === 'sending' ? 'Sending…' : 'Sent'} />
            : cards.card(e.item))}
          ListHeaderComponent={gap ? line(gap) : null}
          ListFooterComponent={<View style={styles.end} />}
          ListEmptyComponent={gap ? null : line(chat ? 'Nothing here yet. Write to Claude below.' : unread ? '' : 'Loading…')}
          onViewableItemsChanged={onViewable} viewabilityConfig={SEEN}
          onScrollToIndexFailed={({ index, averageItemLength }) => {
            list.current?.scrollToOffset({ offset: index * averageItemLength, animated: false });
            setTimeout(() => list.current?.scrollToIndex({ index, animated: false }), 100);
          }}
          onLayout={(e) => { size.current.view = e.nativeEvent.layout.height; if (follow.current) keepEnd(); }}
          onContentSizeChange={(_w, h) => { size.current.content = h; if (follow.current) keepEnd(); }}
          scrollEventThrottle={32}
          onScroll={({ nativeEvent: e }) => {
            // Neither the page's own scrolling nor what grew is the reader leaving the end.
            const still = Date.now() < moving.current.until || e.contentSize.height !== size.current.content || e.layoutMeasurement.height !== size.current.view;
            size.current = { offset: e.contentOffset.y, view: e.layoutMeasurement.height, content: e.contentSize.height };
            if (atEnd(size.current)) { follow.current = true; if (away !== null) setAway(null); } else if (!still && follow.current) { follow.current = false; setAway(newest); }
          }} />
        {away !== null && away !== newest && <View style={styles.pill} pointerEvents="box-none"><Button title="New messages" onPress={() => toEnd(true)} /></View>}
      </View>
      {chat?.working && end === null && open.length + unlisted.length === 0 && between('Claude is working…')}
      {waits && between('Claude is starting…')}
      {cards.error && between(cards.error, 'error')}
      {/* With the keyboard open there may be less room than that: then it scrolls, and the field below stays in sight. */}
      <View testID="dock" style={{ maxHeight: height * 0.6, flexShrink: 1 }}
        onLayout={({ nativeEvent: { layout: { y, height: h } } }) => {
          if (dock.current !== '' && dock.current !== `${y} ${h}`) setMoved((n) => n + 1);
          dock.current = `${y} ${h}`;
        }}>
        {open.length + unlisted.length > 0 && (
          <ScrollView contentContainerStyle={styles.dock} keyboardShouldPersistTaps="handled">
            {open.map((q) => (
              <QuestionCard key={q.id} repo={key} conn={conn} session={session} title="Claude" question={q} readAt={chat!.read.at} moved={moved}
                onUnlock={() => void unlock()} onTerminal={terminal} onChange={again} onSaid={setSaid} />
            ))}
            {unlisted.map((l) => (
              <NoticeCard key={l.id} title="Claude asks" detail={l.detail} says={`Claude asks, ${l.detail}`} button="Open the terminal" onOpen={terminal}
                onDismiss={() => { if (l.item) dismiss(key, l.item); }} />
            ))}
          </ScrollView>
        )}
      </View>
      {said && between(said, 'text')}
      {place !== 'here' ? (
        <View style={[styles.foot, { borderColor: colors.border }]}>
          {line(place === 'ended' ? 'This terminal has ended.' : 'Claude is not running in this terminal.', 'text')}
          {starting.error && line(starting.error, 'error')}
          <Button title="Start Claude" tone="go" busy={starting.busy} onPress={() => void starting.start()} />
          {here && claudeButton(here).kind === 'start' && <Button title="Start it in this terminal" disabled={starting.busy} onPress={() => void starting.start(session)} />}
        </View>
      ) : (
        <View style={[styles.foot, { borderColor: colors.border }]}>
          {block ? line(block.text, 'text') : typed.note && line(typed.note.text, 'error')}
          {/* A card that only the terminal can answer has the button itself. */}
          {(block ? block.terminal && open.length + unlisted.length === 0 : typed.note?.to === 'terminal') && <Button title="Open the terminal" onPress={terminal} />}
          {speaking ? (
            <ClaudeVoiceCard serverKey={key} title="Speak to Claude" sessions={[]} session={session} onSession={() => {}} voice={voice} locked={locked}
              onUnlock={() => void unlock()} blocked={block !== null} />
          ) : (
            <View style={styles.write}>
              <TextInput value={draft} onChangeText={setDraft} editable={block === null} multiline maxLength={MAX_TEXT} placeholder="Write to Claude" placeholderTextColor={colors.muted}
                accessibilityLabel="Write to Claude" style={[styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }, block && styles.off]} />
              <IconButton name="mic" label="Speak to Claude" disabled={block !== null || !flags} onPress={onMic} />
              {locked && block === null ? <Button title="Unlock" tone="go" onPress={() => void unlock()} />
                : <Button title="Send" tone="go" disabled={block !== null || !chat || sending || draft.trim() === ''} onPress={() => void send()} />}
            </View>
          )}
        </View>
      )}
      <PlayerPanel state={aloud.state} dispatch={aloud.dispatch} />
      {sheet}
    </KeyboardSpace>
  );
}

function Own({ text, note }: { text: string; note?: string }) {
  const colors = useColors();
  return (
    <View style={[styles.own, { backgroundColor: colors.card }]}>
      <Text selectable style={[styles.text, { color: colors.text }]}>{text}</Text>
      {note && <Text style={[styles.small, { color: colors.muted }]}>{note}</Text>}
    </View>
  );
}

const Bubble = memo(function Bubble({ message: m, item, onListen }: { message: ChatMessage; item: string | null; onListen: ReturnType<typeof useReadAloud>['read'] }) {
  if (m.who === 'owner') return <Own text={m.markdown} />;
  return (
    <View style={styles.claude}>
      <Markdown text={m.markdown} document />
      {m.final && m.segments.length > 0 && (
        <View style={styles.listen}>
          <Button title="Listen" onPress={() => onListen({ id: item ?? m.id, created_at: m.at, markdown: m.markdown, segments: m.segments })} />
        </View>
      )}
    </View>
  );
  // A message is replaced when it changes, never written into.
}, (a, b) => a.message.seq === b.message.seq && a.message.id === b.message.id && a.item === b.item && a.onListen === b.onListen);

const styles = StyleSheet.create({
  fill: { flex: 1 },
  page: { paddingHorizontal: 16, paddingTop: 16, gap: 16 },
  bar: { paddingHorizontal: 16, paddingTop: 8 },
  line: { fontSize: 15, lineHeight: 21, paddingVertical: 4 },
  between: { paddingHorizontal: 16 },
  end: { height: 1 },
  text: { fontSize: 16, lineHeight: 23 },
  small: { fontSize: 13 },
  own: { alignSelf: 'flex-end', maxWidth: '88%', borderRadius: 14, paddingHorizontal: 14, paddingVertical: 10, gap: 2 },
  claude: { gap: 8 },
  listen: { flexDirection: 'row' },
  pill: { position: 'absolute', left: 0, right: 0, bottom: 8, alignItems: 'center' },
  dock: { paddingHorizontal: 12 },
  foot: { borderTopWidth: StyleSheet.hairlineWidth, padding: 10, gap: 8 },
  write: { flexDirection: 'row', alignItems: 'flex-end', gap: 8 },
  input: { flex: 1, minWidth: 0, minHeight: 44, maxHeight: 140, borderWidth: 1, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
  off: { opacity: 0.5 },
});
