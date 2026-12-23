import { Stack } from 'expo-router';
import * as ScreenOrientation from 'expo-screen-orientation';
import { StatusBar } from 'expo-status-bar';
import { useEffect } from 'react';
import { Dimensions, StyleSheet, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { isPhone } from '@/layout';
import { NotificationTaps } from '@/NotificationTaps';
import { PaneProvider, usePane } from '@/PaneContext';
import { quietForeground } from '@/push';
import { QueueProvider } from '@/QueueContext';
import { RepoPowerProvider } from '@/RepoPowerContext';
import { RepoStatusProvider } from '@/RepoStatusContext';
import { ServersProvider } from '@/ServersContext';
import { Sidebar } from '@/Sidebar';
import { TerminalLockProvider } from '@/TerminalLockContext';
import { useColors } from '@/theme';

quietForeground();

/** A link that opens a page puts the lists beneath it, so that there is a way back. */
export const unstable_settings = { anchor: '(tabs)' };

/** The pages, and beside them the lists where there is width. The pages keep their place in the tree, so turning the
 * tablet keeps what is open. */
function Panes() {
  const colors = useColors();
  const { wide } = usePane();
  const insets = useSafeAreaInsets();
  return (
    <View style={[styles.panes, { backgroundColor: colors.page }]}>
      {wide ? <Sidebar /> : null}
      <View style={styles.page}>
        <Stack
          screenOptions={({ navigation, route }) => {
            // Beside the list, only a page opened from another page has something to go back to.
            const first = wide && navigation.getState().routes.findIndex((r: { key: string }) => r.key === route.key) <= 1;
            return {
              headerStyle: { backgroundColor: colors.page },
              headerTintColor: colors.text,
              headerShadowVisible: false,
              // Pages reach the bottom of the screen, where the phone has its own bar.
              contentStyle: { backgroundColor: colors.page, paddingBottom: insets.bottom },
              headerBackButtonDisplayMode: 'minimal',
              animation: wide ? 'none' : 'default',
              ...(first ? { headerBackVisible: false, headerLeft: () => null } : {}),
            };
          }}
        >
          <Stack.Screen name="(tabs)" options={{ headerShown: false, title: 'Eyeball', contentStyle: { backgroundColor: colors.page } }} />
          <Stack.Screen name="connect" options={{ title: 'Connect' }} />
        </Stack>
      </View>
    </View>
  );
}

export default function RootLayout() {
  // Tablets rotate freely; phones keep the portrait layout they were built for.
  useEffect(() => {
    const { width, height } = Dimensions.get('screen');
    if (isPhone(width, height)) {
      ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {});
    }
  }, []);
  return (
    <ServersProvider>
      <TerminalLockProvider>
        <RepoStatusProvider>
          <QueueProvider>
            <RepoPowerProvider>
              <PaneProvider>
                <StatusBar style="auto" />
                <NotificationTaps />
                <Panes />
              </PaneProvider>
            </RepoPowerProvider>
          </QueueProvider>
        </RepoStatusProvider>
      </TerminalLockProvider>
    </ServersProvider>
  );
}

const styles = StyleSheet.create({
  panes: { flex: 1, flexDirection: 'row' },
  page: { flex: 1, minWidth: 0 },
});
