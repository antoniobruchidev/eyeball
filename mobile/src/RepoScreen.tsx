import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useRef, type ComponentType } from 'react';
import { ScrollView, StyleSheet, Text } from 'react-native';
import type { ComputerView, RepoRow } from './computers';
import { Button } from './parts';
import { useQueue } from './QueueContext';
import { RepoOff } from './RepoState';
import { nameOf, stateLine, type RepoStatus } from './repoStatus';
import { useRepoStatus } from './RepoStatusContext';
import { gate, keyFromParam, repoHref, type RepoPage } from './serverRoutes';
import { serverKey, type Server } from './servers';
import { useServers } from './ServersContext';
import { useColors } from './theme';
import type { Connection, Role } from './types';

/** The repo a page is about. */
export interface OpenRepo {
  key: string;
  name: string;
  server: Server;
  conn: Connection;
  role: Role | undefined;
  /** What the lists say of it. */
  status: RepoStatus;
  /** Its computer and its row there; null for a single repo. */
  computer: ComputerView | null;
  row: RepoRow | null;
}

const TITLES: Record<RepoPage, string> = {
  claude: 'Claude', chat: 'Chat', checks: 'Checks', check: 'Check', room: 'Room', terminal: 'Terminal', files: 'Files', file: 'File', services: 'Services',
  device: 'Devices',
};

/** Leaves a page there is nothing to show on, for the list it was opened from. */
export function backToList(): void {
  if (router.canDismiss()) router.dismissAll();
  else router.replace('/');
}

/** A page of a repo. It is shown only for a repo that is there, runs, and lets this role see it, whichever way the
 * person came; otherwise it says what is the matter. Every file under app/repo/[key] goes through here. */
export function repoScreen(page: RepoPage | null, Page: ComponentType<{ repo: OpenRepo }>) {
  return function RepoScreen() {
    const colors = useColors();
    const key = keyFromParam(useLocalSearchParams<{ key: string }>().key);
    const { ready, servers, computers, selected, roles, noRole, select, refresh } = useServers();
    const { refresh: refreshSelected } = useQueue();
    const { statuses } = useRepoStatus();
    const server = servers.find((s) => serverKey(s) === key);
    const status = statuses.find((s) => s.key === key);
    const role = key === null ? undefined : roles[key];
    const at = gate(page, { known: !!server && !!status, off: server?.off === true, role, noRole: key !== null && noRole[key] === true, ofComputer: !!server?.computer, status: status?.status });

    // The checks come from the one queue, which is of the selected repo.
    const usesQueue = page === 'checks' || page === 'check';
    const selectedKey = selected ? serverKey(selected) : null;
    const mine = selectedKey === key;
    // The repo it had caught up with: this screen may be given another one.
    const caughtUp = useRef<string | null>(null);
    if (mine || !usesQueue) caughtUp.current = key;
    useFocusEffect(useCallback(() => {
      if (usesQueue && key && server && !mine) select(key);
    }, [usesQueue, key, server, mine, select]));

    useFocusEffect(useCallback(() => {
      if (!ready) return;
      if (at === 'gone') backToList();
      else if (at === 'refused') router.replace(repoHref(key!) as never);
    }, [ready, at, key]));

    if (!ready || !server || !status || at === 'gone' || at === 'refused') return <Stack.Screen options={{ title: '' }} />;
    const computer = computers.find((c) => c.id === server.computer) ?? null;
    const repo: OpenRepo = {
      key: key!, name: nameOf(server), server, conn: server.conn, role, status, computer,
      row: computer?.repos.find((r) => r.slug === server.slug) ?? null,
    };
    const header = <Stack.Screen options={{ title: page === null || at === 'off' ? repo.name : `${TITLES[page]}, ${repo.name}` }} />;
    if (at === 'off') return <>{header}<RepoOff repo={repo} /></>;
    if (at === 'connecting') {
      const trouble = status.status !== undefined && status.status !== 'ok';
      return (
        <>
          {header}
          <ScrollView contentContainerStyle={styles.wait}>
            <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.muted }]}>{trouble ? stateLine(status) : 'Connecting…'}</Text>
            <Button title="Try again" onPress={() => { void refresh(); void refreshSelected(); }} />
            {status.status === 'rejected' && <Button title={`Open ${repo.name}`} onPress={() => router.push(repoHref(repo.key) as never)} />}
          </ScrollView>
        </>
      );
    }
    return <>{header}{caughtUp.current === key && <Page key={key} repo={repo} />}</>;
  };
}

const styles = StyleSheet.create({
  wait: { padding: 32, gap: 20, alignItems: 'center' },
  text: { fontSize: 16, textAlign: 'center' },
});
