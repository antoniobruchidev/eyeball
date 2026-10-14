import { Stack } from 'expo-router';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Pressable, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { useQueue } from '@/QueueContext';
import TerminalView from '@/TerminalView';
import { VoiceMic } from '@/VoiceMic';
import { tabLabel } from '@/terminalSessions';
import { TerminalStream } from '@/terminalStream';
import { useColors } from '@/theme';
import { useTerminalSocket } from '@/useTerminalSocket';
import type { Connection } from '@/types';

function SessionView({ conn, sessionId }: { conn: Connection; sessionId: string }) {
  const colors = useColors();
  const { width } = useWindowDimensions();
  const stream = useMemo(() => new TerminalStream(), [sessionId]);
  const { status, error } = useTerminalSocket(conn, sessionId, stream);
  const pull = useCallback(async () => stream.take(), [stream]);
  return (
    <View style={{ flex: 1 }}>
      <TerminalView pull={pull} viewportWidth={width} dom={{ style: { flex: 1 }, scrollEnabled: false }} />
      {status !== 'live' && (
        <Text style={[styles.status, { color: status === 'error' ? colors.fail : colors.muted }]}>
          {status === 'ended' ? 'session ended' : status === 'error' ? error : 'connecting…'}
        </Text>
      )}
      <VoiceMic conn={conn} sessionId={sessionId} />
    </View>
  );
}

export default function TerminalScreen() {
  const colors = useColors();
  const { conn, role, terminalFlags, agentSessions } = useQueue();
  const [selected, setSelected] = useState<string | null>(null);
  const allowed = role === 'owner' && terminalFlags.terminal && terminalFlags.voice;
  useEffect(() => {
    if (!agentSessions.some((s) => s.id === selected)) setSelected(agentSessions[0]?.id ?? null);
  }, [agentSessions, selected]);
  if (!conn) return null;
  // The route is reachable by deep link for any token; only the owner may open a socket.
  if (!allowed) {
    return <Text style={[styles.status, { color: colors.muted }]}>The terminal is not available.</Text>;
  }
  return (
    <View style={{ flex: 1 }}>
      <Stack.Screen options={{ title: 'Terminal' }} />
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
      {selected ? <SessionView key={selected} conn={conn} sessionId={selected} />
        : <Text style={[styles.status, { color: colors.muted }]}>No Claude session is running.</Text>}
    </View>
  );
}

const styles = StyleSheet.create({
  tabs: { flexDirection: 'row', gap: 8, padding: 8 },
  tab: { borderWidth: 1, borderRadius: 6, paddingHorizontal: 10, paddingVertical: 6 },
  status: { padding: 12, fontSize: 13 },
});
