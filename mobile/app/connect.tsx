import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useMemo, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
} from 'react-native';
import { connect, describeError, getConfig, identityOf, isApiError, terminalLockOf } from '@/api';
import { ConnectIntro } from '@/ConnectIntro';
import { ComputerScan } from '@/ComputerScan';
import { parseConnectLink, parsePairAllLink } from '@/connectLink';
import { DEFAULT_PORT, parseConnection } from '@/connection';
import { checkEntry, failureLines, saveOutcomes, summarizeOutcomes, type PairOutcome } from '@/pairAll';
import { backToList } from '@/RepoScreen';
import { sameAddress, serverKey } from '@/servers';
import { toList } from '@/tapRoute';
import { useServers } from '@/ServersContext';
import { useTerminalLock } from '@/TerminalLockContext';
import { useUnlockPrompt } from '@/UnlockSheet';
import { useColors } from '@/theme';
import type { Connection } from '@/types';

/** The one-time pairing code rides the first requests only; what is saved never carries it. */
function withoutPair(conn: Connection): Connection {
  const { pair: _pair, ...kept } = conn;
  return kept;
}

/** A computer's code, one of the older links to its repos, the form for a single repo, or how a computer gets here. */
export default function ConnectScreen() {
  const params = useLocalSearchParams<{ host?: string; manager?: string; mode?: string }>();
  if (params.host === undefined && params.manager === undefined && params.mode === undefined) return <ConnectIntro />;
  return params.manager === undefined
    ? <ConnectRepo />
    : <ComputerScan key={`${params.host} ${params.manager}`} params={params} />;
}

