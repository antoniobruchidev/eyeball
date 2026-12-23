import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, AppState, FlatList, KeyboardAvoidingView, Linking, Platform, Pressable, StyleSheet, Switch, Text, TextInput, View,
} from 'react-native';
import {
  clearRoom, deleteRoomMessage, describeError, getRoom, markRoomRead, roomAudioSource, sendRoomMessage, sendRoomVoice,
} from '@/api';
import { relativeTime } from '@/devices';
import { readDraft, sendOnce, useDraft, useSending } from '@/drafts';
import { startPolling } from '@/polling';
import { COUNTER_FROM, canDelete, formatElapsed, linkify, MAX_CHARS, roomView, senderLabel, syncRoom } from '@/room';
import { Icon } from '@/Icon';
import { Button } from '@/parts';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';
import type { RoomMessage } from '@/types';
import { useNotePlayer, useVoiceNote } from '@/useVoiceNote';

const POLL_MS = 5000;

/** One chat between the owner and every allowed device. A secret message is not rendered at all until it is tapped. */
function RoomScreen({ repo: { key, conn } }: { repo: OpenRepo }) {
  const colors = useColors();
  const { roles, setRoom } = useServers();
  const connRef = useRef(conn);
  connRef.current = conn;
  // A role not known yet is not the owner's.
  const { owner: isOwnerView, role: viewRole } = roomView(roles, key);

  const [messages, setMessages] = useState<RoomMessage[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [revealed, setRevealed] = useState<Set<number>>(new Set());
  const [draft, setDraft] = useDraft(key, 'room', '');
  const [secret, setSecret] = useDraft(key, 'room secret', false);
  const [error, setError] = useState<string | null>(null);
  const { busy, error: sendError } = useSending(key, 'room');
  const cache = useRef<RoomMessage[]>([]);
  const lastRead = useRef(0);
  const loadSeq = useRef(0);
  const alive = useRef(true);
  const list = useRef<FlatList<RoomMessage>>(null);
  useEffect(() => () => { alive.current = false; }, []);

  const markRead = useCallback(() => {
    const newest = cache.current.at(-1)?.id ?? 0;
    if (AppState.currentState !== 'active' || newest <= lastRead.current) return;
    lastRead.current = newest;
    markRoomRead(connRef.current, newest).then(
      () => { if (alive.current) setRoom(key, 0); },
      () => { lastRead.current = 0; },
    );
  }, [key, setRoom]);

  const load = useCallback(async () => {
    // A slower, earlier response must not overwrite a newer merge.
    const seq = ++loadSeq.current;
    try {
      const next = await syncRoom(cache.current, (after) => getRoom(connRef.current, after));
      if (!alive.current || seq !== loadSeq.current) return;
      cache.current = next;
      setMessages(next);
      setLoaded(true);
      setError(null);
      markRead();
    } catch (e) {
      if (alive.current && !loaded) setError(describeError(e));
    }
  }, [markRead, loaded]);

  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => startPolling(() => { void loadRef.current(); }, POLL_MS, AppState), [key]);

  const fail = (e: unknown) => { if (alive.current) setError(describeError(e)); };

  const voice = useVoiceNote(async (clip, durationMs, asSecret) => {
    await sendRoomVoice(conn, clip, durationMs, asSecret);
    // The switch stays for a text that is still being written.
    if (readDraft(key, 'room', '') === '') setSecret(false);
    void load();
  });
  const sourceOf = useCallback((id: number) => roomAudioSource(connRef.current, id), []);
  const notes = useNotePlayer(sourceOf);

  async function send() {
    const body = draft.trim();
    if (!body) return;
    setError(null);
    const sent = await sendOnce(key, 'room', async () => {
      await sendRoomMessage(conn, body, secret);
      if (readDraft(key, 'room', '') === draft) {
        setDraft('');
        setSecret(false);
      }
    });
    if (sent) void load();
  }

  const remove = (m: RoomMessage) => {
    Alert.alert('Delete this message for everyone?', undefined, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Delete',
        style: 'destructive',
        onPress: () => { deleteRoomMessage(conn, m.id).then(() => load(), fail); },
      },
    ]);
  };

  const clear = () => {
    Alert.alert('Clear every message and voice note?', undefined, [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Clear room', style: 'destructive', onPress: () => { clearRoom(conn).then(() => load(), fail); } },
    ]);
  };

  const recording = voice.state === 'recording';
  const recordBusy = voice.state === 'asking' || voice.state === 'review' || voice.state === 'sending' || busy;

  const renderText = (text: string) => (
    <Text style={[styles.text, { color: colors.text }]}>
      {linkify(text).map((part, i) => part.href ? (
        <Text key={i} style={styles.link} onPress={() => { Linking.openURL(part.href!).catch(() => {}); }}>{part.text}</Text>
      ) : (
        <Text key={i}>{part.text}</Text>
      ))}
    </Text>
  );

  const renderItem = ({ item: m }: { item: RoomMessage }) => {
    const hidden = m.secret && !m.deleted && !revealed.has(m.id);
    return (
      <View style={[styles.msg, { borderColor: colors.border, backgroundColor: m.mine ? colors.card : colors.page }]}>
        <View style={styles.meta}>
          <Text style={[styles.sender, { color: colors.text }]}>{senderLabel(m, viewRole)}</Text>
          <Text style={[styles.when, { color: colors.muted }]}>{relativeTime(m.created_at)}</Text>
          {!m.deleted && canDelete(m, viewRole) && (
            <Pressable onPress={() => remove(m)} accessibilityRole="button" accessibilityLabel="Delete for everyone" hitSlop={10}>
              <Text style={{ color: colors.muted, fontSize: 12 }}>Delete</Text>
            </Pressable>
          )}
        </View>
        {m.deleted ? (
          <Text style={[styles.text, { color: colors.muted, fontStyle: 'italic' }]}>Deleted</Text>
        ) : hidden ? (
          // A hidden secret renders no text and no player: nothing depends on a blur.
          <Pressable
            onPress={() => setRevealed((prev) => new Set(prev).add(m.id))}
            accessibilityRole="button"
            style={[styles.secret, { borderColor: colors.border }]}
          >
            <Text style={{ color: colors.muted }}>Secret, tap to show</Text>
          </Pressable>
        ) : m.audio ? (
          <Pressable
            onPress={() => notes.toggle(m.id)}
            accessibilityRole="button"
            accessibilityLabel={notes.current === m.id && notes.playing ? 'Pause voice note' : 'Play voice note'}
            style={[styles.play, { borderColor: colors.border }]}
          >
            <Icon name={notes.current === m.id && notes.playing ? 'pause' : 'play'} color={colors.text} size={18} />
            {m.duration_ms != null && <Text style={{ color: colors.text, fontSize: 16 }}>{formatElapsed(m.duration_ms)}</Text>}
          </Pressable>
        ) : renderText(m.body ?? '')}
      </View>
    );
  };

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={90}>
      {isOwnerView && (
        <View style={[styles.bar, { borderColor: colors.border }]}>
          <Pressable onPress={clear} accessibilityRole="button" hitSlop={8}>
            <Text style={{ color: colors.error, fontSize: 14 }}>Clear room</Text>
          </Pressable>
        </View>
      )}
      <FlatList
        ref={list}
        data={messages}
        extraData={`${revealed.size}:${notes.current}:${notes.playing}`}
        keyExtractor={(m) => String(m.id)}
        renderItem={renderItem}
        onContentSizeChange={() => list.current?.scrollToEnd({ animated: false })}
        ListEmptyComponent={loaded ? <Text style={[styles.empty, { color: colors.muted }]}>No messages yet.</Text> : null}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={{ paddingVertical: 8 }}
      />
      {(error || sendError || voice.error) && (
        <Text style={[styles.error, { color: colors.error }]} accessibilityLiveRegion="polite">{error ?? sendError ?? voice.error}</Text>
      )}
      <View style={[styles.composer, { borderColor: colors.border }]}>
        <TextInput
          value={draft}
          onChangeText={setDraft}
          placeholder="Message"
          placeholderTextColor={colors.muted}
          multiline
          maxLength={MAX_CHARS}
          accessibilityLabel="Message"
          style={[styles.input, { color: colors.text, borderColor: colors.border }]}
        />
        {voice.state === 'review' && (
          <View style={styles.actions}>
            <Text style={[styles.waits, { color: colors.text }]}>Your recording was not sent</Text>
            <Button title="Discard" label="Discard your recording" onPress={voice.discard} />
            <Button title="Send" label="Send your recording" tone="go" onPress={() => voice.send(secret)} />
          </View>
        )}
        <View style={styles.actions}>
          <View style={styles.secretRow}>
            <Switch value={secret} onValueChange={setSecret} accessibilityLabel="Secret" />
            <Text style={{ color: colors.text }}>Secret</Text>
          </View>
          {draft.length > COUNTER_FROM && (
            <Text style={{ color: colors.muted, fontSize: 12 }}>{draft.length}/{MAX_CHARS}</Text>
          )}
          <Pressable
            onPress={recording ? voice.stop : () => voice.start(secret)}
            disabled={recordBusy && !recording}
            accessibilityRole="button"
            accessibilityLabel={recording ? 'Stop and send the voice note' : 'Record a voice note'}
            style={[styles.button, { backgroundColor: recording ? colors.fail : colors.card, borderColor: colors.border, opacity: recordBusy && !recording ? 0.5 : 1 }]}
          >
            <Text style={{ color: recording ? colors.onAccent : colors.text }}>
              {recording ? `Stop ${formatElapsed(voice.elapsed)}` : voice.state === 'sending' ? 'Sending…' : 'Record'}
            </Text>
          </Pressable>
          <Pressable
            onPress={() => { void send(); }}
            disabled={!draft.trim() || busy}
            accessibilityRole="button"
            style={[styles.button, { backgroundColor: colors.pass, borderColor: colors.pass, opacity: !draft.trim() || busy ? 0.5 : 1 }]}
          >
            <Text style={{ color: colors.onAccent, fontWeight: '600' }}>Send</Text>
          </Pressable>
        </View>
      </View>
    </KeyboardAvoidingView>
  );
}

