import { useCallback, useRef } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { router, useFocusEffect } from 'expo-router';
import { offLine } from './computerText';
import type { ComputerView, RepoRow } from './computers';
import { Button, Card, LogEnd, Row } from './parts';
import type { OpenRepo } from './RepoScreen';
import { logEnd, powerFor, TITLE, UNDER_WAY, type PowerAction } from './repoPower';
import { useRepoPower } from './RepoPowerContext';
import { computerHref } from './serverRoutes';
import { useColors } from './theme';
import { useUnlockPrompt } from './UnlockSheet';

const LOG_LINES = 20;
const START: PowerAction[] = ['start'];
const STOP: PowerAction[] = ['restart', 'stop'];

/** Start, or Restart and Stop, through the repo manager; or why that can't be done from here. What is under way, and
 * why it failed, is the same wherever they are shown. */
export function PowerButtons({ computer, row }: { computer: ComputerView; row: RepoRow }) {
  const colors = useColors();
  const { of, run, dismiss } = useRepoPower();
  const { ask, close, sheet } = useUnlockPrompt();
  const inFront = useRef(false);
  useFocusEffect(useCallback(() => {
    inFront.current = true;
    return () => { inFront.current = false; close(); };
  }, [close]));
  const power = of(computer.id, row.slug);
  const busy = power?.busy ? power.action : null;
  const now = powerFor(row.state, computer);
  const actions = busy === null ? now.actions : busy === 'start' ? START : STOP;
  const why = busy === null ? now.why : null;

  return (
    <View style={why || actions.length > 0 || power?.error ? styles.power : null}>
      {why && <Text style={[styles.text, { color: colors.muted }]}>{why}</Text>}
      {actions.length > 0 && (
        <View style={styles.buttons}>
          {actions.map((a) => (
            <Button key={a} wide title={a === 'start' ? `Start ${row.name}` : TITLE[a]} label={`${TITLE[a]} ${row.name}`} tone={a === 'start' ? 'go' : 'plain'}
              disabled={busy !== null} busy={busy === a} onPress={() => void run(computer, row, a, { inFront: () => inFront.current, unlock: ask })} />
          ))}
        </View>
      )}
      {power?.error && (
        <View style={styles.error}>
          <Text accessibilityLiveRegion="polite" style={[styles.text, styles.fill, { color: colors.error }]}>{power.error}</Text>
          <Button title="OK" label="Close this message" onPress={() => dismiss(computer.id, row.slug)} />
        </View>
      )}
      {sheet}
    </View>
  );
}

/** For a repo that went on running through an update: what it lacks, and the way to it. */
export function BeforeUpdate({ computer, row }: { computer: ComputerView; row: RepoRow }) {
  const colors = useColors();
  return (
    <Card>
      <Text style={[styles.text, { color: colors.text }]}>This repo still runs the Eyeball from before the update. Restart it for the chat and its buzzes.</Text>
      <PowerButtons computer={computer} row={row} />
    </Card>
  );
}

/** In place of any page of a repo that is not contacted now: why, how it ended, and Start. */
export function RepoOff({ repo: { name, computer, row } }: { repo: OpenRepo }) {
  const colors = useColors();
  const { of } = useRepoPower();
  const power = computer && row ? of(computer.id, row.slug) : null;
  // What the list says while it is stopped or started is only a step on the way.
  const busy = power?.busy ? UNDER_WAY[power.action] : null;
  const state = row?.state;
  // While its computer lets nobody in, the state of its repos is old news.
  const shut = computer?.status !== 'ok' && computer?.status !== 'offline';
  const log = !shut && !busy && state === 'failed' && row ? logEnd(row.log, LOG_LINES) : null;
  return (
    <ScrollView contentContainerStyle={styles.page}>
      <Card>
        <Text accessibilityLiveRegion="polite" style={[styles.title, { color: colors.text }]}>{(!shut && busy) || offLine(state, computer?.status)}</Text>
        {!shut && !busy && state === 'stopped' && (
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
  error: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  fill: { flex: 1 },
  title: { fontSize: 17, fontWeight: '600' },
  text: { fontSize: 15, lineHeight: 21 },
});
