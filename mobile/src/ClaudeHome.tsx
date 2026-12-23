import { router } from 'expo-router';
import { useCallback, useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import type { AgentSession } from './api';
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

/** The Claude page of a repo: its one chat at once, or the list of them. `all`: the list even if there is only one. */
export function ClaudeHome({ repo, all }: { repo: OpenRepo; all: boolean }) {
  const { key, status } = repo;
  useWatch(key);
  const [opened, setOpened] = useState<string | null>(null);
  const live = status.sessions && agentSessions(status.sessions);
  const place = chatPlace(live && live.map((s) => s.id), opened, all);
  // It stays with this one, whatever starts or ends beside it.
  if (place.kind === 'chat' && opened !== place.session) setOpened(place.session);
  const started = useCallback((session: string) => {
    if (all) router.push(chatHref(key, session) as never);
    else setOpened(session);
  }, [all, key]);
  if (place.kind === 'chat') return <ChatPage key={place.session} repo={repo} session={place.session} onStarted={started} />;
  return <Overview repo={repo} live={live ?? []} loading={place.kind === 'loading'} onStarted={started} />;
}

function Overview({ repo, live, loading, onStarted }: { repo: OpenRepo; live: AgentSession[]; loading: boolean; onStarted: (session: string) => void }) {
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
  // What no chat shows: its terminal has gone, or it never had one.
  const left = [...items.filter((i) => !has(i.session_id)), ...cards.kept.filter((k) => !items.some((i) => i.id === k.id))];
  const detail = (s: AgentSession) => {
    const of = items.filter((i) => i.session_id === s.id);
    const reply = of.find((i) => i.kind === 'reply');
    return [s.label, of.some((i) => i.kind === 'permission') ? 'Asks you something' : reply ? `New: ${reply.first_line}` : 'Nothing new'].filter(Boolean).join('\n');
  };
  const text = (words: string, tone: 'muted' | 'error' = 'muted') => <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors[tone] }]}>{words}</Text>;

  return (
    <View style={styles.fill}>
      <ScrollView contentContainerStyle={styles.page}>
        {status.status !== 'ok' && text(stateLine(status), 'error')}
        {off ? text('The terminal is off here. On the computer, start this repo with --terminal to talk to Claude.')
          : loading ? text('Loading…')
          : live.length === 0 ? (
            <View style={styles.none}>
              {text(`Claude is not running in ${name}.`)}
              {starting.error && text(starting.error, 'error')}
              <Button title="Start Claude" tone="go" busy={starting.busy} onPress={() => void starting.start()} />
            </View>
          ) : live.map((s) => (
            <Row key={s.id} title={tabLabel(s)} detail={detail(s)} count={items.filter((i) => i.session_id === s.id).length} onPress={() => router.push(chatHref(key, s.id) as never)} />
          ))}
        {left.length > 0 && <View style={styles.part}><Heading>From terminals that have ended</Heading>{left.map(cards.card)}</View>}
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