export default repoScreen('room', RoomScreen);

const styles = StyleSheet.create({
  bar: { flexDirection: 'row', justifyContent: 'flex-end', paddingHorizontal: 16, paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth },
  msg: { marginHorizontal: 12, marginVertical: 4, padding: 10, borderWidth: StyleSheet.hairlineWidth, borderRadius: 10, gap: 6 },
  meta: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  sender: { fontSize: 13, fontWeight: '700' },
  when: { flex: 1, fontSize: 12 },
  text: { fontSize: 15 },
  link: { textDecorationLine: 'underline' },
  secret: { borderWidth: 1, borderStyle: 'dashed', borderRadius: 8, padding: 10, alignItems: 'center' },
  play: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, borderWidth: 1, borderRadius: 22, paddingVertical: 8, paddingHorizontal: 16, alignSelf: 'flex-start' },
  empty: { padding: 32, textAlign: 'center', fontSize: 15 },
  error: { paddingHorizontal: 16, paddingVertical: 6, fontSize: 13 },
  composer: { borderTopWidth: StyleSheet.hairlineWidth, padding: 10, gap: 8 },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 8, minHeight: 44, maxHeight: 120, fontSize: 15 },
  actions: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  waits: { flex: 1, fontSize: 15 },
  secretRow: { flexDirection: 'row', alignItems: 'center', gap: 6, flex: 1 },
  button: { borderWidth: 1, borderRadius: 20, paddingVertical: 10, paddingHorizontal: 16, minHeight: 44, justifyContent: 'center' },
});
