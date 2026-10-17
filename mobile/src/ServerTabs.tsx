import { router } from 'expo-router';
import { Alert, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useServers } from './ServersContext';
import { serverKey } from './servers';
import { inboxTotal } from './serverStatus';
import { useColors } from './theme';

/** One tab per repo: tap to switch, long-press to remove; the tray opens the catch-up screen; + adds a server. */
export function ServerTabs() {
  const colors = useColors();
  const { servers, selected, summaries, select, remove } = useServers();
  const waiting = inboxTotal(summaries);

  const confirmRemove = (key: string, label: string) => {
    Alert.alert(`Remove ${label}`, 'Its checks stop showing on this phone.', [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Remove', style: 'destructive', onPress: () => void remove(key) },
    ]);
  };

  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.bar} contentContainerStyle={styles.row}>
      {servers.map((s) => {
        const key = serverKey(s);
        const label = s.project ?? s.conn.host;
        const on = s === selected;
        const summary = summaries[key];
        const offline = summary?.status === 'offline';
        const rejected = summary?.status === 'rejected';
        const awaiting = summary?.status === 'waiting';
        const denied = summary?.status === 'denied';
        const badge = summary?.status === 'ok' ? summary.pending + summary.inbox : 0;
        return (
          <Pressable
            key={key}
            onPress={() => select(key)}
            onLongPress={() => confirmRemove(key, label)}
            accessibilityRole="tab"
            accessibilityState={{ selected: on }}
            accessibilityHint={offline ? 'offline' : rejected ? 'token rejected' : awaiting ? 'waiting for approval' : denied ? 'not allowed' : undefined}
            style={[
              styles.tab,
              { borderColor: on ? colors.text : colors.border, backgroundColor: on ? colors.card : 'transparent' },
              offline && styles.offline,
            ]}
          >
            <View style={styles.line}>
              <Text style={{ color: colors.text, fontSize: 14 }} numberOfLines={1}>{label}</Text>
              {badge > 0 && (
                <Text style={[styles.badge, { color: colors.onAccent, backgroundColor: colors.fail }]}>{badge}</Text>
              )}
            </View>
            {rejected && <Text style={[styles.note, { color: colors.error }]}>token rejected</Text>}
            {awaiting && <Text style={[styles.note, { color: colors.muted }]}>Waiting for approval</Text>}
            {denied && <Text style={[styles.note, { color: colors.error }]}>Not allowed</Text>}
          </Pressable>
        );
      })}
      <Pressable
        onPress={() => router.push('/inbox')}
        accessibilityRole="button"
        accessibilityLabel={waiting > 0 ? `Catch up, ${waiting} waiting` : 'Catch up'}
        hitSlop={8}
        style={[styles.tab, { borderColor: colors.border }]}
      >
        <View style={styles.line}>
          <Text style={{ color: colors.muted, fontSize: 14 }}>📥</Text>
          {waiting > 0 && (
            <Text style={[styles.badge, { color: colors.onAccent, backgroundColor: colors.fail }]}>{waiting}</Text>
          )}
        </View>
      </Pressable>
      <Pressable
        onPress={() => router.push({ pathname: '/connect', params: { mode: 'add' } })}
        accessibilityRole="button"
        accessibilityLabel="Add a server"
        hitSlop={8}
        style={[styles.tab, { borderColor: colors.border }]}
      >
        <Text style={{ color: colors.muted, fontSize: 14 }}>+</Text>
      </Pressable>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  bar: { flexGrow: 0 },
  row: { gap: 8, paddingHorizontal: 16, paddingTop: 10, alignItems: 'center' },
  tab: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 6, maxWidth: 220 },
  offline: { opacity: 0.45 },
  line: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  badge: {
    fontSize: 11, fontWeight: '700', minWidth: 18, textAlign: 'center',
    borderRadius: 9, paddingHorizontal: 5, overflow: 'hidden', fontVariant: ['tabular-nums'],
  },
  note: { fontSize: 11, marginTop: 1 },
});
