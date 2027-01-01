import { router } from 'expo-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FlatList, ScrollView, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { spokenReply, type ChatState, type ReplyItem } from './agentChatApi';
import type { InboxItem } from './api';
import { ChatComposer, useChatActions } from './ChatComposer';
import { ChatQuestionCard } from './ChatQuestionCard';
import { ChatRow } from './ChatRows';
import { noticesOf, rowsOf, type Row } from './chatItems';
import { ElsewhereBar } from './ElsewhereBar';
import { KeyboardSpace } from './KeyboardSpace';
import { Button, Card } from './parts';
import { PlayerPanel, useStayAwake } from './PlayerPanel';
import type { OpenRepo } from './RepoScreen';
import { stateLine } from './repoStatus';
import { useServers } from './ServersContext';
import { useColors } from './theme';
import { unlockErrorText } from './unlockText';
import { useAgentChat } from './useAgentChat';
import { useClaudeVoice } from './useClaudeVoice';
import { useFollowEnd } from './useFollowEnd';
import { useItemCards } from './useItemCards';
import { useReadAloud } from './useReadAloud';
import { SEEN, useSeen } from './useSeen';
import { visible } from './visible';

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
  // With the unlock or the chat goes what stops a recording by hand, so it stops here. The take is kept.
  const { state: voiced, stop } = spoken.voice;
  const shut = chat.phase === 'locked' || chat.phase === 'gone' || chat.view.state?.status === 'ended';
  const recording = voiced.kind === 'recording' && voiced.target.server === repo.key && voiced.target.session === id;
  useEffect(() => { if (shut && recording) stop(); }, [shut, recording, stop]);
  return (
    <>
      {/* With the lock all of the chat goes, also what was unfolded here. */}
      {chat.phase === 'locked' ? (
        <View style={styles.locked}>
          <Text style={[styles.name, { color: colors.text }]}>{name}</Text>
          {why && <Text accessibilityLiveRegion="polite" style={[styles.line, { color: colors.text }]}>{why}</Text>}
          <Button title="Unlock" tone="go" onPress={() => void spoken.unlock()} />
          <ElsewhereBar repo={repo} session={id} />
        </View>
      ) : <Conversation {...props} name={name} chat={chat} spoken={spoken} />}
      {spoken.sheet}
    </>
  );
}

