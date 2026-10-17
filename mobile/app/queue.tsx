import { Redirect, router, Stack } from 'expo-router';
import { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, FlatList, Pressable, RefreshControl, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import { CheckPane } from '@/CheckPane';
import { RolePicker } from '@/RolePicker';
import { byTier, hasPaid, pickerRoles, resolvePick, resolveTier, visible, type Tier } from '@/roles';
import { loadPick, loadTier, savePick, saveTier } from '@/rolePick';
import { isSplit } from '@/layout';
import { useQueue } from '@/QueueContext';
import { ServerTabs } from '@/ServerTabs';
import { useServers } from '@/ServersContext';
import { serverKey } from '@/servers';
import { headerLine, nextAfter } from '@/review';
import { waitingLine } from '@/devices';
import { showTerminalEntry } from '@/terminalSessions';
import { useColors } from '@/theme';

export default function QueueScreen() {
  const colors = useColors();
  const { conn, list, error, rejected, access, role, roles, refresh, terminalFlags, agentSessions } = useQueue();
  // Per-server prefs wait for the id: a migrated entry has none until its first config read.
  const { selected: server, waitingDevices, summaries } = useServers();
  const roomUnread = server ? summaries[serverKey(server)]?.room ?? 0 : 0;
  const serverId = server?.id ?? null;
  const [pulling, setPulling] = useState(false);
  const { width } = useWindowDimensions();
  const split = isSplit(width);
  // null: follow the top of the queue. 'none': caught up — kept until the
  // human taps a task, so the task just passed never flashes back while
  // the refresh that drops it is still in flight.
  const [selected, setSelected] = useState<number | 'none' | null>(null);
  useEffect(() => {
    if (!split) setSelected(null);
  }, [split]);
  const [pick, setPick] = useState<string | null>(null);
  const [tierPick, setTierPick] = useState<Tier | null>(null);
  useEffect(() => {
    setPick(null);
    setTierPick(null);
    setSelected(null);
    if (!serverId) return;
    let live = true;
    loadPick(serverId).then((p) => { if (live) setPick(p); });
    loadTier(serverId).then((t) => { if (live) setTierPick(t); });
    return () => { live = false; };
  }, [serverId]);
  const all = list?.tasks ?? [];
  const pickerList = pickerRoles(roles, all);
  const effective = resolvePick(pick, pickerList);
  const tier = resolveTier(tierPick, all);
  const inTier = byTier(all, tier);
  const tasks = visible(inTier, effective);
  const choose = (next: string | null) => {
    setPick(next);
    // Back to "follow the top" of the new list: the open check may be hidden now.
    setSelected(null);
    if (serverId) void savePick(serverId, next);
  };
  const chooseTier = (next: Tier | null) => {
    setTierPick(next);
    setSelected(null);
    if (serverId) void saveTier(serverId, next);
  };
  const shown = selected === 'none' ? null : selected ?? tasks[0]?.id ?? null;

  const onPull = useCallback(async () => {
    setPulling(true);
    await refresh();
    setPulling(false);
  }, [refresh]);

  if (!conn) return <Redirect href="/connect" />;

  const header = (
      <Stack.Screen
        options={{
          headerRight: () => (
            <View style={styles.headerRight}>
              {role !== 'owner' && (
                <Text style={[styles.pill, { color: colors.muted, borderColor: colors.border }]}>{role}</Text>
              )}
              {!access && !rejected && (
                <Pressable
                  onPress={() => router.push({ pathname: '/room', params: serverId ? { server: serverId } : {} })}
                  accessibilityRole="button"
                  accessibilityLabel={roomUnread > 0 ? `Room, ${roomUnread} unread` : 'Room'}
                  hitSlop={12}
                >
                  <Text style={{ color: colors.text, fontSize: 20 }}>💬</Text>
                  {roomUnread > 0 && (
                    <View style={[styles.badge, { backgroundColor: colors.fail }]}>
                      <Text style={{ color: colors.onAccent, fontSize: 10, fontWeight: '700' }}>{roomUnread > 99 ? '99+' : roomUnread}</Text>
                    </View>
                  )}
                </Pressable>
              )}
              {showTerminalEntry(role, terminalFlags, agentSessions) && (
                <Pressable
                  onPress={() => router.push('/terminal')}
                  accessibilityRole="button"
                  accessibilityLabel="Open the Claude terminal"
                  hitSlop={12}
                >
                  <Text style={{ color: colors.text, fontSize: 20 }}>⌨</Text>
                </Pressable>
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
  );

  const picker = (
    <RolePicker
      roles={pickerList}
      pick={effective}
      count={(p) => visible(inTier, p).length}
      onPick={choose}
      tier={hasPaid(all)
        ? { pick: tier, count: (t) => visible(byTier(all, t), effective).length, onPick: chooseTier }
        : undefined}
    />
  );

  // Only this tab's token is refused: the other tabs stay reachable above.
  const refused = (
    <View style={styles.refused}>
      <Text style={[styles.empty, { color: colors.error }]}>Token rejected — re-enter it</Text>
      <Pressable
        onPress={() => router.push({ pathname: '/connect', params: { reason: 'rejected' } })}
        style={[styles.button, { backgroundColor: colors.pass }]}
        accessibilityRole="button"
      >
        <Text style={{ color: colors.onAccent, fontSize: 16, fontWeight: '600' }}>Re-enter token</Text>
      </Pressable>
    </View>
  );

  // The server knows this phone but the owner has not (or will not) let it in; the 5 s poll flips this to the queue.
  const gated = (
    <Text style={[styles.empty, { color: access === 'denied' ? colors.error : colors.muted }]}>
      {access === 'denied'
        ? `This phone is not allowed on ${server?.project ?? conn.host}.`
        : 'Waiting for the owner to let this phone in.'}
    </Text>
  );

  // Owner servers only: the poll never counts devices for any other role.
  const waiting = serverId && role === 'owner' ? waitingDevices[serverId] ?? 0 : 0;
  const deviceBanner = waiting > 0 ? (
    <Pressable
      onPress={() => router.push({ pathname: '/devices', params: { server: serverId! } })}
      style={[styles.banner, { borderColor: colors.border, backgroundColor: colors.card }]}
      accessibilityRole="button"
    >
      <Text style={{ color: colors.text, fontSize: 14, fontWeight: '600' }}>{waitingLine(waiting)}</Text>
    </Pressable>
  ) : null;

  const queue = access ? gated : rejected ? refused : (
      <FlatList
        data={tasks}
        keyExtractor={(t) => String(t.id)}
        refreshControl={<RefreshControl refreshing={pulling} onRefresh={onPull} />}
        ListHeaderComponent={
          <View>
            {deviceBanner}
            {error && <Text style={[styles.banner, { color: colors.error, borderColor: colors.error }]}>{error}</Text>}
            {list && <Text style={[styles.header, { color: colors.muted }]}>{headerLine({ ...list, tasks })}</Text>}
          </View>
        }
        ListEmptyComponent={
          list ? (
            <Text style={[styles.empty, { color: colors.muted }]}>{all.length > 0 ? 'Nothing for this filter.' : 'Nothing awaiting review.'}</Text>
          ) : (
            <ActivityIndicator style={styles.empty} />
          )
        }
        renderItem={({ item }) => (
          <Pressable
            onPress={() =>
              split
                ? setSelected(item.id)
                : router.push({ pathname: '/check/[id]', params: { id: String(item.id) } })
            }
            style={[styles.row, { borderColor: colors.border }, split && item.id === shown && { backgroundColor: colors.card }]}
            accessibilityRole="button"
          >
            <Text style={[styles.id, { color: colors.muted }]}>#{item.id}</Text>
            <Text style={[styles.title, { color: colors.text }]} numberOfLines={2}>
              {item.title}
            </Text>
            {pickerList.length > 0 && effective === null && item.role ? (
              <Text style={[styles.roleTag, { color: colors.muted, borderColor: colors.border }]}>{item.role}</Text>
            ) : null}
            {pickerList.length > 0 && effective !== null && !item.role ? (
              <Text style={[styles.roleTag, { color: colors.muted, borderColor: colors.border }]}>any role</Text>
            ) : null}
            {item.paid === true ? (
              <Text style={[styles.roleTag, { color: colors.text, borderColor: colors.muted }]}>paid</Text>
            ) : null}
            {item.kind === 'probe' ? (
              <Text style={[styles.roleTag, { color: colors.fail, borderColor: colors.fail }]}>probe</Text>
            ) : null}
            {item.priority !== 'normal' && (
              <Text style={[styles.priority, { color: item.priority === 'high' ? colors.fail : colors.muted }]}>
                {item.priority}
              </Text>
            )}
          </Pressable>
        )}
      />
  );

  if (!split) return (<>{header}<View style={{ flex: 1 }}><ServerTabs />{picker}{queue}</View></>);

  return (
    <>
      {header}
      <View style={styles.split}>
        <View style={[styles.splitList, { borderColor: colors.border }]}><ServerTabs />{picker}{queue}</View>
        <View style={styles.splitPane}>
          {access ? null : shown === null || rejected ? (
            <Text style={[styles.empty, { color: colors.muted }]}>All caught up.</Text>
          ) : (
            <CheckPane
              key={shown}
              id={shown}
              leaveLabel="Next check"
              onDone={() => setSelected(nextAfter(tasks, shown) ?? 'none')}
            />
          )}
        </View>
      </View>
    </>
  );
}

const styles = StyleSheet.create({
  split: { flex: 1, flexDirection: 'row' },
  splitList: { width: 340, borderRightWidth: StyleSheet.hairlineWidth },
  splitPane: { flex: 1 },
  headerRight: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  badge: { position: 'absolute', top: -6, right: -10, minWidth: 16, height: 16, borderRadius: 8, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 3 },
  pill: { fontSize: 12, fontWeight: '600', borderWidth: 1, borderRadius: 10, paddingHorizontal: 8, paddingVertical: 2, overflow: 'hidden' },
  banner: { margin: 16, marginBottom: 0, padding: 10, borderWidth: 1, borderRadius: 8, fontSize: 14 },
  header: { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 6, fontSize: 13 },
  empty: { padding: 32, textAlign: 'center', fontSize: 15 },
  refused: { alignItems: 'center' },
  button: { borderRadius: 8, paddingVertical: 12, paddingHorizontal: 24 },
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
  roleTag: { fontSize: 11, borderWidth: 1, borderRadius: 8, paddingHorizontal: 6, overflow: 'hidden' },
  priority: { fontSize: 12, fontWeight: '600', textTransform: 'uppercase' },
});
