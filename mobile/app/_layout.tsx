import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { QueueProvider } from '@/QueueContext';
import { useColors } from '@/theme';

export default function RootLayout() {
  const colors = useColors();
  return (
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
      </Stack>
    </QueueProvider>
  );
}
