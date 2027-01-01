import { router } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { sendMessage, stopChat, takeBack, type ChatState } from './agentChatApi';
import { notSent } from './agentChats';
import { ApiError, describeError, isApiError } from './api';
import type { ChatViewState } from './chatView';
import { voiceOffReason } from './claudeButton';
import { ClaudeVoiceCard } from './ClaudeVoiceCard';
import { readDraft, sendOnce, useDraft, useSending, writeDraft } from './drafts';
import { Button, IconButton } from './parts';
import type { OpenRepo } from './RepoScreen';
import { repoHref } from './serverRoutes';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import { draftField } from './typed';
import { useTerminalFlags, type useClaudeVoice } from './useClaudeVoice';
import type { useReadAloud } from './useReadAloud';
import { visible } from './visible';

/** The foot of a chat of the dashboard: what is written and said to it, and what has not gone out. */

/** The computer takes 64 KB. */
const MAX_TEXT = 16_000;

/** A message that was asked back, with no answer to say whether it came. */
interface Asked { id: string; text: string }
const NONE_ASKED: Asked[] = [];

/** What is done for one chat by a tap: once at a time for each thing, with the unlock, and with what went wrong. */
export function useChatActions(conn: OpenRepo['conn']) {
  const { state: lock } = useTerminalLock();
  const [problem, setProblem] = useState<string | null>(null);
  /** The unlock of now, with which `work` is done: a refusal forgets that one only. */
  const withUnlock = async <T,>(work: (token: string | undefined) => Promise<T>): Promise<T> => {
    const token = lock.tokenFor(conn);
    try {
      return await work(token);
    } catch (e) {
      if (token !== undefined && isApiError(e, 'locked') && e.lockReason === 'locked') lock.forget(conn, token);
      throw e;
    }
  };
  const busy = useRef(new Set<string>());
  const once = (what: string, work: () => Promise<void>) => {
    if (busy.current.has(what)) return;
    busy.current.add(what);
    setProblem(null);
    work().catch((e) => setProblem(describeError(e))).finally(() => busy.current.delete(what));
  };
  return { problem, setProblem, withUnlock, once };
}

