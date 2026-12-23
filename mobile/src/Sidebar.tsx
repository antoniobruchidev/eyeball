import { useEffect } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { badge } from './forYou';
import { ForYouList } from './ForYouList';
import { LIST_WIDTH } from './layout';
import { useOpenFromList, usePane, type TabName } from './PaneContext';
import { Count, IconButton } from './parts';
import { ReposList } from './ReposList';
import { useRepoStatus } from './RepoStatusContext';
import { useServers } from './ServersContext';
import { useColors } from './theme';

/** The two lists beside the page, where there is width for both. */
export function Sidebar() {
  const colors = useColors();
  const insets = useSafeAreaInsets();
  const { tab, show } = usePane();
  const { ready } = useServers();
  const { lines, watch } = useRepoStatus();
  const open = useOpenFromList();
  // Always in front, so it is not a screen that gets the focus.
  useEffect(() => watch(null), [watch]);
  const n = badge(lines);

  const choice = (name: TabName, title: string, count = 0) => (
    <Pressable onPress={() => show(name)} accessibilityRole="tab" accessibilityState={{ selected: tab === name }}
      accessibilityLabel={count > 0 ? `${title}, ${count} waiting` : title}
      style={[styles.choice, { borderColor: tab === name ? colors.text : 'transparent' }]}>
      <Text style={[styles.title, { color: tab === name ? colors.text : colors.muted }]}>{title}</Text>
      <Count n={count} />
    </Pressable>
  );

  return (
    <View style={[styles.side, { width: LIST_WIDTH + insets.left, paddingLeft: insets.left, paddingTop: insets.top, borderColor: colors.border, backgroundColor: colors.page }]}>
      <View style={styles.head} accessibilityRole="tablist">
        {choice('index', 'For you', n)}
        {choice('repos', 'Repos')}
        <View style={styles.space} />
        <IconButton name="add" label="Connect a computer or repo" onPress={() => open('/connect')} />
      </View>
      {ready && (tab === 'index' ? <ForYouList onOpen={open} /> : <ReposList onOpen={open} />)}
    </View>
  );
}

const styles = StyleSheet.create({
  side: { borderRightWidth: StyleSheet.hairlineWidth },
  head: { flexDirection: 'row', alignItems: 'center', gap: 16, paddingLeft: 16, paddingRight: 4, minHeight: 56 },
  choice: { flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 44, borderBottomWidth: 2 },
  title: { fontSize: 17, fontWeight: '600' },
  space: { flex: 1 },
});
