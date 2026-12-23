import { useEffect, useRef, useState } from 'react';
import { Alert, ScrollView, StyleSheet, Text, View } from 'react-native';
import { router } from 'expo-router';
import { offLine } from './computerText';
import type { ComputerView, RepoRow } from './computers';
import { restartRepo, startRepo, stopRepo } from './managerApi';
import { Button, Card, LogEnd, Row } from './parts';
import type { OpenRepo } from './RepoScreen';
import { endsText, failureText, logEnd, powerFor, runPower, type PowerAction, type Question } from './repoPower';
import { computerHref } from './serverRoutes';
import { runGated } from './services';
import { useServers } from './ServersContext';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import { useUnlockPrompt } from './UnlockSheet';

const LOG_LINES = 20;

/** A question with one way on, settling with the answer. */
export function askPerson({ title, body, button }: Question): Promise<boolean> {
  return new Promise((resolve) => {
    Alert.alert(title, body, [
      { text: 'Cancel', style: 'cancel', onPress: () => resolve(false) },
      { text: button, style: 'destructive', onPress: () => resolve(true) },
    ], { cancelable: true, onDismiss: () => resolve(false) });
  });
}

const TITLE: Record<PowerAction, string> = { start: 'Start', stop: 'Stop', restart: 'Restart' };

/** Start, or Restart and Stop, through the repo manager; or why that can't be done from here. */
export function PowerButtons({ computer, row }: { computer: ComputerView; row: RepoRow }) {
  const colors = useColors();
  const { refresh } = useServers();
  const lock = useTerminalLock();
  const { ask, sheet } = useUnlockPrompt();
  const [busy, setBusy] = useState<PowerAction | null>(null);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  const { actions, why } = powerFor(row.state, computer);
  const { conn } = computer;

  const press = async (action: PowerAction) => {
    const gated = <T,>(call: (unlock?: string) => Promise<T>) => runGated(call, {
      token: () => lock.state.tokenFor(conn), forget: () => lock.state.forget(conn), ask: () => ask(conn),
    });
    setBusy(action);
    setError(null);
    try {
      await runPower(action, {
        start: () => gated((u) => startRepo(conn, row.slug, u)),
        stop: (confirm) => gated((u) => stopRepo(conn, row.slug, confirm, u)),
        restart: (confirm) => gated((u) => restartRepo(conn, row.slug, confirm, u)),
        ask: (sessions) => askPerson(endsText(action === 'stop' ? 'stop' : 'restart', row.name, sessions)),
      });
      // What is shown is what the computer lists, never a guess.
      await refresh();
    } catch (e) {
      if (alive.current) setError(failureText(e));
    } finally {
      if (alive.current) setBusy(null);
    }
  };

  return (
    <View style={why || actions.length > 0 || error ? styles.power : null}>
      {why && <Text style={[styles.text, { color: colors.muted }]}>{why}</Text>}
      {actions.length > 0 && (
        <View style={styles.buttons}>
          {actions.map((a) => (
            <Button key={a} wide title={a === 'start' ? `Start ${row.name}` : TITLE[a]} label={`${TITLE[a]} ${row.name}`} tone={a === 'start' ? 'go' : 'plain'}
              disabled={busy !== null} busy={busy === a} onPress={() => void press(a)} />
          ))}
        </View>
      )}
      {error && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.error }]}>{error}</Text>}
      {sheet}
    </View>
  );
}

/** In place of any page of a repo that is not contacted now: why, how it ended, and Start. */
export function RepoOff({ repo: { name, computer, row } }: { repo: OpenRepo }) {
  const colors = useColors();
  const state = row?.state;
  // While its computer lets nobody in, the state of its repos is old news.
  const shut = computer?.status !== 'ok' && computer?.status !== 'offline';
  const log = !shut && state === 'failed' && row ? logEnd(row.log, LOG_LINES) : null;
  return (
    <ScrollView contentContainerStyle={styles.page}>
      <Card>
        <Text accessibilityLiveRegion="polite" style={[styles.title, { color: colors.text }]}>{offLine(state, computer?.status)}</Text>
        {!shut && state === 'stopped' && (
          <Text style={[styles.text, { color: colors.muted }]}>{`Start ${name} to talk to Claude, check and see its files.`}</Text>
        )}
        {log && <Text style={[styles.text, { color: colors.muted }]}>This is the end of its log:</Text>}
        {log && <LogEnd text={log} />}
        {!shut && computer && row && <PowerButtons computer={computer} row={row} />}
      </Card>
      {computer && <Row title={computer.name} detail="Its computer" onPress={() => router.push(computerHref(computer.id) as never)} />}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { paddingHorizontal: 16, paddingBottom: 32 },
  power: { gap: 10, marginVertical: 8 },
  buttons: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  title: { fontSize: 17, fontWeight: '600' },
  text: { fontSize: 15, lineHeight: 21 },
});
