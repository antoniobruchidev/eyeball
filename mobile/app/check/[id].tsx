import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { describeError, isApiError, setVerdict } from '@/api';
import { useQueue } from '@/QueueContext';
import { findTask, notePayload, verdictButtons } from '@/review';
import { useColors } from '@/theme';
import type { Verdict } from '@/types';

export default function CheckScreen() {
  const colors = useColors();
  const { id } = useLocalSearchParams<{ id: string }>();
  const { conn, list, refresh, markRejected } = useQueue();
  const task = list ? findTask(list, Number(id)) : undefined;
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);
  const buttons = verdictButtons({ note, busy });

  // The queue stops polling while this screen is up; check it's still open.
  useFocusEffect(
    useCallback(() => {
      refresh();
    }, [refresh]),
  );

  async function submit(verdict: Verdict) {
    if (!conn || !task || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      await setVerdict(conn, task.id, verdict, notePayload(note));
      router.back();
      refresh();
    } catch (e) {
      if (isApiError(e, 'unauthorized')) {
        markRejected();
        router.back();
        return;
      }
      setError(describeError(e));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  const title = <Stack.Screen options={{ title: `#${id}` }} />;

  if (!list) {
    return (
      <>
        {title}
        <ActivityIndicator style={{ marginTop: 32 }} />
      </>
    );
  }

  if (!task) {
    return (
      <>
        {title}
        <View style={styles.body}>
          <Text style={[styles.what, { color: colors.text }]}>This check is no longer awaiting review.</Text>
          <Pressable
            onPress={() => router.back()}
            style={[styles.button, { backgroundColor: colors.card, borderColor: colors.border, borderWidth: 1 }]}
            accessibilityRole="button"
          >
            <Text style={[styles.buttonText, { color: colors.text }]}>Back to queue</Text>
          </Pressable>
        </View>
      </>
    );
  }

  return (
    <>
      {title}
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <Text style={[styles.title, { color: colors.text }]}>{task.title}</Text>
          <Text style={[styles.meta, { color: colors.muted }]} selectable>
            {task.path}
            {task.feature ? ` · ${task.feature}` : ''}
          </Text>
          <Text style={[styles.what, { color: colors.text }]} selectable>
            {task.what_to_check}
          </Text>
          <TextInput
            style={[styles.note, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }]}
            value={note}
            onChangeText={setNote}
            placeholder="Note (required to fail)"
            placeholderTextColor={colors.disabled}
            multiline
            textAlignVertical="top"
          />
          {error && <Text style={[styles.error, { color: colors.error }]}>{error}</Text>}
          <View style={styles.buttons}>
            <Pressable
              onPress={() => submit('fail')}
              disabled={!buttons.fail}
              style={[styles.button, styles.half, { backgroundColor: buttons.fail ? colors.fail : colors.disabled }]}
              accessibilityRole="button"
              accessibilityState={{ disabled: !buttons.fail }}
            >
              <Text style={[styles.buttonText, { color: colors.onAccent }]}>Fail</Text>
            </Pressable>
            <Pressable
              onPress={() => submit('pass')}
              disabled={!buttons.pass}
              style={[styles.button, styles.half, { backgroundColor: buttons.pass ? colors.pass : colors.disabled }]}
              accessibilityRole="button"
              accessibilityState={{ disabled: !buttons.pass }}
            >
              {busy ? (
                <ActivityIndicator color={colors.onAccent} />
              ) : (
                <Text style={[styles.buttonText, { color: colors.onAccent }]}>Pass</Text>
              )}
            </Pressable>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </>
  );
}

const styles = StyleSheet.create({
  body: { padding: 16, gap: 12 },
  title: { fontSize: 20, fontWeight: '600' },
  meta: { fontSize: 13 },
  what: { fontSize: 16, lineHeight: 23 },
  note: { minHeight: 96, borderWidth: 1, borderRadius: 8, padding: 12, fontSize: 16 },
  error: { fontSize: 14 },
  buttons: { flexDirection: 'row', gap: 12 },
  button: { borderRadius: 8, paddingVertical: 14, alignItems: 'center' },
  half: { flex: 1 },
  buttonText: { fontSize: 16, fontWeight: '600' },
});
