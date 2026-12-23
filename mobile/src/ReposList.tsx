import { useMemo, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { computerLine, offLine } from './computerText';
import { isOpen, useOpenPath } from './PaneContext';
import { IconButton, Row, StateDot } from './parts';
import { dotOf, repoList, stateLine, waits, type ComputerGroup, type ListedRepo, type RepoStatus } from './repoStatus';
import { useRepoStatus } from './RepoStatusContext';
import { computerHref, repoHref } from './serverRoutes';
import { useServers } from './ServersContext';
import { useColors } from './theme';
import { useSteady } from './useSteady';

/** Every repo by computer, with its state in words and what waits there; then those connected on their own. */
export function ReposList({ onOpen }: { onOpen: (route: string) => void }) {
  const colors = useColors();
  const { servers, computers, refresh } = useServers();
  const { statuses } = useRepoStatus();
  const path = useOpenPath();
  const [pulling, setPulling] = useState(false);
  const now = useMemo(() => ({ ...repoList(servers, computers), statuses }), [servers, computers, statuses]);
  const { shown, touch } = useSteady(now);

  const known = (r: RepoStatus, group: ComputerGroup | null, id: string, name: string) => {
    const state = group?.computer.repos.find((x) => x.slug === id)?.state;
    const line = r.off ? offLine(state, group?.computer.status) : stateLine(r);
    const route = repoHref(r.key);
    return (
      <Row key={r.key} title={name} detail={line} count={waits(r)} left={<StateDot kind={dotOf(r, state)} />}
        trouble={r.status === 'rejected' || r.status === 'denied' || (r.off && state === 'failed')}
        open={isOpen(route, path)} onPress={() => onOpen(route)} />
    );
  };
  const listed = (row: ListedRepo, group: ComputerGroup) => {
    const r = shown.statuses.find((s) => s.key === row.key);
    return r ? known(r, group, row.id, row.name)
      : <Row key={row.id} title={row.name} detail={row.reason} left={<StateDot kind="off" />} />;
  };

  const onPull = async () => {
    setPulling(true);
    await refresh();
    setPulling(false);
  };

  return (
    <ScrollView {...touch} contentContainerStyle={styles.page} refreshControl={<RefreshControl refreshing={pulling} onRefresh={() => void onPull()} />}>
      {shown.groups.map((g) => (
        <View key={g.computer.id}>
          <View style={styles.head}>
            <Text accessibilityRole="header" style={[styles.name, { color: colors.muted }]}>{g.computer.name}</Text>
            <IconButton name="more" label={`${g.computer.name}: about this computer, or remove it`} onPress={() => onOpen(computerHref(g.computer.id))} />
          </View>
          {(g.instead ?? (g.computer.status === 'offline' ? computerLine(g.computer) : null)) && (
            <Text style={[styles.line, { color: g.instead && g.computer.status !== 'ok' ? colors.error : colors.muted }]}>{g.instead ?? computerLine(g.computer)}</Text>
          )}
          {g.rows.map((row) => listed(row, g))}
        </View>
      ))}
      {shown.singles.length > 0 && (
        <View>
          <View style={styles.head}>
            <Text accessibilityRole="header" style={[styles.name, { color: colors.muted }]}>Connected on their own</Text>
          </View>
          {shown.singles.map((key) => {
            const r = shown.statuses.find((s) => s.key === key);
            return r && known(r, null, key, r.name);
          })}
        </View>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { paddingHorizontal: 16, paddingTop: 4, paddingBottom: 32 },
  head: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 12, minHeight: 44 },
  name: { fontSize: 14, fontWeight: '600', flex: 1 },
  line: { fontSize: 15, paddingBottom: 8 },
});
