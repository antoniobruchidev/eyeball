import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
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
import { DEFAULT_PORT, parseConnection } from '@/connection';
import { useQueue } from '@/QueueContext';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';

export default function ConnectScreen() {
  const colors = useColors();
  const { conn } = useQueue();
  const { add, select } = useServers();
  const { reason, mode } = useLocalSearchParams<{ reason?: string; mode?: string }>();
  // mode=add is a new server: nothing to prefill from the selected one.
  const prefill = mode === 'add' ? null : conn;
  const [host, setHost] = useState(prefill?.host ?? '');
  const [port, setPort] = useState(String(prefill?.port ?? DEFAULT_PORT));
  const [token, setToken] = useState(prefill?.token ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(
    reason === 'rejected' ? 'Token rejected — re-enter it' : null,
  );

  async function onConnect() {
    const parsed = parseConnection({ host, port, token });
    if (!parsed.ok) {
      setError(parsed.error);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await connect(parsed.conn);
      const identity = identityOf(await getConfig(result.conn));
      if (!identity) {
        setError('Update eyeball on the computer: this server does not say which repo it serves');
        return;
      }
      await add({ ...identity, conn: result.conn });
      select(identity.id);
      if (router.canGoBack()) router.back();
      else router.replace('/queue');
    } catch (e) {
      setError(isApiError(e, 'unauthorized') ? 'Wrong token' : describeError(e));
    } finally {
      setBusy(false);
    }
  }

  const input = [styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }];
  const label = [styles.label, { color: colors.muted }];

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
  error: { marginTop: 12, fontSize: 14 },
  button: { marginTop: 20, borderRadius: 8, paddingVertical: 14, alignItems: 'center' },
  buttonText: { fontSize: 16, fontWeight: '600' },
});