export function ChatComposer({ repo, id, name, view, gone, over, spoken: { voice, locked, unlock }, aloud, actions: { setProblem, withUnlock, once }, toEnd }: {
  repo: OpenRepo;
  id: string;
  name: string;
  view: ChatViewState;
  gone: boolean;
  /** Ended or gone: nothing can be written to it. */
  over: boolean;
  spoken: ReturnType<typeof useClaudeVoice>;
  aloud: ReturnType<typeof useReadAloud>;
  actions: ReturnType<typeof useChatActions>;
  toEnd: (animated: boolean) => void;
}) {
  const colors = useColors();
  const { key, conn, status } = repo;
  const { state } = view;
  const flags = useTerminalFlags(repo);

  const field = draftField(id);
  const [draft, setDraft] = useDraft(key, field, '');
  const sending = useSending(key, field);
  /** Puts a message that came back before what was written meanwhile. */
  const giveBack = (text: string) => {
    const since = readDraft(key, field, '');
    writeDraft(key, field, since === '' ? text : `${text}\n${since}`, '');
  };
  const send = () => {
    if (draft.trim() === '') return;
    toEnd(true);
    // It outlives the page, so that a page opened again does not send it twice.
    void sendOnce(key, field, async () => {
      const written = readDraft(key, field, '');
      try {
        await withUnlock((token) => sendMessage(conn, id, written.trim(), token));
      } catch (e) {
        throw new ApiError('server', notSent(e));
      }
      // What came back meanwhile stands before it and stays.
      const now = readDraft<string>(key, field, '');
      if (now === written) writeDraft(key, field, '', '');
      else if (now.endsWith(`\n${written}`)) writeDraft(key, field, now.slice(0, -written.length - 1), '');
    });
  };

  const askedField = `asked ${id}`;
  const [asked] = useDraft<Asked[]>(key, askedField, NONE_ASKED);
  const readAsked = () => readDraft(key, askedField, NONE_ASKED);
  const keepAsked = (list: Asked[]) => writeDraft(key, askedField, list.length > 0 ? list : NONE_ASKED, NONE_ASKED);
  // Once the chat shows what became of them: one that neither waits nor was sent is the owner's again.
  useEffect(() => {
    if (!state) return;
    const decided = asked.filter((a) => !state.queue.some((m) => m.id === a.id));
    if (decided.length === 0) return;
    keepAsked(asked.filter((a) => !decided.includes(a)));
    for (const a of decided.reverse()) if (!view.items.some((i) => i.id === a.id)) giveBack(a.text);
  });
  const take = (message: string) => once(`take ${message}`, async () => {
    const text = state?.queue.find((m) => m.id === message)?.text;
    const before = readAsked().some((a) => a.id === message);
    const others = () => readAsked().filter((a) => a.id !== message);
    keepAsked(others());
    try {
      giveBack(await withUnlock((token) => takeBack(conn, id, message, token)));
    } catch (e) {
      // Without an answer it may have been taken.
      if (text && (before || isApiError(e, 'unreachable'))) keepAsked([...others(), { id: message, text }]);
      throw e;
    }
  });
  const stop = () => once('stop', () => withUnlock((token) => stopChat(conn, id, token)));

  const speaking = 'target' in voice.state && voice.state.target?.server === key && voice.state.target.session === id;
  const onMic = () => {
    if (!flags) return;
    if (!flags.voice) { setProblem(voiceOffReason(flags.voiceStatus, flags.voiceReason)); return; }
    aloud.dispatch({ type: 'close' });
    voice.record({ server: key, session: id });
  };
  const card = (
    <ClaudeVoiceCard serverKey={key} title={`Speak to ${name}`} agent={name} sessions={[]} session={id} onSession={() => {}} voice={voice} locked={locked}
      onUnlock={() => void unlock()} blocked={over} />
  );

  const line = (text: string, tone: 'muted' | 'error' | 'text' = 'muted') => <Text accessibilityLiveRegion="polite" style={[styles.line, { color: colors[tone] }]}>{text}</Text>;
  const terminal = (handoff: string) => {
    const session = status.sessions?.find((s) => (s.handoff as { id?: unknown } | null)?.id === handoff)?.id;
    router.push(repoHref(key, 'terminal', { session }) as never);
  };
  const foot = [styles.foot, { borderColor: colors.border }];

  if (over) {
    return (
      <View style={foot}>
        {line(gone ? 'This chat is gone.' : 'This chat has ended.', 'text')}
        {!gone && state?.reason && line(state.reason)}
        {line('Resume it on the computer')}
        {/* Of a gone chat opened anew nothing is known but what was asked back. */}
        <Unsent queue={state?.queue ?? NONE_ASKED} asked={state ? NONE_ASKED : asked} draft={draft} error={sending.error} />
        {/* A take that was under way: it can be heard and thrown away, not sent. */}
        {speaking && (voice.state.kind === 'stopping' || voice.state.kind === 'review' || voice.state.kind === 'sending' || voice.state.kind === 'error') && card}
      </View>
    );
  }
  if (!state) return null;
  return (
    <View style={foot}>
      {state.queue.length > 0 && <Waiting queue={state.queue} taking={draft !== '' || sending.busy} written={draft !== ''} onTake={take} />}
      {state.handoffs.map((h) => (
        <View key={h.id} style={styles.handoff}>
          <Text selectable numberOfLines={3} style={[styles.small, { color: colors.muted }]}>{visible(h.text)}</Text>
          <Button title={`${name} opened a command for you`} onPress={() => terminal(h.id)} />
        </View>
      ))}
      {sending.error && line(sending.error, 'error')}
      {(state.status === 'working' || state.status === 'asking') && <View style={styles.right}><Button title="Stop" tone="no" onPress={stop} /></View>}
      {speaking ? card : (
        <View style={styles.write}>
          <TextInput value={draft} onChangeText={setDraft} editable={!sending.busy} multiline maxLength={MAX_TEXT} placeholder={`Write to ${name}`} placeholderTextColor={colors.muted}
            accessibilityLabel={`Write to ${name}`} style={[styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }]} />
          <IconButton name="mic" label={`Speak to ${name}`} disabled={!flags} onPress={onMic} />
          <Button title="Send" tone="go" disabled={sending.busy || draft.trim() === ''} onPress={send} />
        </View>
      )}
    </View>
  );
}

