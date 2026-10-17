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
import { connect, describeError, getConfig, identityOf, isApiError } from '@/api';
import { parseConnectLink } from '@/connectLink';
import { DEFAULT_PORT, parseConnection } from '@/connection';
import { sameAddress } from '@/servers';
import { useQueue } from '@/QueueContext';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';
import type { Connection } from '@/types';

/** The one-time pairing code rides the first requests only; what is saved never carries it. */
function withoutPair(conn: Connection): Connection {
  const { pair: _pair, ...kept } = conn;
  return kept;
}

export default function ConnectScreen() {
  const colors = useColors();
  const { conn } = useQueue();
  const { add, addPending, select, servers } = useServers();
  const params = useLocalSearchParams();
  const { reason, mode } = params as { reason?: string; mode?: string };
  // A scanned QR arrives as eyeball://connect?...; a partial link is just the form.
  const link = useMemo(
    () => parseConnectLink(params),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [params.host, params.port, params.secure, params.token, params.pair],
  );
  const [pending, setPending] = useState<
    | { state: 'checking' }
    | { state: 'error'; message: string }
    | { state: 'ask'; conn: Connection; id: string; project: string }
    // Reached, token accepted, but the owner has not let this phone in: it can only be kept and waited on.
    | { state: 'waiting'; conn: Connection }
    | null
  >(null);
  // mode=add is a new server: nothing to prefill from the selected one.
  const prefill = mode === 'add' ? null : conn;
  const [host, setHost] = useState(prefill?.host ?? '');
  const [port, setPort] = useState(String(prefill?.port ?? DEFAULT_PORT));
  const [token, setToken] = useState(prefill?.token ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(
    reason === 'rejected' ? 'Token rejected — re-enter it' : null,
  );

  // A server already listed keeps its device: a new one would need approving all over again.
  const withKnownDevice = (c: Connection): Connection => {
    const device = servers.find((s) => sameAddress(s.conn, c))?.conn.device;
    return device && !c.device ? { ...c, device } : c;
  };

  useEffect(() => {
    if (!link) {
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
            : { state: 'error', message: 'Update eyeball on the computer: this server does not say which repo it serves' },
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

  function leave() {
    if (router.canGoBack()) router.back();
    else router.replace('/queue');
  }

  function cancelLink() {
    if (router.canGoBack()) router.back();
    else if (servers.length > 0) router.replace('/queue');
    else router.replace({ pathname: '/connect' });
  }

  async function onAdd(ask: { conn: Connection; id: string; project: string }) {
    setBusy(true);
    try {
      await add({ id: ask.id, project: ask.project, conn: withoutPair(ask.conn) });
      select(ask.id);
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
        setError('Update eyeball on the computer: this server does not say which repo it serves');
        return;
      }
      await add({ ...identity, conn: withoutPair(result.conn) });
      select(identity.id);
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

  if (pending) {
    const button = (bg: string) => [styles.button, { backgroundColor: bg }];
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
        <Pressable onPress={cancelLink} style={button(colors.card)} accessibilityRole="button">
          <Text style={[styles.buttonText, { color: colors.text }]}>Cancel</Text>
        </Pressable>
      </ScrollView>
    );
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <Text style={label}>Host IP</Text>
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
        <Text style={label}>With TLS on, use the https://name from `eyeball serve` — an IP fails the certificate.</Text>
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
          placeholder="from .eyeball/remote_token"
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
