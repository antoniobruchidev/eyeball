import { Stack } from 'expo-router';
import * as ScreenOrientation from 'expo-screen-orientation';
import { StatusBar } from 'expo-status-bar';
import { useEffect } from 'react';
import { Dimensions } from 'react-native';
import { isPhone } from '@/layout';
import { QueueProvider } from '@/QueueContext';
import { ServersProvider } from '@/ServersContext';
import { useColors } from '@/theme';

export default function RootLayout() {
  // Tablets rotate freely; phones keep the portrait layout they were built for.
  useEffect(() => {
    const { width, height } = Dimensions.get('screen');
    if (isPhone(width, height)) {
      ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP).catch(() => {});
    }
  }, []);
  const colors = useColors();
  return (
    <ServersProvider>
      <QueueProvider>
        <StatusBar style="auto" />
        <Stack
          screenOptions={{
            headerStyle: { backgroundColor: colors.page },
            headerTintColor: colors.text,
            contentStyle: { backgroundColor: colors.page },
          }}
        >
          <Stack.Screen name="index" options={{ headerShown: false }} />
          <Stack.Screen name="connect" options={{ title: 'Connect' }} />
          <Stack.Screen name="queue" options={{ title: 'Eyeball' }} />
          <Stack.Screen name="check/[id]" options={{ title: 'Check' }} />
          <Stack.Screen name="terminal" options={{ title: 'Terminal' }} />
        </Stack>
      </QueueProvider>
    </ServersProvider>
  );
}
