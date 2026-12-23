import { router, Tabs } from 'expo-router';
import { StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { badge } from '@/forYou';
import { Icon } from '@/Icon';
import { usePane } from '@/PaneContext';
import { Count, IconButton } from '@/parts';
import { useRepoStatus } from '@/RepoStatusContext';
import { useColors } from '@/theme';

/** The two lists. On a tablet they stand beside the page instead (Sidebar), and these screens only fill it while it is empty. */
export default function TabsLayout() {
  const colors = useColors();
  const insets = useSafeAreaInsets();
  const { wide } = usePane();
  const { lines } = useRepoStatus();
  const n = badge(lines);
  return (
    <Tabs
      screenOptions={{
        headerShown: !wide,
        headerStyle: { backgroundColor: colors.page },
        headerTintColor: colors.text,
        headerShadowVisible: false,
        headerTitleAlign: 'left',
        headerTitleStyle: { fontSize: 24, fontWeight: '700' },
        tabBarActiveTintColor: colors.text,
        tabBarInactiveTintColor: colors.muted,
        tabBarStyle: wide ? { display: 'none' } : { height: 56 + insets.bottom, backgroundColor: colors.page, borderTopColor: colors.border },
        tabBarLabelStyle: { fontSize: 12, lineHeight: 16 },
        // The bar keeps its height, as the system's own does.
        tabBarAllowFontScaling: false,
        sceneStyle: { backgroundColor: colors.page },
      }}
    >
      <Tabs.Screen name="index" options={{
        title: 'For you',
        tabBarIcon: ({ color }) => (
          <View>
            <Icon name="list" color={color as string} />
            <View style={styles.badge}><Count n={n} fixed /></View>
          </View>
        ),
        tabBarAccessibilityLabel: n > 0 ? `For you, ${n} waiting` : 'For you',
      }} />
      <Tabs.Screen name="repos" options={{
        title: 'Repos',
        tabBarIcon: ({ color }) => <Icon name="repos" color={color as string} />,
        headerRight: () => <IconButton name="add" label="Connect a computer or repo" onPress={() => router.push('/connect')} />,
      }} />
    </Tabs>
  );
}

const styles = StyleSheet.create({
  badge: { position: 'absolute', left: 14, top: -5 },
});
