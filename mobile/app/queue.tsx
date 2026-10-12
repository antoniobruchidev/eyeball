import { Redirect, router, Stack } from 'expo-router';
import { useCallback, useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, RefreshControl, StyleSheet, Text, View } from 'react-native';
import { useQueue } from '@/QueueContext';
import { headerLine } from '@/review';
import { useColors } from '@/theme';

export default function QueueScreen() {
  const colors = useColors();
  const { conn, list, error, rejected, role, refresh } = useQueue();
  const [pulling, setPulling] = useState(false);

  const onPull = useCallback(async () => {
    setPulling(true);
    await refresh();
    setPulling(false);
  }, [refresh]);

  if (rejected) return <Redirect href={{ pathname: '/connect', params: { reason: 'rejected' } }} />;
  if (!conn) return <Redirect href="/connect" />;

  return (
    <>
      <Stack.Screen
        options={{
          headerRight: () => (
            <View style={styles.headerRight}>
              {role === 'tester' && (
                <Text style={[styles.pill, { color: colors.muted, borderColor: colors.border }]}>tester</Text>
              )}
              <Pressable
                onPress={() => router.push('/connect')}
                accessibilityRole="button"
                accessibilityLabel="Connection settings"
                hitSlop={12}
              >
                <Text style={{ color: colors.text, fontSize: 22 }}>⚙</Text>
              </Pressable>
            </View>
          ),
        }}
      />
      <FlatList
        data={list?.tasks ?? []}
        keyExtractor={(t) => String(t.id)}
        refreshControl={<RefreshControl refreshing={pulling} onRefresh={onPull} />}
        ListHeaderComponent={
          <View>
            {error && <Text style={[styles.banner, { color: colors.error, borderColor: colors.error }]}>{error}</Text>}
            {list && <Text style={[styles.header, { color: colors.muted }]}>{headerLine(list)}</Text>}
          </View>
        }
        ListEmptyComponent={
          list ? (
            <Text style={[styles.empty, { color: colors.muted }]}>Nothing awaiting review.</Text>
          ) : (
            <ActivityIndicator style={styles.empty} />
          )
        }
        renderItem={({ item }) => (
          <Pressable
            onPress={() => router.push({ pathname: '/check/[id]', params: { id: String(item.id) } })}
            style={[styles.row, { borderColor: colors.border }]}
            accessibilityRole="button"
          >
            <Text style={[styles.id, { color: colors.muted }]}>#{item.id}</Text>
            <Text style={[styles.title, { color: colors.text }]} numberOfLines={2}>
              {item.title}
            </Text>
            {item.priority !== 'normal' && (
              <Text style={[styles.priority, { color: item.priority === 'high' ? colors.fail : colors.muted }]}>
                {item.priority}
              </Text>
            )}
          </Pressable>
        )}
      />
    </>
  );
}

const styles = StyleSheet.create({
  headerRight: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  pill: { fontSize: 12, fontWeight: '600', borderWidth: 1, borderRadius: 10, paddingHorizontal: 8, paddingVertical: 2, overflow: 'hidden' },
  banner: { margin: 16, marginBottom: 0, padding: 10, borderWidth: 1, borderRadius: 8, fontSize: 14 },
  header: { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 6, fontSize: 13 },
  empty: { padding: 32, textAlign: 'center', fontSize: 15 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 16,
    paddingVertical: 14,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  id: { fontSize: 13, fontVariant: ['tabular-nums'], minWidth: 36 },
  title: { flex: 1, fontSize: 16 },
  priority: { fontSize: 12, fontWeight: '600', textTransform: 'uppercase' },
});
