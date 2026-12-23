import type { ComponentType } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { ConnectIntro } from './ConnectIntro';
import { useOpenFromList, useTabScreen, type TabName } from './PaneContext';
import { useServers } from './ServersContext';
import { useColors } from './theme';
import { useWatch } from './useWatch';

/** One of the two lists as a screen of its own; beside the list, what stands where a page would be. */
export function TabScreen({ name, List }: { name: TabName; List: ComponentType<{ onOpen: (route: string) => void }> }) {
  const colors = useColors();
  const { wide } = useTabScreen(name);
  const { ready, servers, computers } = useServers();
  const open = useOpenFromList();
  useWatch(null, !wide);
  if (!ready) return null;
  if (servers.length === 0 && computers.length === 0) return <ConnectIntro />;
  if (!wide) return <List onOpen={open} />;
  return <View style={styles.empty}><Text style={[styles.text, { color: colors.muted }]}>Choose something on the left.</Text></View>;
}

const styles = StyleSheet.create({
  empty: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 24 },
  text: { fontSize: 16 },
});
