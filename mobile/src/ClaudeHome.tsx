import { router } from 'expo-router';
import { Fragment, useCallback, useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import type { ChatRow } from './agentChatApi';
import { AgentChatPage } from './AgentChatPage';
import { chatLine, chatTitle, isChatId, runningChats } from './agentChats';
import type { AgentSession, InboxItem } from './api';
import { chatPlace } from './chat';
import { ChatPage } from './ChatPage';
import { sortInbox } from './inbox';
import { Button, Heading, Row } from './parts';
import { PlayerPanel } from './PlayerPanel';
import type { OpenRepo } from './RepoScreen';
import { stateLine } from './repoStatus';
import { chatHref } from './serverRoutes';
import { agentSessions, tabLabel } from './terminalSessions';
import { useColors } from './theme';
import { useTerminalFlags } from './useClaudeVoice';
import { useItemCards } from './useItemCards';
import { useReadAloud } from './useReadAloud';
import { useStartClaude } from './useStartClaude';
import { useUnlockPrompt } from './UnlockSheet';
import { useWatch } from './useWatch';
import { visible } from './visible';

/** The Chats page of a repo: its chats of the dashboard and its Claudes in terminals. With one of them in all, that one
 * at once. `all`: the list even if there is only one. */
export function ClaudeHome({ repo, all }: { repo: OpenRepo; all: boolean }) {
  const { key, status } = repo;
  useWatch(key);
  const [opened, setOpened] = useState<string | null>(null);
  const chats = status.chats && runningChats(status.chats);
  const terminals = status.sessions && agentSessions(status.sessions);
  // One that was opened by a tap is on a page above this one, which must not open it here again.
  const [tapped, setTapped] = useState(false);
  const listed = all || tapped;
  const place = chatPlace(chats && terminals && [...chats.map((c) => c.id), ...terminals.map((s) => s.id)], opened, listed);
  // It stays with this one, whatever starts or ends beside it.
  if (place.kind === 'chat' && opened !== place.session) setOpened(place.session);
  const started = useCallback((session: string) => {
    if (all) router.push(chatHref(key, session) as never);
    else {
      setTapped(false);
      setOpened(session);
    }
  }, [all, key]);
  if (place.kind === 'chat') {
    return isChatId(place.session) ? <AgentChatPage key={place.session} repo={repo} id={place.session} />
      : <ChatPage key={place.session} repo={repo} session={place.session} onStarted={started} />;
  }
  return <Overview repo={repo} chats={chats ?? []} live={terminals ?? []} loading={!chats || !terminals} onStarted={started} onTap={() => setTapped(true)} />;
}

function Overview({ repo, chats, live, loading, onStarted, onTap }: {
  repo: OpenRepo; chats: ChatRow[]; live: AgentSession[]; loading: boolean; onStarted: (session: string) => void; onTap: () => void;
}) {
  const colors = useColors();
  const { key, name, status } = repo;
  const flags = useTerminalFlags(repo);
  const { ask, sheet } = useUnlockPrompt();
  const starting = useStartClaude(repo, ask, onStarted);
  const aloud = useReadAloud(repo);
  const cards = useItemCards(repo, aloud);
  const off = flags?.terminal === false;

  const items = sortInbox(status.items);
  const has = (session: string | null) => live.some((s) => s.id === session);
  // What no row stands for: its terminal or chat has gone, or it never had one.
  const all = [...items, ...cards.kept.filter((k) => !items.some((i) => i.id === k.id))];
  const left = all.filter((i) => !isChatId(i.session_id) && !has(i.session_id));
  // Only a notice of a terminal that is known to have gone is said to be of one that ended.
  const ended = left.filter((i) => i.session_id !== null && (status.sessions || off));
  const other = left.filter((i) => !ended.includes(i));
  const failing = status.status === 'ok' ? status.failing ?? [] : [];
  const known = chats.length + live.length;
  // A notice of a chat is not one of a terminal. Until the chats are read it is not known whether its chat has ended.
  const over = repo.status.chats ? all.filter((i) => isChatId(i.session_id) && !chats.some((c) => c.id === i.session_id)) : [];
  const of = (id: string) => items.filter((i) => i.session_id === id);
  const news = (list: InboxItem[], otherwise: string) => {
    const reply = list.find((i) => i.kind === 'reply');
    return list.some((i) => i.kind === 'permission') ? 'Asks you something' : reply ? `New: ${reply.first_line}` : otherwise;
  };
  const row = (id: string, title: string, detail: (string | null)[]) => (
    <Row key={id} title={title} detail={detail.filter(Boolean).join('\n')} count={of(id).length} onPress={() => { onTap(); router.push(chatHref(key, id) as never); }} />
  );
  const text = (words: string, tone: 'muted' | 'error' = 'muted') => <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors[tone] }]}>{words}</Text>;

  return (
    <View style={styles.fill}>
      <ScrollView contentContainerStyle={styles.page}>
        {status.status !== 'ok' && text(stateLine(status), 'error')}
        {off ? text('The terminal is off here. On the computer, start this repo with --terminal to talk to Claude.') : (
          <>
            {failing.map((list) => <Fragment key={list}>{text(`The ${list} could not be read from the computer.`, 'error')}</Fragment>)}
            {/* What is known stands, although the other list is not read yet. */}
            {known > 0 ? (
              <>
                {chats.map((c) => row(c.id, visible(chatTitle(c)), [c.agent_name, news(of(c.id), chatLine(c))]))}
                {live.map((s) => row(s.id, tabLabel(s), [s.label, news(of(s.id), 'Nothing new')]))}
              </>
            ) : loading ? failing.length === 0 && text('Loading…') : (
              <View style={styles.none}>
                {text(`Claude is not running in ${name}.`)}
                {starting.error && text(starting.error, 'error')}
                <Button title="Start Claude" tone="go" busy={starting.busy} onPress={() => void starting.start()} />
              </View>
            )}
          </>
        )}
        {ended.length > 0 && <View style={styles.part}><Heading>From terminals that have ended</Heading>{ended.map(cards.card)}</View>}
        {other.length > 0 && <View style={styles.part}><Heading>Other notices</Heading>{other.map(cards.card)}</View>}
        {over.length > 0 && <View style={styles.part}><Heading>From chats that have ended</Heading>{over.map(cards.card)}</View>}
        {cards.error && text(cards.error, 'error')}
      </ScrollView>
      <PlayerPanel state={aloud.state} dispatch={aloud.dispatch} />
      {sheet}
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  page: { paddingHorizontal: 16, paddingBottom: 32 },
  none: { gap: 14, paddingVertical: 32 },
  part: { gap: 12 },
  text: { fontSize: 16, lineHeight: 22, paddingVertical: 8 },
});
