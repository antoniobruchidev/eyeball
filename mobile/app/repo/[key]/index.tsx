import { router } from 'expo-router';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { askPerson } from '@/askPerson';
import { runsOld } from '@/computers';
import { asking, askText, ofRepo } from '@/devices';
import { Button, Heading, Row } from '@/parts';
import { BeforeUpdate, PowerButtons } from '@/RepoState';
import { removeRepoText } from '@/repoPower';
import { claudeLine, messages, stateLine } from '@/repoStatus';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { computerHref, mayOpen, repoHref, type RepoPage } from '@/serverRoutes';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';
import { useWatch } from '@/useWatch';

/** One repo on one plain page. */
function RepoHome({ repo }: { repo: OpenRepo }) {
  const colors = useColors();
  const { devices, remove } = useServers();
  const { key, role, status, computer, row } = repo;
  useWatch(key);
  const go = (page: RepoPage) => () => router.push(repoHref(key, page) as never);
  const may = (page: RepoPage) => mayOpen(role, page);
  const waiting = may('device') ? ofRepo(asking(devices[key] ?? []), computer !== null) : [];
  const claude = claudeLine(status) ?? (status.sessions ? 'Not running' : 'Replies, questions and your voice');
  const old = computer !== null && row !== null && role === 'owner' && runsOld(row);
  const edit = `/connect?mode=edit&key=${encodeURIComponent(key)}`;

  const onRemove = async () => {
    if (await askPerson(removeRepoText(repo.name))) await remove(key);
  };

  return (
    <ScrollView contentContainerStyle={styles.page}>
      {status.status !== 'ok' && <Text accessibilityLiveRegion="polite" style={[styles.state, { color: status.status ? colors.error : colors.muted }]}>{stateLine(status)}</Text>}
      {status.status === 'rejected' && (computer
        ? <Button title={`Connect ${computer.name} again`} onPress={() => router.push(computerHref(computer.id) as never)} />
        : <Button title="Enter its new token" onPress={() => router.push(`${edit}&reason=rejected` as never)} />)}
      {old && <BeforeUpdate computer={computer} row={row} />}
      {waiting.map((d) => <Row key={d.id} title={askText(d).title} detail={askText(d).detail} onPress={go('device')} />)}
      {may('claude') && <Row title="Claude" detail={claude} count={status.items.length} onPress={go('claude')} />}
      <Row title="Checks" detail={status.pending > 0 ? `${status.pending} to check` : 'Nothing to check'} count={status.pending} onPress={go('checks')} />
      <Row title="Room" detail={status.room > 0 ? messages(status.room) : 'Messages with testers'} count={status.room} onPress={go('room')} />
      {may('terminal') && (
        <>
          <Heading>Tools</Heading>
          <Row title="Terminal" onPress={go('terminal')} />
          <Row title="Files" onPress={go('files')} />
          <Row title="Services" onPress={go('services')} />
        </>
      )}
      <Heading>This repo</Heading>
      {computer ? (
        <>
          {/* Not twice on one page. */}
          {row && role === 'owner' && !old && <PowerButtons computer={computer} row={row} />}
          <Row title={computer.name} detail="Its computer" onPress={() => router.push(computerHref(computer.id) as never)} />
        </>
      ) : (
        <>
          <Row title="Address and token" detail={`${repo.conn.host}:${repo.conn.port}`} onPress={() => router.push(edit as never)} />
          <View style={styles.remove}><Button title="Remove from this phone" onPress={() => void onRemove()} /></View>
        </>
      )}
    </ScrollView>
  );
}

export default repoScreen(null, RepoHome);

const styles = StyleSheet.create({
  page: { paddingHorizontal: 16, paddingBottom: 32 },
  remove: { marginTop: 16 },
  state: { fontSize: 15, paddingVertical: 10 },
});
