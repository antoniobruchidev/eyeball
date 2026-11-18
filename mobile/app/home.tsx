import { Redirect, router, useFocusEffect } from 'expo-router';
import { useCallback, useMemo, useRef, useState } from 'react';
import { Alert, AppState, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { listTerminalSessions } from '@/api';
import { cardLine, claudeRunning } from '@/homeCard';
import { startPolling } from '@/polling';
import { serverHref } from '@/serverRoutes';
import { serverKey, type Server } from '@/servers';
import { useServers } from '@/ServersContext';
import { inboxTotal } from '@/serverStatus';
import { useColors } from '@/theme';

const POLL_MS = 5000;

/** One card per server: tap to open it full screen, long-press to remove. Above them the catch-up row; below, + Add server. */
export default function HomeScreen() {
  const colors = useColors();
  const { ready, servers, summaries, roles, remove } = useServers();
  const owners = useMemo(() => servers.filter((s) => s.id !== null && roles[s.id] === 'owner'), [servers, roles]);
  const ownersRef = useRef(owners);
  ownersRef.current = owners;
  const ownerKeys = owners.map(serverKey).join(',');
  // Whether Claude runs, by server key; null when the read failed, absent for anything but an owner server.
  const [claude, setClaude] = useState<Record<string, boolean | null>>({});

  // Only while Home is in front: the terminal sessions are an owner-only read, asked of owner servers alone.
  useFocusEffect(useCallback(() => {
    let live = true;
    const tick = () => {
      for (const s of ownersRef.current) {
        const key = serverKey(s);
        listTerminalSessions(s.conn).then(
          (sessions) => claudeRunning(sessions),
          () => null,
        ).then((on) => {
          if (live) setClaude((prev) => (prev[key] === on ? prev : { ...prev, [key]: on }));
        });
      }
    };
    const stop = startPolling(tick, POLL_MS, AppState);
    return () => { live = false; stop(); };
    // ownerKeys restarts the poll when an owner server joins or leaves, so it is asked at once.
  }, [ownerKeys]));

  if (!ready) return null;
  if (servers.length === 0) return <Redirect href="/connect" />;

  const waiting = inboxTotal(summaries);

  const confirmRemove = (key: string, label: string) => {
    Alert.alert(`Remove ${label}`, 'Its checks stop showing on this phone.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: () => void remove(key) },
    ]);
  };

  const card = (s: Server) => {
    const key = serverKey(s);
    const label = s.project ?? s.conn.host;
    const summary = summaries[key];
    const isOwner = s.id !== null && roles[s.id] === 'owner';
    const line = cardLine(summary, isOwner ? claude[key] ?? null : null);
    const trouble = summary?.status === 'rejected' || summary?.status === 'denied';
    return (
      <Pressable
        key={key}
        onPress={() => router.push(serverHref(key) as never)}
        onLongPress={() => confirmRemove(key, label)}
        accessibilityRole="button"
        accessibilityLabel={`${label}, ${line}`}
        accessibilityHint="Long-press to remove"
        style={[styles.card, { borderColor: colors.border, backgroundColor: colors.card }, summary?.status === 'offline' && styles.offline]}
      >
        <Text style={[styles.label, { color: colors.text }]} numberOfLines={1}>{label}</Text>
        <Text style={[styles.address, { color: colors.muted }]} numberOfLines={1}>{`${s.conn.host}:${s.conn.port}`}</Text>
        <Text style={[styles.line, { color: trouble ? colors.error : colors.muted }]} numberOfLines={1}>{line}</Text>
      </Pressable>
    );
  };

  return (
    <ScrollView contentContainerStyle={styles.page}>
      <Pressable
        onPress={() => router.push('/inbox')}
        accessibilityRole="button"
        accessibilityLabel={waiting > 0 ? `Catch up, ${waiting} waiting` : 'Catch up'}
        style={[styles.row, { borderColor: colors.border }]}
      >
        <Text style={[styles.rowText, { color: colors.text }]}>Catch up ▸</Text>
        <Text style={[styles.count, { color: waiting > 0 ? colors.onAccent : colors.muted, backgroundColor: waiting > 0 ? colors.fail : 'transparent' }]}>
          {waiting}
        </Text>
      </Pressable>
      {servers.map(card)}
      <Pressable
        onPress={() => router.push({ pathname: '/connect', params: { mode: 'add' } })}
        accessibilityRole="button"
        accessibilityLabel="Add a server"
        style={[styles.row, { borderColor: colors.border }]}
      >
        <Text style={[styles.rowText, { color: colors.muted }]}>+ Add server</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 16, gap: 12 },
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', borderWidth: 1, borderRadius: 10, paddingHorizontal: 16, paddingVertical: 14 },
  rowText: { fontSize: 16, fontWeight: '600' },
  count: {
    fontSize: 13, fontWeight: '700', minWidth: 22, textAlign: 'center',
    borderRadius: 11, paddingHorizontal: 6, paddingVertical: 1, overflow: 'hidden', fontVariant: ['tabular-nums'],
  },
  card: { borderWidth: 1, borderRadius: 10, paddingHorizontal: 16, paddingVertical: 14, gap: 2 },
  offline: { opacity: 0.55 },
  label: { fontSize: 17, fontWeight: '600' },
  address: { fontSize: 13 },
  line: { fontSize: 14, marginTop: 4 },
});
