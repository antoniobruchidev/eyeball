import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { describeError, type InboxItem } from '@/api';
import { voiceOffReason } from '@/claudeButton';
import { ClaudeVoiceCard } from '@/ClaudeVoiceCard';
import { InboxItemCard } from '@/InboxItemCard';
import { itemRoute, sortInbox } from '@/inbox';
import { staysAwake } from '@/keepAwake';
import { isRecording } from '@/micState';
import { Button, Heading } from '@/parts';
import { ReplyControls } from '@/ReplyControls';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { stateLine } from '@/repoStatus';
import { repoHref } from '@/serverRoutes';
import { useServers } from '@/ServersContext';
import { agentSessions } from '@/terminalSessions';
import { useColors } from '@/theme';
import { useClaudeVoice, useTerminalFlags } from '@/useClaudeVoice';
import { useReadAloud } from '@/useReadAloud';
import { useWatch } from '@/useWatch';

/** What Claude left in this repo while the owner was away: questions first, then a message to it by voice, then its
 * replies, which play when tapped, and the files it sent. */
function ClaudeScreen({ repo }: { repo: OpenRepo }) {
  const colors = useColors();
  const router = useRouter();
  const { dismiss } = useServers();
  const { key, status } = repo;
  useWatch(key);
  const flags = useTerminalFlags(repo);
  const { voice, sheet, locked, unlock } = useClaudeVoice(repo);
  const { state, dispatch, play } = useReadAloud(repo);
  const [picked, setPicked] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const awake = staysAwake(state.phase, voice.state.kind);
  useEffect(() => {
    if (!awake) return;
    const tag = 'claude';
    activateKeepAwakeAsync(tag).catch(() => {});
    return () => { deactivateKeepAwake(tag).catch(() => {}); };
  }, [awake]);

  const items = sortInbox(status.items);
  const questions = items.filter((i) => i.kind === 'permission');
  const rest = items.filter((i) => i.kind !== 'permission');
  const sessions = agentSessions(status.sessions ?? []);
  const session = sessions.find((s) => s.id === picked)?.id ?? sessions[0]?.id ?? '';
  const speaking = 'target' in voice.state && voice.state.target?.server === key;

  const open = (item: InboxItem) => {
    const route = itemRoute(key, item);
    setError(null);
    if (route) router.push(route as never);
    else play(item).catch((e) => setError(describeError(e)));
  };
  const remove = (item: InboxItem) => {
    if (state.reply?.id === item.id) dispatch({ type: 'close' });
    dismiss(key, item.id);
  };
  const card = (item: InboxItem) => (
    <InboxItemCard key={item.id} item={item} playing={state.reply?.id === item.id} onOpen={() => open(item)} onDismiss={() => remove(item)} />
  );

  return (
    <View style={styles.fill}>
      <ScrollView contentContainerStyle={styles.page}>
        {status.status !== 'ok' && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.error }]}>{stateLine(status)}</Text>}
        {questions.map(card)}
        {flags && !flags.terminal ? (
          <Text style={[styles.text, { color: colors.muted }]}>The terminal is off here. On the computer, start this repo with --terminal to talk to Claude.</Text>
        ) : sessions.length === 0 && !speaking ? status.sessions && (
          <View style={styles.part}>
            <Text style={[styles.text, { color: colors.muted }]}>Claude is not running here. Start it in the terminal.</Text>
            <Button title="Open the terminal" onPress={() => router.push(repoHref(key, 'terminal') as never)} />
          </View>
        ) : flags?.voice || speaking ? (
          <ClaudeVoiceCard serverKey={key} title="Talk to Claude" sessions={sessions} session={session} onSession={setPicked}
            voice={voice} locked={locked} onUnlock={() => void unlock()} />
        ) : flags && (
          <Text style={[styles.text, { color: colors.muted }]}>{voiceOffReason(flags.voiceStatus, flags.voiceReason)}</Text>
        )}
        {error && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.error }]}>{error}</Text>}
        {rest.length > 0 && <View style={styles.part}><Heading>New</Heading>{rest.map(card)}</View>}
        {items.length === 0 && status.status === 'ok' && <Text style={[styles.text, styles.none, { color: colors.muted }]}>Nothing new from Claude.</Text>}
      </ScrollView>
      {state.reply && state.phase !== 'idle' && (
        <View style={[styles.player, { backgroundColor: colors.page, borderColor: colors.border }]}>
          {state.phase === 'ready' ? (
            <View style={styles.row}>
              <Text style={[styles.paused, { color: colors.muted }]}>Paused</Text>
              <Button title="Play" onPress={() => { if (!isRecording()) dispatch({ type: 'play' }); }} />
              <Button title="Close" onPress={() => dispatch({ type: 'close' })} />
            </View>
          ) : (
            <ReplyControls state={state} dispatch={dispatch} />
          )}
        </View>
      )}
      {sheet}
    </View>
  );
}

export default repoScreen('claude', ClaudeScreen);

const styles = StyleSheet.create({
  fill: { flex: 1 },
  page: { padding: 16, gap: 14 },
  part: { gap: 8 },
  text: { fontSize: 15, lineHeight: 21 },
  none: { textAlign: 'center', paddingVertical: 24 },
  player: { borderTopWidth: 1, padding: 12, gap: 8, maxHeight: '55%' },
  row: { flexDirection: 'row', gap: 12, justifyContent: 'flex-end' },
  paused: { flex: 1, alignSelf: 'center' },
});
