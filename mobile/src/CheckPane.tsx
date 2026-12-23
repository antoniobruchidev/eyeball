import { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Linking,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Markdown } from './Markdown';
import { describeError, isApiError, setVerdict } from '@/api';
import { useDraft, writeDraft } from '@/drafts';
import { useQueue } from '@/QueueContext';
import type { OpenRepo } from '@/RepoScreen';
import { openLink } from '@/openLink';
import { useCanSeeFiles } from './useCanSeeFiles';
import { TaskFiles } from './TaskFiles';
import { findTask, notePayload, verdictButtons } from '@/review';
import { useColors } from '@/theme';
import type { Verdict } from '@/types';

interface Props {
  repo: OpenRepo;
  id: number;
  /** Leave this task: back on a phone, the next task on a tablet. */
  onDone: () => void;
  /** The button on a task that is no longer awaiting review. */
  leaveLabel: string;
}

export function CheckPane({ repo, id, onDone, leaveLabel }: Props) {
  const colors = useColors();
  const { conn, list: selectedList, appUrl, refresh, markRejected } = useQueue();
  // Under another page the queue may be of another repo.
  const list = conn === repo.conn ? selectedList : null;
  const filesOk = useCanSeeFiles();
  const task = list ? findTask(list, id) : undefined;
  const field = `check ${id}`;
  const [note, setNote] = useDraft(repo.key, field, '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);
  // Given elsewhere: the note was for that round.
  const over = list !== null && !task;
  useEffect(() => { if (over) writeDraft(repo.key, field, '', ''); }, [over, repo.key, field]);
  const buttons = verdictButtons({ note, busy });

  async function submit(verdict: Verdict) {
    if (!conn || !task || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      await setVerdict(conn, task.id, verdict, notePayload(note));
      writeDraft(repo.key, field, '', '');
      onDone();
      refresh();
    } catch (e) {
      if (isApiError(e, 'unauthorized')) {
        markRejected();
        onDone();
        return;
      }
      setError(describeError(e));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  if (!list) return <ActivityIndicator style={{ marginTop: 32 }} />;

  if (!task) {
    return (
      <View style={styles.body}>
        <Text style={[styles.what, { color: colors.text }]}>This check is no longer awaiting review.</Text>
        <Pressable
          onPress={onDone}
          style={[styles.button, { backgroundColor: colors.card, borderColor: colors.border, borderWidth: 1 }]}
          accessibilityRole="button"
        >
          <Text style={[styles.buttonText, { color: colors.text }]}>{leaveLabel}</Text>
        </Pressable>
      </View>
    );
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <Text style={[styles.title, { color: colors.text }]}>{task.title}</Text>
        <Text style={[styles.meta, { color: colors.muted }]} selectable>
          {task.path}
          {task.feature ? ` · ${task.feature}` : ''}
          {task.role ? ` · role: ${task.role}` : ''}
          {task.paid === true ? ' · paid' : ''}
        </Text>
        {(() => {
          const link = openLink(task, appUrl);
          if (!link) return null;
          if ('reason' in link) {
            return <Text style={[styles.meta, { color: colors.muted }]}>{link.reason}</Text>;
          }
          return (
            <Pressable
              onPress={() => { Linking.openURL(link.url).catch(() => {}); }}
              style={[styles.button, { backgroundColor: colors.card, borderColor: colors.border, borderWidth: 1 }]}
              accessibilityRole="link"
              accessibilityHint={link.url}
            >
              <Text style={[styles.buttonText, { color: colors.text }]}>Open {task.path}</Text>
            </Pressable>
          );
        })()}
        {task.kind === 'probe' && (
          <Text style={[styles.meta, { color: colors.error }]}>Probe — run it on a computer, then record the verdict here.</Text>
        )}
        <Markdown text={task.what_to_check} />
        {/* The route is the owner's: no other role asks for it, or sees a trace of it. */}
        {conn && filesOk && <TaskFiles conn={conn} taskId={task.id} />}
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
