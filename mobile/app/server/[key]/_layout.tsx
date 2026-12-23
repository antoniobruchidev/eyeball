import { Redirect, router, Stack, Tabs, useFocusEffect, useLocalSearchParams, useSegments } from 'expo-router';
import { useCallback, useRef } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { repoLine } from '@/computerText';
import { allowedTab, keyFromParam, serverHref, tabsFor, unreadYet, type TabName } from '@/serverRoutes';
import { serverKey } from '@/servers';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';

/** The tabs this layout has a screen for, in tab-bar order. */
const SCREENS: { name: TabName; title: string; icon: string }[] = [
  { name: 'queue', title: 'Queue', icon: '☑' },
  { name: 'room', title: 'Room', icon: '💬' },
  { name: 'devices', title: 'Devices', icon: '📱' },
  { name: 'files', title: 'Files', icon: '📁' },
  { name: 'services', title: 'Services', icon: '⚙' },
  { name: 'shells', title: 'Shells', icon: '⌨' },
];

const badge = (n: number) => (n > 0 ? (n > 99 ? '99+' : n) : undefined);

/** One server full screen: its tabs by role, under a header naming it. The screens inside read it as the selected server. */
export default function ServerLayout() {
  const colors = useColors();
  const { key: param } = useLocalSearchParams<{ key: string }>();
  const key = keyFromParam(param);
  const { ready, servers, computers, selected, roles, summaries, waitingDevices, select } = useServers();
  const server = servers.find((s) => serverKey(s) === key) ?? null;
  const segments = useSegments() as string[];
  const selectedKey = selected ? serverKey(selected) : null;

  // While in front, this server is the selected one; a screen pushed over it (Connect) may have picked another.
  useFocusEffect(useCallback(() => {
    if (key && server && selectedKey !== key) select(key);
  }, [key, server, selectedKey, select]));

  // Until the selection has caught up once, the tabs would show the last server's queue: render nothing.
  const caughtUp = useRef(false);
  if (server && selectedKey === key) caughtUp.current = true;

  if (!ready) return null;
  if (!key || !server) return <Redirect href="/home" />;

  const instead = (text: string) => (
    <>
      <Stack.Screen options={{ title: server.project ?? server.conn.host, headerRight: undefined }} />
      <Text style={[styles.off, { color: colors.muted }]}>{text}</Text>
    </>
  );
  // None of its tabs may ask it anything now.
  if (server.off) return instead(repoLine(server.state, computers.find((c) => c.id === server.computer)?.status));

  // Unknown role (config not read yet, or an id-less entry) is treated as the restricted set.
  const role = roles[key];
  // `href: null` only hides the button; a deep link would still mount the tab, so a tab this role may not have goes to the queue.
  const tab = segments[0] === 'server' ? segments[2] : undefined;
  // On a cold start a buzz may open one before the role is known.
  if (tab && !allowedTab(role, tab) && unreadYet(role, !!server.computer, summaries[key]?.status)) return instead('Connecting…');
  if (tab && !allowedTab(role, tab)) return <Redirect href={serverHref(key, 'queue') as never} />;
  const shown = new Set(tabsFor(role));
  const room = summaries[key]?.room ?? 0;
  const devices = role === 'owner' ? waitingDevices[key] ?? 0 : 0;

  const header = (
    <Stack.Screen
      options={{
        title: server.project ?? server.conn.host,
        headerRight: () => (
          <View style={styles.headerRight}>
            {role !== undefined && role !== 'owner' && (
              <Text style={[styles.pill, { color: colors.muted, borderColor: colors.border }]}>{role}</Text>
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

  if (!caughtUp.current) return header;

  return (
    <>
      {header}
      <Tabs
        screenOptions={{
          headerShown: false,
          tabBarHideOnKeyboard: true,
          tabBarActiveTintColor: colors.text,
          tabBarInactiveTintColor: colors.muted,
          tabBarStyle: { backgroundColor: colors.page, borderTopColor: colors.border },
          sceneStyle: { backgroundColor: colors.page },
        }}
      >
        {SCREENS.map((t) => (
          <Tabs.Screen
            key={t.name}
            name={t.name}
            options={{
              title: t.title,
              href: shown.has(t.name) ? undefined : null,
              tabBarIcon: ({ color }) => <Text style={{ color, fontSize: 18 }}>{t.icon}</Text>,
              tabBarBadge: t.name === 'room' ? badge(room) : t.name === 'devices' ? badge(devices) : undefined,
              tabBarAccessibilityLabel:
                t.name === 'room' && room > 0 ? `Room, ${room} unread`
                  : t.name === 'devices' && devices > 0 ? `Devices, ${devices} waiting`
                    : undefined,
            }}
          />
        ))}
      </Tabs>
    </>
  );
}

const styles = StyleSheet.create({
  off: { padding: 32, textAlign: 'center', fontSize: 15 },
  headerRight: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  pill: { fontSize: 12, fontWeight: '600', borderWidth: 1, borderRadius: 10, paddingHorizontal: 8, paddingVertical: 2, overflow: 'hidden' },
});
