import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { Stack, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { useQueue } from '@/QueueContext';
import { useServers } from '@/ServersContext';
import TerminalView from '@/TerminalView';
import { ReplySheet } from '@/ReplySheet';
import { loadSpeaker, saveSpeaker } from '@/speakerPref';
import { VoiceMic } from '@/VoiceMic';
import { tabLabel } from '@/terminalSessions';
import { TerminalStream } from '@/terminalStream';
import { staysAwake } from '@/keepAwake';
import { useColors } from '@/theme';
import { useTerminalSocket } from '@/useTerminalSocket';
import type { Connection } from '@/types';

const AWAKE_CHECK_MS = 2000;

/** Holds the phone awake while Claude is answering (see `staysAwake`), and
 * releases it when the answer is over or the screen closes. */
function useHoldAwake(stream: TerminalStream, speaking: boolean, tag: string) {
  const [awake, setAwake] = useState(false);
  useEffect(() => {
    const check = () => setAwake(staysAwake({ now: Date.now(), lastOutputAt: stream.lastOutputAt, speaking }));
    check();
    const timer = setInterval(check, AWAKE_CHECK_MS);
    return () => clearInterval(timer);
  }, [stream, speaking]);
  useEffect(() => {
    if (!awake) return;
    activateKeepAwakeAsync(tag).catch(() => {});
    return () => { deactivateKeepAwake(tag).catch(() => {}); };
  }, [awake, tag]);
}

function SessionView({ conn, sessionId, speakerOn }: { conn: Connection; sessionId: string; speakerOn: boolean }) {
  const colors = useColors();
  const { width } = useWindowDimensions();
  const stream = useMemo(() => new TerminalStream(), [sessionId]);
  const { status, error } = useTerminalSocket(conn, sessionId, stream);
  const [micHeight, setMicHeight] = useState(0);
  const pull = useCallback(async () => stream.take(), [stream]);
  const [speaking, setSpeaking] = useState(false);
  useHoldAwake(stream, speaking, sessionId);
  return (
    <View style={{ flex: 1 }}>
      <TerminalView pull={pull} viewportWidth={width} dom={{ style: { flex: 1 }, scrollEnabled: false }} />
      {status !== 'live' && (
        <Text style={[styles.status, { color: status === 'error' ? colors.fail : colors.muted }]}>
          {status === 'ended' ? 'session ended' : status === 'error' ? error : 'connecting…'}
        </Text>
      )}
      <View onLayout={(e) => setMicHeight(e.nativeEvent.layout.height)}>
        <VoiceMic conn={conn} sessionId={sessionId} />
      </View>
      <ReplySheet conn={conn} sessionId={sessionId} stream={stream} speakerOn={speakerOn} bottomOffset={micHeight} onSpeaking={setSpeaking} />
    </View>
  );
}

export default function TerminalScreen() {
  const colors = useColors();
  const { conn, role, terminalFlags, agentSessions } = useQueue();
  const serverId = useServers().selected?.id ?? null;
  // Set when the catch-up screen opens a session waiting on a permission prompt.
  const { session: wanted } = useLocalSearchParams<{ session?: string }>();
  const [selected, setSelected] = useState<string | null>(null);
  const [speakerOn, setSpeakerOn] = useState(true);
  useEffect(() => {
    setSpeakerOn(true);
    if (!serverId) return;
    let alive = true;
    loadSpeaker(serverId).then((on) => { if (alive) setSpeakerOn(on); });
    return () => { alive = false; };
  }, [serverId]);
  const allowed = role === 'owner' && terminalFlags.terminal && terminalFlags.voice;
  useEffect(() => {
    if (agentSessions.some((s) => s.id === selected)) return;
    setSelected(agentSessions.some((s) => s.id === wanted) ? wanted! : agentSessions[0]?.id ?? null);
  }, [agentSessions, selected, wanted]);
  if (!conn) return null;
  // The route is reachable by deep link for any token; only the owner may open a socket.
  if (!allowed) {
    return <Text style={[styles.status, { color: colors.muted }]}>The terminal is not available.</Text>;
  }
  return (
    <View style={{ flex: 1 }}>
      <Stack.Screen options={{
        title: 'Terminal',
        headerRight: () => (
          <Pressable
            onPress={() => { const next = !speakerOn; setSpeakerOn(next); if (serverId) void saveSpeaker(serverId, next); }}
            accessibilityLabel={speakerOn ? 'Mute replies' : 'Read replies aloud'}
            accessibilityRole="button"
            hitSlop={12}
          >
            <Text style={{ fontSize: 20, color: colors.text }}>{speakerOn ? '🔈' : '🔇'}</Text>
          </Pressable>
        ),
      }} />
      {agentSessions.length > 1 && (
        <View style={styles.tabs}>
          {agentSessions.map((s) => (
            <Pressable key={s.id} onPress={() => setSelected(s.id)} accessibilityRole="tab"
              style={[styles.tab, { borderColor: s.id === selected ? colors.text : colors.border }]}>
              <Text style={{ color: s.id === selected ? colors.text : colors.muted }}>{tabLabel(s)}</Text>
            </Pressable>
          ))}
        </View>
      )}
      {selected ? <SessionView key={selected} conn={conn} sessionId={selected} speakerOn={speakerOn} />
        : <Text style={[styles.status, { color: colors.muted }]}>No Claude session is running.</Text>}
    </View>
  );
}

const styles = StyleSheet.create({
  tabs: { flexDirection: 'row', gap: 8, padding: 8 },
  tab: { borderWidth: 1, borderRadius: 6, paddingHorizontal: 10, paddingVertical: 6 },
  status: { padding: 12, fontSize: 13 },
});