function ConnectRepo() {
  const colors = useColors();
  const { mode, reason, key: known } = useLocalSearchParams<{ mode?: string; reason?: string; key?: string }>();
  const { add, addPending, select, servers } = useServers();
  const { needsUnlock } = useTerminalLock();
  const unlockPrompt = useUnlockPrompt();
  const params = useLocalSearchParams();
  // A scanned QR arrives as eyeball://connect?...; a partial link is just the form.
  const link = useMemo(
    () => parseConnectLink(params),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [params.host, params.port, params.secure, params.token, params.pair],
  );
  // A pair-all link carries every repo on one host; a single link keeps its own flow.
  const allLink = useMemo(
    () => parsePairAllLink(params),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [params.host, params.all],
  );
  const [allState, setAllState] = useState<
    { state: 'checking' } | { state: 'ask'; outcomes: PairOutcome[] } | { state: 'done'; summary: string; failures: string[]; added: Connection[] } | null
  >(null);
  const [pending, setPending] = useState<
    | { state: 'checking' }
    | { state: 'error'; message: string }
    | { state: 'ask'; conn: Connection; id: string; project: string }
    // Reached, token accepted, but the owner has not let this phone in: it can only be kept and waited on.
    | { state: 'waiting'; conn: Connection }
    | null
  >(null);
  // Address and token of a repo that is here already.
  const prefill = mode === 'edit' ? servers.find((s) => serverKey(s) === known)?.conn ?? null : null;
  const [host, setHost] = useState(prefill?.host ?? '');
  const [port, setPort] = useState(String(prefill?.port ?? DEFAULT_PORT));
  const [token, setToken] = useState(prefill?.token ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(
    reason === 'rejected' ? 'Its token has changed. Enter the new one.' : null,
  );

  // A server already listed keeps its device: a new one would need approving all over again.
  const withKnownDevice = <T extends Connection>(c: T): T => {
    const known = servers.find((s) => sameAddress(s.conn, c));
    // A computer's secret holds for all its repos: it never goes out over http where https is known.
    const device = known?.computer && known.conn.secure && c.secure === false ? undefined : known?.conn.device;
    return device && !c.device ? { ...c, device } : c;
  };

  useEffect(() => {
    if (!allLink) {
      setAllState(null);
      return;
    }
    let live = true;
    setAllState({ state: 'checking' });
    // Pair codes expire in minutes: every repo is checked at once, as soon as the link opens.
    Promise.all(allLink.entries.map((e) => checkEntry(withKnownDevice(e), { connect, getConfig }))).then((outcomes) => {
      if (live) setAllState({ state: 'ask', outcomes });
    });
    return () => {
      live = false;
    };
  }, [allLink]);

  useEffect(() => {
    if (allLink || !link) {
      setPending(null);
      return;
    }
    let live = true;
    setPending({ state: 'checking' });
    (async () => {
      try {
        const result = await connect(withKnownDevice(link));
        const identity = identityOf(await getConfig(result.conn));
        if (!live) return;
        setPending(
          identity
            ? { state: 'ask', conn: result.conn, ...identity }
            : { state: 'error', message: 'Update Eyeball on the computer: it does not say which repo this is' },
        );
      } catch (e) {
        if (!live) return;
        if (isApiError(e, 'pending') && e.conn) setPending({ state: 'waiting', conn: e.conn });
        else setPending({ state: 'error', message: isApiError(e, 'unauthorized') ? 'Token rejected' : describeError(e) });
      }
    })();
    return () => {
      live = false;
    };
  }, [link]);

  /** To where the new repo is, or back to the one whose address was changed. */
  function leave() {
    if (mode === 'edit' && router.canGoBack()) router.back();
    else toList(router, '/repos');
  }

  // Only an owner token sees `required`, so a tester or probe is never asked. Closing the sheet is fine: unlock later.
  async function unlockAfterSignIn(conns: Connection[]) {
    const asked = new Set<string>();
    for (const c of conns) {
      if (asked.has(c.host) || !needsUnlock(c)) continue;
      try {
        if (terminalLockOf(await getConfig(c)) !== 'required') continue;
      } catch {
        continue;
      }
      asked.add(c.host);
      await unlockPrompt.ask(c);
    }
  }

  async function onAddAll(outcomes: PairOutcome[]) {
    setBusy(true);
    try {
      const saved = await saveOutcomes(outcomes, { add, addPending, strip: withoutPair });
      setAllState({
        state: 'done',
        summary: summarizeOutcomes(saved),
        failures: failureLines(saved),
        added: saved.flatMap((o) => (o.state === 'ready' ? [o.conn] : [])),
      });
    } finally {
      setBusy(false);
    }
  }

  async function onDone(added: Connection[]) {
    setBusy(true);
    try {
      await unlockAfterSignIn(added);
    } finally {
      setBusy(false);
    }
    leave();
  }

  async function onAdd(ask: { conn: Connection; id: string; project: string }) {
    setBusy(true);
    try {
      select(await add({ id: ask.id, project: ask.project, conn: withoutPair(ask.conn) }));
      await unlockAfterSignIn([ask.conn]);
      leave();
    } catch (e) {
      setPending({ state: 'error', message: describeError(e) });
    } finally {
      setBusy(false);
    }
  }

  async function onKeepWaiting(conn: Connection) {
    setBusy(true);
    try {
      select(await addPending(withoutPair(conn)));
      leave();
    } catch (e) {
      setPending({ state: 'error', message: describeError(e) });
    } finally {
      setBusy(false);
    }
  }

  async function onConnect() {
    const parsed = parseConnection({ host, port, token });
    if (!parsed.ok) {
      setError(parsed.error);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await connect(withKnownDevice(parsed.conn));
      const identity = identityOf(await getConfig(result.conn));
      if (!identity) {
        setError('Update Eyeball on the computer: it does not say which repo this is');
        return;
      }
      select(await add({ ...identity, conn: withoutPair(result.conn) }));
      await unlockAfterSignIn([result.conn]);
      leave();
    } catch (e) {
      if (isApiError(e, 'pending') && e.conn) {
        // The server cannot say which repo it is until it lets this phone in: keep it as a tab and wait there.
        await onKeepWaiting(e.conn);
        return;
      }
      setError(isApiError(e, 'unauthorized') ? 'Wrong token' : describeError(e));
    } finally {
      setBusy(false);
    }
  }

  const input = [styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }];
  const label = [styles.label, { color: colors.muted }];

  const button = (bg: string) => [styles.button, { backgroundColor: bg }];
  if (allLink && allState) {
    const rowText = (o: PairOutcome) =>
      o.state === 'ready' ? 'ready' : o.state === 'waiting' ? 'waiting for approval' : o.message;
    return (
      <ScrollView contentContainerStyle={styles.body}>
        {allState.state === 'checking' && <ActivityIndicator color={colors.text} />}
        {allState.state === 'ask' && (
          <>
            <Text style={[styles.question, { color: colors.text }]}>Add these repos on {allLink.host}?</Text>
            {allState.outcomes.map((o) => (
              <Text key={o.repo} style={{ color: o.state === 'error' ? colors.error : colors.text }}>
                {o.repo}: {rowText(o)}
              </Text>
            ))}
            <Pressable
              onPress={() => onAddAll(allState.outcomes)}
              disabled={busy}
              style={button(busy ? colors.disabled : colors.pass)}
              accessibilityRole="button"
            >
              <Text style={[styles.buttonText, { color: colors.onAccent }]}>Add</Text>
            </Pressable>
          </>
        )}
        {allState.state === 'done' && (
          <>
            <Text style={[styles.question, { color: colors.text }]}>{allState.summary}</Text>
            {allState.failures.map((f) => (
              <Text key={f} style={{ color: colors.error }}>{f}</Text>
            ))}
            <Pressable
              onPress={() => onDone(allState.added)}
              disabled={busy}
              style={button(busy ? colors.disabled : colors.pass)}
              accessibilityRole="button"
            >
              <Text style={[styles.buttonText, { color: colors.onAccent }]}>Done</Text>
            </Pressable>
          </>
        )}
        {allState.state !== 'done' && (
          <Pressable onPress={backToList} style={button(colors.card)} accessibilityRole="button">
            <Text style={[styles.buttonText, { color: colors.text }]}>Cancel</Text>
          </Pressable>
        )}
        {unlockPrompt.sheet}
      </ScrollView>
    );
  }

  if (pending) {
    return (
      <ScrollView contentContainerStyle={styles.body}>
        {pending.state === 'checking' && <ActivityIndicator color={colors.text} />}
        {pending.state === 'error' && <Text style={[styles.error, { color: colors.error }]}>{pending.message}</Text>}
        {pending.state === 'waiting' && (
          <>
            <Text style={[styles.question, { color: colors.text }]}>
              {pending.conn.host}:{pending.conn.port} has not let this phone in yet. Add it and wait for the owner to allow it?
            </Text>
            <Pressable
              onPress={() => onKeepWaiting(pending.conn)}
              disabled={busy}
              style={button(busy ? colors.disabled : colors.pass)}
              accessibilityRole="button"
            >
              <Text style={[styles.buttonText, { color: colors.onAccent }]}>Add and wait</Text>
            </Pressable>
          </>
        )}
        {pending.state === 'ask' && (
          <>
            <Text style={[styles.question, { color: colors.text }]}>
              Add {pending.project} at {pending.conn.host}:{pending.conn.port}?
            </Text>
            <Pressable
              onPress={() => onAdd(pending)}
              disabled={busy}
              style={button(busy ? colors.disabled : colors.pass)}
              accessibilityRole="button"
            >
              <Text style={[styles.buttonText, { color: colors.onAccent }]}>Add</Text>
            </Pressable>
          </>
        )}
        <Pressable onPress={backToList} style={button(colors.card)} accessibilityRole="button">
          <Text style={[styles.buttonText, { color: colors.text }]}>Cancel</Text>
        </Pressable>
        {unlockPrompt.sheet}
      </ScrollView>
    );
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <Text style={label}>Address</Text>
        <TextInput
          style={input}
          value={host}
          onChangeText={setHost}
          placeholder="192.168.1.20"
          placeholderTextColor={colors.disabled}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType={Platform.OS === 'ios' ? 'numbers-and-punctuation' : 'default'}
        />
        <Text style={label}>With https on, use the https:// name that `eyeball serve` prints.</Text>
        <Text style={label}>Port</Text>
        <TextInput
          style={input}
          value={port}
          onChangeText={setPort}
          placeholder={String(DEFAULT_PORT)}
          placeholderTextColor={colors.disabled}
          keyboardType="number-pad"
        />
        <Text style={label}>Token</Text>
        <TextInput
          style={input}
          value={token}
          onChangeText={setToken}
          placeholder="from ~/.config/eyeball/remote_token"
          placeholderTextColor={colors.disabled}
          autoCapitalize="none"
          autoCorrect={false}
          secureTextEntry
        />
        {error && <Text style={[styles.error, { color: colors.error }]}>{error}</Text>}
        <Pressable
          onPress={onConnect}
          disabled={busy}
          style={[styles.button, { backgroundColor: busy ? colors.disabled : colors.pass }]}
          accessibilityRole="button"
        >
          {busy ? (
            <ActivityIndicator color={colors.onAccent} />
          ) : (
            <Text style={[styles.buttonText, { color: colors.onAccent }]}>Connect</Text>
          )}
        </Pressable>
        {unlockPrompt.sheet}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  body: { padding: 16, gap: 6 },
  label: { fontSize: 13, marginTop: 10 },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
  question: { fontSize: 18, marginTop: 12 },
  error: { marginTop: 12, fontSize: 14 },
  button: { marginTop: 20, borderRadius: 8, paddingVertical: 14, alignItems: 'center' },
  buttonText: { fontSize: 16, fontWeight: '600' },
});