function Conversation({ repo, id, item: wanted, name, chat: { view, phase, loadEarlier }, spoken }: Props & {
  name: string; chat: ReturnType<typeof useAgentChat>; spoken: ReturnType<typeof useClaudeVoice>;
}) {
  const { voice, unlock } = spoken;
  const colors = useColors();
  const { height } = useWindowDimensions();
  const { key, conn, status } = repo;
  const { dismiss } = useServers();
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

  // A reply is read once it was on the screen, also where its notice comes only after that. Only while the chat is live:
  // until then a newer reply with the same first line may be missing, and its notice would go with an older one.
  const onViewable = useSeen<Entry>(entries, (shown) => {
    if (phase !== 'live') return;
    for (const [reply, notice] of marked) if (shown.includes(reply)) dismiss(key, notice);
  }, `${phase} ${[...marked.values()].join(' ')}`);

  // Of the chat itself: a notice's card that is put away is nothing new.
  const last = rows.at(-1);
  const newest = !last ? '' : `${last.id} ${last.kind === 'reply' ? last.item.text.length : ''}`;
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
  const toggle = useCallback((keys: string[], on: boolean) => {
    // What is opened is to be read: the list must not go on past it.
    if (on) leave();
    setUnfolded((prev) => {
      const next = new Set(prev);
      for (const k of keys) if (on) next.add(k); else next.delete(k);
      return next;
    });
  }, [leave]);

  const actions = useChatActions(conn);
  const { once, withUnlock, problem } = actions;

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

  /** The reply that is being fetched: an old one can take a while. */
  const [fetching, setFetching] = useState<string | null>(null);
  const play = useRef<(reply: ReplyItem) => void>(() => {});
  play.current = (reply) => once('play', async () => {
    setFetching(reply.id);
    try {
      await aloud.readFrom(() => withUnlock((token) => spokenReply(conn, id, reply.id, token)));
    } finally {
      setFetching(null);
    }
  });
  const onPlay = useCallback((reply: ReplyItem) => play.current(reply), []);

  // The cards stand between the list and the field, so that what is written meanwhile does not move them.
  const [moved, setMoved] = useState(0);
  const dock = useRef('');
  const cardsBox = useRef<ScrollView>(null);

  const line = (text: string, tone: 'muted' | 'error' | 'text' = 'muted') => <Text accessibilityLiveRegion="polite" style={[styles.line, { color: colors[tone] }]}>{text}</Text>;
  const between = (text: string, tone?: 'muted' | 'error' | 'text') => <View style={styles.between}>{line(text, tone)}</View>;

  return (
    <KeyboardSpace>
      {status.status !== 'ok' ? between(stateLine(status), 'error') : phase === 'away' && between('Connecting again…')}
      <ElsewhereBar repo={repo} session={id} />
      <View style={styles.fill}>
        <FlatList ref={list} data={entries} keyExtractor={(e) => e.id} extraData={unfolded} contentContainerStyle={styles.page} initialNumToRender={30} keyboardShouldPersistTaps="handled"
          maintainVisibleContentPosition={{ minIndexForVisible: 0 }}
          renderItem={({ item: e }) => (e.kind !== 'notice'
            ? <ChatRow row={e} agentName={name} unfolded={unfolded} onToggle={toggle} onPlay={onPlay} fetching={e.kind === 'reply' && e.item.id === fetching} over={over} gone={gone} background={state?.background ?? NONE} />
            : e.item.kind === 'reply' ? cards.card(e.item)
            : <Asked text={e.item.message || e.item.first_line} onDismiss={() => dismiss(key, e.item.id)} />)}
          // Always there, so that what holds the place counts the same rows before and after the last page.
          ListHeaderComponent={<View style={styles.earlier}>{view.earlier && !gone && <Button title="Earlier messages" busy={loading} onPress={earlier} />}</View>}
          ListFooterComponent={<View style={styles.end} />}
          ListEmptyComponent={state ? line(`Nothing here yet. Write to ${name} below.`) : phase === 'connecting' ? line('Loading…') : null}
          onViewableItemsChanged={onViewable} viewabilityConfig={SEEN}
          {...listProps} />
        {unseen && <View style={styles.pill} pointerEvents="box-none"><Button title="New below" onPress={() => toEnd(true)} /></View>}
      </View>
      {!over && state?.status === 'working' && between(`${name} is working…`)}
      {!over && state?.status === 'starting' && between(`${name} is starting…`)}
      {cards.error && between(cards.error, 'error')}
      {/* Of a chat that is over too: Play and Earlier messages are there still. */}
      {problem && between(problem, 'error')}
      {/* With the keyboard open there may be less room than that: then it scrolls, and the field below stays in sight. */}
      <View testID="dock" style={{ maxHeight: height * 0.6, flexShrink: 1 }}
        onLayout={({ nativeEvent: { layout: { y, height: h } } }) => {
          if (dock.current !== '' && dock.current !== `${y} ${h}`) setMoved((n) => n + 1);
          dock.current = `${y} ${h}`;
        }}>
        {open.length > 0 && (
          <ScrollView ref={cardsBox} contentContainerStyle={styles.dock} keyboardShouldPersistTaps="handled">
            {open.map((q) => <ChatQuestionCard key={q.id} repo={key} conn={conn} chat={id} agentName={name} question={q} moved={moved} onUnlock={() => void unlock()}
              onRules={(y) => cardsBox.current?.scrollTo({ y, animated: true })} />)}
          </ScrollView>
        )}
      </View>
      <ChatComposer repo={repo} id={id} name={name} view={view} gone={gone} over={over} spoken={spoken} aloud={aloud} actions={actions} toEnd={toEnd} />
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

const styles = StyleSheet.create({
  fill: { flex: 1 },
  locked: { flex: 1, padding: 32, gap: 16, alignItems: 'center' },
  name: { fontSize: 18, fontWeight: '600' },
  page: { paddingHorizontal: 16, paddingTop: 16, gap: 16 },
  earlier: { alignItems: 'center' },
  line: { fontSize: 15, lineHeight: 21, paddingVertical: 4 },
  between: { paddingHorizontal: 16 },
  end: { height: 1 },
  pill: { position: 'absolute', left: 0, right: 0, bottom: 8, alignItems: 'center' },
  dock: { paddingHorizontal: 12 },
  right: { flexDirection: 'row', justifyContent: 'flex-end' },
});
