import { router } from 'expo-router';
import { useEffect, useMemo, useState } from 'react';
import { ActivityIndicator, Pressable, ScrollView, StyleSheet, Text } from 'react-native';
import { describeError, isApiError } from './api';
import { knownDevice, losesHttps, scanPlan, type RepoList, type ScanPlan } from './computers';
import { LOSES_HTTPS, scanQuestion } from './computerText';
import { parseComputerLink } from './connectLink';
import { openComputer } from './managerApi';
import { useServers } from './ServersContext';
import { useTerminalLock } from './TerminalLockContext';
import { useUnlockPrompt } from './UnlockSheet';
import { useColors } from './theme';
import type { Connection } from './types';

const BROKEN = 'This code is not complete. Show a new one on the computer, and scan it again.';
const EXPIRED = 'This code is no longer valid. Show a new one on the computer, and scan it again.';

type Scan =
  | { state: 'checking' }
  | { state: 'error'; message: string }
  | { state: 'ask'; conn: Connection; list: RepoList; plan: ScanPlan }
  /** The token is right, but the owner has not let this phone in: it can only be kept and waited on. */
  | { state: 'waiting'; conn: Connection };

/** The code of a whole computer: asks its repo manager who it is, then the person whether to add it. Nothing is kept before that. */
export function ComputerScan({ params }: { params: { host?: string; manager?: string } }) {
  const colors = useColors();
  const { ready, computers, servers, addComputer, addWaitingComputer } = useServers();
  const { needsUnlock } = useTerminalLock();
  const unlockPrompt = useUnlockPrompt();
  // Keyed by the link, so it is read once.
  const link = useMemo(
    () => parseComputerLink(params),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  const [scan, setScan] = useState<Scan>({ state: 'checking' });
  const [busy, setBusy] = useState(false);

  // What the phone knows already decides what may be sent, so it is read first. The code expires in minutes: no other wait.
  useEffect(() => {
    if (!ready) return;
    if (!link) { setScan({ state: 'error', message: BROKEN }); return; }
    if (losesHttps(computers, link)) { setScan({ state: 'error', message: LOSES_HTTPS }); return; }
    let live = true;
    const device = knownDevice(computers, link);
    openComputer(device ? { ...link, device } : link).then(
      ({ conn, list }) => {
        if (!live) return;
        const plan = scanPlan(computers, list.machine.id, conn);
        setScan(plan.kind === 'downgrade' ? { state: 'error', message: LOSES_HTTPS } : { state: 'ask', conn, list, plan });
      },
      (e) => {
        if (!live) return;
        if (isApiError(e, 'pending') && e.conn) setScan({ state: 'waiting', conn: e.conn });
        else setScan({ state: 'error', message: isApiError(e, 'unauthorized') ? EXPIRED : describeError(e) });
      },
    );
    return () => { live = false; };
    // Once: what changes meanwhile is checked again when it is added.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, link]);

  function leave() {
    if (router.canGoBack()) router.back();
    else router.replace(servers.length > 0 || computers.length > 0 ? '/home' : '/connect');
  }

  async function add(work: () => Promise<void>) {
    setBusy(true);
    try {
      await work();
      if (router.canGoBack()) router.back();
      else router.replace('/home');
    } catch (e) {
      setScan({ state: 'error', message: describeError(e) });
    } finally {
      setBusy(false);
    }
  }

  const onAdd = ({ conn, list, plan }: Extract<Scan, { state: 'ask' }>) => add(async () => {
    await addComputer(conn, list, plan);
    // Closing the sheet is fine: unlock later.
    if (list.machine.terminal_lock === 'required' && needsUnlock(conn)) await unlockPrompt.ask(conn);
  });

  const question = scan.state === 'ask' ? scanQuestion(scan.plan, computers, scan.conn, scan.list)
    : scan.state === 'waiting' ? {
      title: 'This computer has not let this phone in yet.',
      lines: [`${scan.conn.host}:${scan.conn.port}`, 'Add it, and allow this phone on the computer: its repos then appear by themselves.'],
      button: 'Add and wait',
    } : null;

  return (
    <ScrollView contentContainerStyle={styles.body}>
      {scan.state === 'checking' && <ActivityIndicator color={colors.text} />}
      {scan.state === 'error' && <Text style={[styles.error, { color: colors.error }]}>{scan.message}</Text>}
      {question && (
        <>
          <Text style={[styles.question, { color: colors.text }]}>{question.title}</Text>
          {question.lines.map((line) => <Text key={line} style={[styles.line, { color: colors.muted }]}>{line}</Text>)}
          <Pressable
            onPress={() => {
              if (scan.state === 'ask') void onAdd(scan);
              else if (scan.state === 'waiting') void add(() => addWaitingComputer(scan.conn));
            }}
            disabled={busy}
            style={[styles.button, { backgroundColor: busy ? colors.disabled : colors.pass }]}
            accessibilityRole="button"
          >
            <Text style={[styles.buttonText, { color: colors.onAccent }]}>{question.button}</Text>
          </Pressable>
        </>
      )}
      <Pressable onPress={leave} disabled={busy} style={[styles.button, { backgroundColor: colors.card }]} accessibilityRole="button">
        <Text style={[styles.buttonText, { color: colors.text }]}>{scan.state === 'error' ? 'Close' : 'Cancel'}</Text>
      </Pressable>
      {unlockPrompt.sheet}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  body: { padding: 16, gap: 6 },
  question: { fontSize: 18, marginTop: 12 },
  line: { fontSize: 15 },
  error: { marginTop: 12, fontSize: 15 },
  button: { marginTop: 20, borderRadius: 8, paddingVertical: 14, alignItems: 'center' },
  buttonText: { fontSize: 16, fontWeight: '600' },
});