/** The owner's words that a chat which is over did not get, and those of which that is not known (`asked`), to be
 * copied from here. */
function Unsent({ queue, asked, draft, error }: { queue: (Asked & { files?: ChatState['queue'][number]['files'] })[]; asked: Asked[]; draft: string; error: string | null }) {
  const colors = useColors();
  const not = queue.length > 0 || draft !== '' || error !== null;
  if (!not && asked.length === 0) return null;
  const words = (text: string) => <Text selectable style={[styles.line, { color: colors.text }]}>{text}</Text>;
  const title = (text: string) => <Text style={[styles.title, { color: colors.text }]}>{text}</Text>;
  return (
    <ScrollView style={styles.queue} contentContainerStyle={styles.queued}>
      {not && title('Not sent')}
      {error && <Text selectable style={[styles.line, { color: colors.error }]}>{error}</Text>}
      {queue.map((m) => (
        <View key={m.id} style={[styles.waiting, { backgroundColor: colors.card }]}>
          {m.text !== '' && words(m.text)}
          {m.files?.map((f) => <Text key={f.id} selectable style={[styles.small, { color: colors.muted }]}>{`File: ${visible(f.name)}`}</Text>)}
        </View>
      ))}
      {draft !== '' && words(draft)}
      {asked.length > 0 && title('It is not known whether this was sent.')}
      {asked.map((m) => <View key={m.id} style={[styles.waiting, { backgroundColor: colors.card }]}>{words(m.text)}</View>)}
    </ScrollView>
  );
}

/** The messages that wait to be sent. `taking`: nothing can be taken back now, as the field has words (`written`) or
 * they are on their way. */
function Waiting({ queue, taking, written, onTake }: { queue: ChatState['queue']; taking: boolean; written: boolean; onTake: (id: string) => void }) {
  const colors = useColors();
  return (
    <>
      <ScrollView style={styles.queue} contentContainerStyle={styles.queued} keyboardShouldPersistTaps="handled">
        {queue.map((m) => (
          <View key={m.id} style={[styles.waiting, { backgroundColor: colors.card }]}>
            <Text style={[styles.small, { color: colors.muted }]}>{m.held ? 'Held back. Goes out with your next message.' : 'Waits for its turn.'}</Text>
            {m.text !== '' && <Text numberOfLines={3} style={[styles.line, { color: colors.text }]}>{m.text}</Text>}
            {m.files?.map((f) => <Text key={f.id} numberOfLines={1} ellipsizeMode="middle" style={[styles.small, { color: colors.muted }]}>{`File: ${visible(f.name)}`}</Text>)}
            {/* The phone can not attach files again, so taking it back would lose them. */}
            {m.files?.length ? <Text style={[styles.small, { color: colors.muted }]}>It has files: take it back on the computer.</Text>
              : <View style={styles.right}><Button title="Take back" disabled={taking} onPress={() => onTake(m.id)} /></View>}
          </View>
        ))}
      </ScrollView>
      {written && queue.some((m) => !m.files?.length) && <Text style={[styles.small, { color: colors.muted }]}>Empty the field to take a message back.</Text>}
    </>
  );
}

const styles = StyleSheet.create({
  line: { fontSize: 15, lineHeight: 21, paddingVertical: 4 },
  title: { fontSize: 15, fontWeight: '600' },
  small: { fontSize: 13 },
  foot: { borderTopWidth: StyleSheet.hairlineWidth, padding: 10, gap: 8 },
  queue: { maxHeight: 200, flexGrow: 0 },
  queued: { gap: 8 },
  waiting: { borderRadius: 10, padding: 10, gap: 4 },
  handoff: { gap: 4 },
  right: { flexDirection: 'row', justifyContent: 'flex-end' },
  write: { flexDirection: 'row', alignItems: 'flex-end', gap: 8 },
  input: { flex: 1, minWidth: 0, minHeight: 44, maxHeight: 140, borderWidth: 1, borderRadius: 10, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
});
