import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { describeError, listServices, serviceLogs, startService, stopService, type ServiceRow } from '@/api';
import { startPolling } from '@/polling';
import { actionFor, runGated, servicePort } from '@/services';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { useTerminalLock } from '@/TerminalLockContext';
import { useUnlockPrompt } from '@/UnlockSheet';
import { useColors } from '@/theme';

const POLL_MS = 3000;
const LOG_LINES = 200;
const mono = Platform.select({ ios: 'Menlo', default: 'monospace' });

/** The services this repo declares: their state, start and stop (behind the terminal lock), and a tap-to-open log. */
function ServicesScreen({ repo: { conn } }: { repo: OpenRepo }) {
  const colors = useColors();
  const lock = useTerminalLock();
  const { ask, sheet } = useUnlockPrompt();
  const connRef = useRef(conn);
  connRef.current = conn;
  const [rows, setRows] = useState<ServiceRow[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [log, setLog] = useState('');
  const logRef = useRef<ScrollView>(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);

  const load = useCallback(async () => {
    const c = connRef.current;
    try {
      const next = await listServices(c);
      if (!alive.current) return;
      setRows(next.services);
      setListError(next.error);
    } catch (e) {
      if (alive.current) setListError(describeError(e));
    }
  }, []);

  useEffect(() => startPolling(() => { void load(); }, POLL_MS, AppState), [conn, load]);

  // The open service's log, refreshed while it stays open.
  useEffect(() => {
    if (!open) return;
    setLog('');
    const stop = startPolling(() => {
      const c = connRef.current;
      serviceLogs(c, open, LOG_LINES)
        .then((text) => { if (alive.current) setLog(text); })
        .catch((e) => { if (alive.current) setLog(describeError(e)); });
    }, POLL_MS, AppState);
    return stop;
  }, [open]);

  const toggle = async (row: ServiceRow) => {
    const c = connRef.current;
    const call = actionFor(row.state) === 'stop' ? stopService : startService;
    setActionError(null);
    setBusy(row.name);
    try {
      await runGated((unlock) => call(c, row.name, unlock), {
        token: () => lock.state.tokenFor(c),
        forget: () => lock.state.forget(c),
        ask: () => ask(c),
      });
      await load();
    } catch (e) {
      if (alive.current) setActionError(describeError(e));
    } finally {
      if (alive.current) setBusy(null);
    }
  };

  const dot = (state: ServiceRow['state']) =>
    state === 'up' ? colors.pass : state === 'exited' ? colors.fail : state === 'starting' ? colors.muted : colors.disabled;

  return (
    <ScrollView contentContainerStyle={styles.page}>
      {listError && <Text style={{ color: colors.error }}>{listError}</Text>}
      {actionError && <Text style={{ color: colors.error }}>{actionError}</Text>}
      {rows && rows.length === 0 && !listError && (
        <Text style={{ color: colors.muted }}>No services declared in .eyeball/services.json</Text>
      )}
      {(rows ?? []).map((row) => {
        const port = servicePort(row.url);
        const stopping = actionFor(row.state) === 'stop';
        return (
          <View key={row.name} style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}>
            <View style={styles.head}>
              <Pressable
                style={styles.title}
                onPress={() => setOpen(open === row.name ? null : row.name)}
                accessibilityRole="button"
                accessibilityState={{ expanded: open === row.name }}
                accessibilityLabel={`${row.name} log`}
              >
                <View style={[styles.dot, { backgroundColor: dot(row.state) }]} />
                <Text style={[styles.name, { color: colors.text }]} numberOfLines={1}>{row.name}</Text>
                <Text style={{ color: colors.muted }}>{row.state}</Text>
                {port !== null && <Text style={{ color: colors.muted }}>:{port}</Text>}
              </Pressable>
              <Pressable
                onPress={() => void toggle(row)}
                disabled={busy !== null}
                accessibilityRole="button"
                accessibilityLabel={`${stopping ? 'Stop' : 'Start'} ${row.name}`}
                style={[styles.button, { backgroundColor: stopping ? colors.fail : colors.pass }, busy !== null && { opacity: 0.5 }]}
              >
                <Text style={{ color: colors.onAccent, fontWeight: '600' }}>{stopping ? 'Stop' : 'Start'}</Text>
              </Pressable>
            </View>
            {open === row.name && (
              <ScrollView
                style={[styles.log, { borderColor: colors.border }]}
                ref={logRef}
                onContentSizeChange={() => logRef.current?.scrollToEnd({ animated: false })}
                nestedScrollEnabled
              >
                <Text style={[styles.logText, { color: colors.text }]} selectable>{log || '(no output)'}</Text>
              </ScrollView>
            )}
          </View>
        );
      })}
      {sheet}
    </ScrollView>
  );
}

export default repoScreen('services', ServicesScreen);

const styles = StyleSheet.create({
  page: { padding: 16, gap: 10 },
  card: { borderWidth: 1, borderRadius: 10, padding: 12, gap: 8 },
  head: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  title: { flex: 1, flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', alignContent: 'center', gap: 8, minHeight: 44 },
  dot: { width: 10, height: 10, borderRadius: 5 },
  name: { fontSize: 16, fontWeight: '600', flexShrink: 1 },
  button: { borderRadius: 8, paddingHorizontal: 16, minHeight: 44, justifyContent: 'center' },
  log: { maxHeight: 260, borderWidth: 1, borderRadius: 8, padding: 8 },
  logText: { fontFamily: mono, fontSize: 12 },
});
