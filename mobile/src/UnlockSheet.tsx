import { ReactElement, useCallback, useRef, useState } from 'react';
import { KeyboardAvoidingView, Modal, Platform, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { unlockGroup } from './computers';
import { Icon } from './Icon';
import { useServers } from './ServersContext';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import type { Connection } from './types';
import { unlockErrorText } from './unlockText';

/** A sheet that unlocks the terminal of `wanted`, and with it its whole computer, or its host for a single repo:
 * fingerprint first, then (only after it succeeds) the password.
 * A remembered password skips the field: the fingerprint alone unlocks. */
export function UnlockSheet({ wanted, onDone }: { wanted: Connection; onDone: (unlocked: boolean) => void }) {
  const colors = useColors();
  const { servers, computers, summaries } = useServers();
  const { unlock } = useTerminalLock();
  const group = unlockGroup(servers, computers, summaries, wanted);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [password, setPassword] = useState('');
  const [remember, setRemember] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const attempt = async (typed: string | null) => {
    setBusy(true);
    setError(null);
    const result = await unlock(group, wanted, typed, remember).catch(
      (e): { kind: 'error'; message: string } => ({ kind: 'error', message: e instanceof Error ? e.message : 'could not unlock' }),
    );
    setBusy(false);
    if (result.kind === 'ok') { onDone(true); return; }
    // The fingerprint passed when the server was asked for a password, so the field may open.
    if (result.kind === 'need_password' || result.kind === 'wrong') setPasswordOpen(true);
    if (result.kind === 'wrong') setPassword('');
    setError(unlockErrorText(result));
  };

  const typedReady = passwordOpen && password.length > 0;
  return (
    <Modal transparent animationType="slide" onRequestClose={() => onDone(false)}>
      <Pressable style={styles.scrim} onPress={() => onDone(false)} accessibilityLabel="Close" />
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <View style={[styles.sheet, { backgroundColor: colors.page, borderColor: colors.border }]}>
        <Text style={[styles.title, { color: colors.text }]}>Unlock the terminal</Text>
        <Text style={{ color: colors.muted }}>{group.label}</Text>
        <Pressable onPress={() => void attempt(null)} disabled={busy} accessibilityRole="button"
          style={[styles.button, { backgroundColor: colors.pass }, busy && { opacity: 0.5 }]}>
          <Text style={{ color: colors.onAccent, fontWeight: '600' }}>Unlock with fingerprint</Text>
        </Pressable>
        <TextInput
          value={password}
          onChangeText={setPassword}
          editable={passwordOpen && !busy}
          secureTextEntry
          autoCapitalize="none"
          autoCorrect={false}
          placeholder="Terminal password"
          placeholderTextColor={colors.disabled}
          accessibilityLabel="Terminal password"
          style={[styles.input, { color: colors.text, borderColor: colors.border }, !passwordOpen && { opacity: 0.4 }]}
        />
        <Pressable onPress={() => setRemember((r) => !r)} disabled={!passwordOpen} accessibilityRole="checkbox"
          accessibilityState={{ checked: remember, disabled: !passwordOpen }}
          style={[styles.remember, !passwordOpen && { opacity: 0.4 }]}>
          <View style={[styles.box, { borderColor: colors.text }]}>{remember && <Icon name="check" color={colors.text} size={18} />}</View>
          <Text style={{ color: colors.text }}>Remember on this phone</Text>
        </Pressable>
        {error && <Text accessibilityLiveRegion="polite" style={{ color: colors.error }}>{error}</Text>}
        <Pressable onPress={() => void attempt(password)} disabled={!typedReady || busy} accessibilityRole="button"
          style={[styles.button, { backgroundColor: colors.pass }, (!typedReady || busy) && { opacity: 0.5 }]}>
          <Text style={{ color: colors.onAccent, fontWeight: '600' }}>{busy ? 'Unlocking…' : 'Unlock'}</Text>
        </Pressable>
      </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

/** `ask(conn)` shows the sheet and settles true once that connection is unlocked, false if it was closed, by the person
 * or with `close()`. Render `sheet`. */
export function useUnlockPrompt(): { ask: (conn: Connection) => Promise<boolean>; close: () => void; sheet: ReactElement | null } {
  const [wanted, setWanted] = useState<Connection | null>(null);
  const pending = useRef<((unlocked: boolean) => void) | null>(null);
  const ask = useCallback((conn: Connection) => new Promise<boolean>((resolve) => {
    pending.current?.(false);
    pending.current = resolve;
    setWanted(conn);
  }), []);
  const done = useCallback((unlocked: boolean) => {
    pending.current?.(unlocked);
    pending.current = null;
    setWanted(null);
  }, []);
  const close = useCallback(() => done(false), [done]);
  // Keyed so every opening starts with a fresh fingerprint-first sheet.
  return { ask, close, sheet: wanted === null ? null : <UnlockSheet key={`${wanted.host}:${wanted.port}`} wanted={wanted} onDone={done} /> };
}

const styles = StyleSheet.create({
  scrim: { flex: 1, backgroundColor: 'rgba(0,0,0,0.4)' },
  sheet: { padding: 20, gap: 12, borderTopWidth: 1, borderTopLeftRadius: 16, borderTopRightRadius: 16 },
  title: { fontSize: 18, fontWeight: '600' },
  button: { minHeight: 48, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 10, fontSize: 16 },
  remember: { minHeight: 44, flexDirection: 'row', alignItems: 'center', gap: 10 },
  box: { width: 22, height: 22, borderWidth: 1.5, borderRadius: 4, alignItems: 'center', justifyContent: 'center' },
});
