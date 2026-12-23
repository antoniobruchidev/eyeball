import { Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useState } from 'react';
import { AppState, ScrollView, StyleSheet, Text } from 'react-native';
import { listDevices, type Device } from '@/api';
import { computerLine } from '@/computerText';
import type { ComputerView } from '@/computers';
import { ConnectSteps } from '@/ConnectIntro';
import { DeviceAsk } from '@/DeviceAsk';
import { asking, ofComputer } from '@/devices';
import { Button, Heading } from '@/parts';
import { startPolling } from '@/polling';
import { askPerson } from '@/RepoState';
import { removeComputerText } from '@/repoPower';
import { backToList } from '@/RepoScreen';
import { keyFromParam } from '@/serverRoutes';
import { serverKey } from '@/servers';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';

const POLL_MS = 5000;

/** A computer: how it is, which devices ask to be let in, and the way to remove it. */
export default function ComputerScreen() {
  const id = keyFromParam(useLocalSearchParams<{ id: string }>().id);
  const { ready, computers } = useServers();
  const computer = computers.find((c) => c.id === id);
  useFocusEffect(useCallback(() => { if (ready && !computer) backToList(); }, [ready, computer]));
  return (
    <>
      <Stack.Screen options={{ title: computer?.name ?? '' }} />
      {computer && <Computer computer={computer} />}
    </>
  );
}

function Computer({ computer }: { computer: ComputerView }) {
  const colors = useColors();
  const { servers, devices, removeComputer } = useServers();
  const { conn, status, name } = computer;
  // Its own list also answers when none of its repos runs.
  const [own, setOwn] = useState<Device[] | null>(null);
  useFocusEffect(useCallback(() => (status !== 'ok' ? undefined : startPolling(() => {
    listDevices(conn).then((list) => { if (list) setOwn(list.devices); }, () => {});
  }, POLL_MS, AppState)), [conn, status]));
  const waiting = ofComputer([asking(own ?? servers.filter((s) => s.computer === computer.id).flatMap((s) => devices[serverKey(s)] ?? []))]);

  const onRemove = async () => {
    if (await askPerson(removeComputerText(name, computer.repos.length))) await removeComputer(computer.id);
  };

  return (
    <ScrollView contentContainerStyle={styles.page}>
      <Text accessibilityLiveRegion="polite" style={[styles.text, { color: status === 'rejected' || status === 'denied' ? colors.error : colors.text }]}>{computerLine(computer)}</Text>
      <Text selectable style={[styles.text, { color: colors.muted }]}>{`${conn.host}:${conn.port}`}</Text>
      {status === 'rejected' && <ConnectSteps />}
      {waiting.map((d) => <DeviceAsk key={d.id} device={d} repo={conn} manager={conn} />)}
      {status === 'ok' && waiting.length === 0 && <Text style={[styles.text, { color: colors.muted }]}>No device is asking to be let in.</Text>}
      <Heading>This computer</Heading>
      <Button title="Remove from this phone" onPress={() => void onRemove()} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { paddingHorizontal: 16, paddingTop: 8, paddingBottom: 32, gap: 8 },
  text: { fontSize: 15, lineHeight: 21 },
});
