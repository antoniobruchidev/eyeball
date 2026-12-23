import { useEffect, useMemo, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { deviceNotices, lineLabel, quiet, troubles, type Line } from './forYou';
import { isOpen, useOpenPath } from './PaneContext';
import { Button, Card, Heading, Row } from './parts';
import { QuestionCard } from './QuestionCard';
import { lastSeen } from './repoStatus';
import { useRepoStatus } from './RepoStatusContext';
import { serverKey } from './servers';
import { useServers } from './ServersContext';
import { useColors } from './theme';
import { useUnlockPrompt } from './UnlockSheet';
import { useSteady } from './useSteady';

/** How long a word about a card that has gone stands there. */
const SAID_MS = 6000;

/** What waits for the person, from every repo. */
export function ForYouList({ onOpen }: { onOpen: (route: string) => void }) {
  const colors = useColors();
  const { servers, computers, devices, refresh } = useServers();
  const { statuses, lines, readAsks } = useRepoStatus();
  const { ask, sheet } = useUnlockPrompt();
  const [said, setSaid] = useState<string | null>(null);
  useEffect(() => {
    if (said === null) return;
    const timer = setTimeout(() => setSaid(null), SAID_MS);
    return () => clearTimeout(timer);
  }, [said]);
  const path = useOpenPath();
  const [pulling, setPulling] = useState(false);
  const now = useMemo(() => ({
    lines, notices: deviceNotices(servers, devices), away: troubles(computers, statuses), quiet: quiet(statuses, computers),
  }), [lines, servers, devices, computers, statuses]);
  const { shown, touch } = useSteady(now);
  const { asks, checks, fresh, working } = shown.lines;

  const row = (l: Line) => (
    <Row key={l.id} title={l.title} detail={[l.detail, l.lastSeen ? lastSeen(l.lastSeen) : ''].filter(Boolean).join('\n')} count={l.count}
      label={lineLabel(l)} open={isOpen(l.route, path)} onPress={() => onOpen(l.route)} />
  );
  const part = (title: string, list: Line[]) => list.length > 0 && <View><Heading>{title}</Heading>{list.map(row)}</View>;

  const onPull = async () => {
    setPulling(true);
    await refresh();
    setPulling(false);
  };

  return (
    <>
    <ScrollView {...touch} contentContainerStyle={styles.page} refreshControl={<RefreshControl refreshing={pulling} onRefresh={() => void onPull()} />}>
      {asks.map((l) => {
        const conn = servers.find((s) => serverKey(s) === l.key)?.conn;
        if (l.question && l.session && conn) {
          return (
            <QuestionCard key={l.id} repo={l.key} conn={conn} session={l.session} title={l.who} question={l.question} readAt={l.readAt}
              onUnlock={() => void ask(conn)} onTerminal={() => onOpen(l.route)} onChange={readAsks} onSaid={setSaid} />
          );
        }
        return (
          <Card key={l.id}>
            <View accessible accessibilityLabel={lineLabel(l)} style={styles.words}>
              <Text style={[styles.title, { color: colors.text }]}>{l.title}</Text>
              <Text style={[styles.detail, { color: colors.text }]} numberOfLines={4}>{l.detail}</Text>
              {l.lastSeen ? <Text style={[styles.detail, { color: colors.muted }]}>{lastSeen(l.lastSeen)}</Text> : null}
            </View>
            <Button title="Open" tone="go" label={`Open the terminal: ${l.title}`} onPress={() => onOpen(l.route)} />
          </Card>
        );
      })}
      {/* Under the cards: above them it would move the next one. */}
      {said && <Text accessibilityLiveRegion="polite" style={[styles.detail, { color: colors.text }]}>{said}</Text>}
      {part('To check', checks)}
      {part('New', fresh)}
      {asks.length + checks.length + fresh.length === 0 && (
        <Text style={[styles.quiet, { color: colors.muted }]}>{shown.quiet}</Text>
      )}
      {part('Going on', working)}
      {shown.notices.length + shown.away.length > 0 && (
        <View>
          <Heading>Your computers</Heading>
          {[...shown.notices, ...shown.away].map((t) => (
            <Row key={t.id} title={t.text} open={isOpen(t.route, path)} onPress={() => onOpen(t.route)} />
          ))}
        </View>
      )}
    </ScrollView>
    {sheet}
    </>
  );
}

const styles = StyleSheet.create({
  page: { paddingHorizontal: 16, paddingTop: 4, paddingBottom: 32 },
  words: { gap: 4 },
  title: { fontSize: 16, fontWeight: '600' },
  detail: { fontSize: 15 },
  quiet: { fontSize: 16, textAlign: 'center', paddingVertical: 48, paddingHorizontal: 16 },
});
