import { ScrollView, StyleSheet, Text } from 'react-native';
import { DeviceAsk, NobodyAsks } from '@/DeviceAsk';
import { asking } from '@/devices';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';

/** The devices that wait for the owner, as this repo lists them. */
function DeviceScreen({ repo }: { repo: OpenRepo }) {
  const colors = useColors();
  const { devices } = useServers();
  const known = devices[repo.key];
  const ask = asking(known ?? []);
  return (
    <ScrollView contentContainerStyle={styles.page}>
      {ask.map((d) => <DeviceAsk key={d.id} device={d} repo={repo.conn} manager={repo.computer?.conn ?? null} />)}
      {ask.length === 0 && (known ? <NobodyAsks /> : <Text style={[styles.wait, { color: colors.muted }]}>Loading…</Text>)}
    </ScrollView>
  );
}

export default repoScreen('device', DeviceScreen);

const styles = StyleSheet.create({
  page: { paddingHorizontal: 16, paddingBottom: 32 },
  wait: { fontSize: 15, textAlign: 'center', paddingVertical: 32 },
});
