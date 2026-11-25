import { useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, AppState, PanResponder, Pressable, StyleSheet, Text, View } from 'react-native';
import {
  closeTerminalSession, describeError, getConfig, isApiError, listTerminalSessions, openTerminalSession, sendVoiceClip,
  sameFlags, terminalFlagsOf, type AgentSession, type TerminalFlags,
} from '@/api';
import { claudeAction, claudeButton, orphanedTake, START_CLAUDE, voiceOffReason } from '@/claudeButton';
import { startPolling } from '@/polling';
import { keyFromParam } from '@/serverRoutes';
import { runGated } from '@/services';
import { useServers } from '@/ServersContext';
import { keepCurrent, nextIndex } from '@/shellCarousel';
import { ShellView, type ShellViewHandle } from '@/ShellView';
import { tabLabel } from '@/terminalSessions';
import { useTerminalLock } from '@/TerminalLockContext';
import { useColors } from '@/theme';
import { useUnlockPrompt } from '@/UnlockSheet';
import { useVoiceMessage } from '@/useVoiceMessage';
import type { VoiceTarget } from '@/voiceState';

const POLL_MS = 2000;
const BUTTON = 56;
const CLAUDE_ACCENT = '#d97757';
const NOTE_SHOWN_MS = 4000;
const SWIPE_PX = 40;

function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** This server's live shells, one at a time: Prev/Next (or a swipe on the bar) between them, `+` for a new one,
 * `×` to close it, and on the right edge the Claude button: start Claude at a prompt, or talk to it while it is in front. */
export default function ShellsScreen() {
  const colors = useColors();
  const { key: param } = useLocalSearchParams<{ key: string }>();
  const key = keyFromParam(param) ?? '';
  const { selected } = useServers();
  const conn = selected?.conn ?? null;
  const connRef = useRef(conn);
  connRef.current = conn;
  const lock = useTerminalLock();
  const lockRef = useRef(lock);
  lockRef.current = lock;
  const { ask, sheet } = useUnlockPrompt();

  const [flags, setFlags] = useState<TerminalFlags | null>(null);
  const [sessions, setSessions] = useState<AgentSession[] | null>(null);
  const [current, setCurrent] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [note, setNote] = useState<{ text: string; error: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const shell = useRef<ShellViewHandle>(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  // Bumped by every open and close: a list asked for before one would undo it.
  const changes = useRef(0);

  const hostKey = conn ? `${conn.host}:${conn.port}` : '';
  const hostKeyRef = useRef(hostKey);
  hostKeyRef.current = hostKey;
  useEffect(() => {
    setFlags(null);
    setSessions(null);
    setListError(null);
  }, [hostKey]);

  const load = useCallback(async () => {
    const c = connRef.current;
    if (!c) return;
    const started = changes.current;
    try {
      const list = (await listTerminalSessions(c)).filter((s) => !s.exited);
      if (!alive.current || started !== changes.current) return;
      setSessions(list);
      setListError(null);
    } catch (e) {
      if (alive.current) setListError(describeError(e));
    }
  }, []);

  // The config says whether this server has shells at all: read on focus until it answers, then poll the list.
  const flagsKnown = flags !== null;
  const terminalOn = flags?.terminal === true;
  useFocusEffect(useCallback(() => {
    const c = connRef.current;
    if (!c) return;
    if (!flagsKnown) {
      const asked = hostKeyRef.current;
      getConfig(c)
        .then((config) => { if (alive.current && hostKeyRef.current === asked) setFlags(terminalFlagsOf(config)); })
        .catch((e) => { if (alive.current) setListError(describeError(e)); });
      return;
    }
    // Known flags are re-read on each focus (voice can come back); the old ones stay on screen meanwhile.
    const asked = hostKeyRef.current;
    getConfig(c)
      .then((config) => {
        if (!alive.current || hostKeyRef.current !== asked) return;
        const next = terminalFlagsOf(config);
        setFlags((old) => (old && sameFlags(old, next) ? old : next));
      })
      .catch(() => {});
    if (!terminalOn) return;
    return startPolling(() => { void load(); }, POLL_MS, AppState);
  }, [flagsKnown, terminalOn, hostKey, load]));

  // A note (an off button's reason, a voice result) shows for a while.
  useEffect(() => {
    if (!note) return;
    const timer = setTimeout(() => setNote(null), NOTE_SHOWN_MS);
    return () => clearTimeout(timer);
  }, [note]);

  const gate = useCallback(() => {
    const c = connRef.current!;
    return {
      token: () => lockRef.current.state.tokenFor(c),
      forget: () => lockRef.current.state.forget(c),
      ask: () => ask(c.host),
    };
  }, [ask]);

  const openShell = async () => {
    const c = connRef.current;
    if (!c || busy) return;
    setBusy(true);
    try {
      const made = await runGated((unlock) => openTerminalSession(c, unlock), gate());
      if (made && alive.current) {
        changes.current += 1;
        setSessions((prev) => [...(prev ?? []).filter((s) => s.id !== made.id), made]);
        setCurrent(made.id);
      }
    } catch (e) {
      if (alive.current) setNote({ text: describeError(e), error: true });
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const closeShell = (s: AgentSession) => {
    Alert.alert(`Close ${tabLabel(s)}?`, 'Whatever runs in it is ended.', [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Close',
        style: 'destructive',
        onPress: () => {
          const c = connRef.current;
          if (!c) return;
          void runGated((unlock) => closeTerminalSession(c, s.id, unlock), gate())
            .then((done) => {
              if (done === null || !alive.current) return;
              changes.current += 1;
              setSessions((prev) => (prev ?? []).filter((x) => x.id !== s.id));
              return load();
            })
            .catch((e) => { if (alive.current) setNote({ text: describeError(e), error: true }); });
        },
      },
    ]);
  };

  const voiceRef = useRef<ReturnType<typeof useVoiceMessage> | null>(null);
  const voice = useVoiceMessage(useCallback(async (target: VoiceTarget, clip: Blob) => {
    const c = connRef.current;
    if (!c) throw new Error('this repo is no longer connected');
    try {
      return await sendVoiceClip(c, target.session, clip, lockRef.current.state.tokenFor(c));
    } catch (e) {
      // The server ended the token: forget it, so the next try asks.
      if (isApiError(e, 'locked')) lockRef.current.state.forget(c);
      throw e;
    }
  }, []), useCallback(() => {
    // The take stays in review; once unlocked it is sent again, once.
    const c = connRef.current;
    if (!c) return;
    void ask(c.host).then((unlocked) => { if (unlocked) voiceRef.current?.send(); });
  }, [ask]));
  voiceRef.current = voice;

  const ids = useMemo(() => (sessions ?? []).map((s) => s.id), [sessions]);
  const idsRef = useRef(ids);
  idsRef.current = ids;
  const step = useCallback(
    (dir: 1 | -1) => setCurrent((cur) => nextIndex(idsRef.current, keepCurrent(idsRef.current, cur), dir)),
    [],
  );
  // The chosen shell while it is listed; once it closes or ends, the first.
  const currentId = keepCurrent(ids, current);

  // A take is only kept while its controls are on screen: its shell shown, still live, and this tab in front.
  const [focused, setFocused] = useState(false);
  useFocusEffect(useCallback(() => {
    setFocused(true);
    return () => setFocused(false);
  }, []));
  const orphaned = orphanedTake(voice.state, { server: key, current: currentId, live: ids, focused });
  const { abandon } = voice;
  useEffect(() => {
    if (!orphaned) return;
    abandon();
    if (focused) setNote({ text: 'Your recording was discarded', error: false });
  }, [orphaned, focused, abandon]);

  const swipe = useMemo(() => PanResponder.create({
    onMoveShouldSetPanResponder: (_e, g) => Math.abs(g.dx) > 12 && Math.abs(g.dx) > Math.abs(g.dy) * 2,
    onPanResponderRelease: (_e, g) => {
      if (g.dx <= -SWIPE_PX) step(1);
      else if (g.dx >= SWIPE_PX) step(-1);
    },
  }), [step]);

  if (!conn) return null;
  if (flags && !flags.terminal) {
    return (
      <View style={styles.centre}>
        <Text style={{ color: colors.muted, fontSize: 15 }}>This server runs without --terminal</Text>
      </View>
    );
  }
  if (!flags || sessions === null) {
    return (
      <View style={styles.centre}>
        <Text style={{ color: listError ? colors.error : colors.muted }}>{listError ?? 'Loading…'}</Text>
      </View>
    );
  }

  const session = sessions.find((s) => s.id === currentId) ?? null;
  if (!session) {
    return (
      <View style={styles.centre}>
        {listError && <Text style={{ color: colors.error }}>{listError}</Text>}
        {note && <Text style={{ color: note.error ? colors.error : colors.muted }}>{note.text}</Text>}
        <Pressable
          onPress={() => void openShell()}
          disabled={busy}
          accessibilityRole="button"
          style={[styles.openButton, { backgroundColor: colors.pass }, busy && { opacity: 0.5 }]}
        >
          <Text style={{ color: colors.onAccent, fontWeight: '600', fontSize: 16 }}>Open a shell</Text>
        </Pressable>
        {sheet}
      </View>
    );
  }

  const at = ids.indexOf(session.id);
  const last = at === ids.length - 1;
  const button = !flags.voice && claudeButton(session).kind === 'mic'
    ? { kind: 'off' as const, reason: voiceOffReason(flags.voiceStatus, flags.voiceReason) }
    : claudeButton(session);
  const { state } = voice;
  const mine = 'target' in state && state.target?.server === key && state.target.session === session.id;
  const recording = mine && state.kind === 'recording';
  const recordedMs = recording ? state.now - state.startedAt : 0;
  const reviewing = mine && (state.kind === 'review' || state.kind === 'sending');
  const take = reviewing ? state.take : null;
  const sending = reviewing && state.kind === 'sending';
  const sendError = reviewing && state.kind === 'review' ? state.error : null;
  const voiceText = mine && (state.kind === 'done' || state.kind === 'error') ? state.message
    : mine && state.kind === 'asking' ? 'Starting the microphone…'
      : mine && state.kind === 'stopping' ? 'Stopping…' : null;

  const here = { server: key, session: session.id };
  const onClaude = () => {
    switch (claudeAction(button, state, here)) {
      case 'stop':
        voice.stop();
        return;
      case 'explain':
        if (button.kind === 'off') setNote({ text: button.reason, error: false });
        return;
      case 'start':
        shell.current?.type(START_CLAUDE);
        return;
      case 'record':
        if (lock.needsUnlock(conn)) void ask(conn.host).then((ok) => { if (ok) voice.record(here); });
        else voice.record(here);
        return;
      case 'busy':
        return;
    }
  };

  const barButton = (label: string, onPress: () => void, a11y: string, disabled = false) => (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      accessibilityRole="button"
      accessibilityLabel={a11y}
      hitSlop={6}
      style={styles.barButton}
    >
      <Text style={{ color: disabled ? colors.disabled : colors.text, fontSize: 15, fontWeight: '600' }}>{label}</Text>
    </Pressable>
  );

  // A recording for this shell shows as the red stop, whatever the detection says now.
  const off = !recording && button.kind === 'off';
  const red = recording || button.kind === 'mic';
  const claudeLabel = recording ? 'Stop recording'
    : button.kind === 'start' ? 'Start Claude'
      : button.kind === 'mic' ? 'Record a message for Claude'
        : `Claude unavailable: ${button.reason}`;

  return (
    <View style={styles.fill}>
      <View {...swipe.panHandlers} style={[styles.bar, { borderColor: colors.border, backgroundColor: colors.page }]}>
        {barButton('◀ Prev', () => step(-1), 'Previous shell', at <= 0)}
        <Text style={[styles.label, { color: colors.text }]} numberOfLines={1}>{tabLabel(session)}</Text>
        {last
          ? barButton('+', () => void openShell(), 'Open a new shell', busy)
          : barButton('Next ▶', () => step(1), 'Next shell')}
        {barButton('×', () => closeShell(session), 'Close this shell')}
      </View>
      {(note || listError) && (
        <Text accessibilityLiveRegion="polite" style={[styles.note, { color: note && !note.error ? colors.muted : colors.error }]}>
          {note?.text ?? listError}
        </Text>
      )}
      <View style={styles.fill}>
        <ShellView
          key={session.id}
          ref={shell}
          conn={conn}
          session={session.id}
          unlockToken={lock.state.tokenFor(conn)}
          onLocked={() => ask(conn.host)}
          onEnded={() => { void load(); }}
        />
        <View style={styles.edge} pointerEvents="box-none">
          <Pressable
            onPress={onClaude}
            accessibilityRole="button"
            accessibilityLabel={claudeLabel}
            accessibilityState={{ disabled: off }}
            style={({ pressed }) => [styles.claude, {
              backgroundColor: off ? colors.disabled : red ? colors.fail : CLAUDE_ACCENT,
              opacity: off ? 0.6 : pressed ? 0.8 : 1,
            }]}
          >
            {recording ? <View style={styles.stopSquare} />
              : <Text style={styles.claudeText}>{red ? '🎤' : 'C'}</Text>}
          </Pressable>
          {recording && (
            <Text style={[styles.clock, { color: colors.text, backgroundColor: colors.page }]}>
              {clock(recordedMs)}
            </Text>
          )}
        </View>
        {(take || voiceText) && (
          <View style={[styles.review, { backgroundColor: colors.card, borderColor: colors.border }]}>
            {take && (
              <>
                <Text style={{ color: colors.muted }}>Your message · {clock(take.durationMs)}</Text>
                <View style={styles.actions}>
                  <Pressable onPress={voice.replay} disabled={sending} accessibilityRole="button"
                    accessibilityLabel={voice.replaying ? 'Pause' : 'Replay your message'}
                    style={[styles.action, { borderColor: colors.border }]}>
                    <Text style={{ color: colors.text }}>{voice.replaying ? '⏸ Pause' : '▶ Replay'}</Text>
                  </Pressable>
                  <Pressable onPress={voice.discard} disabled={sending} accessibilityRole="button"
                    accessibilityLabel="Discard your message"
                    style={[styles.action, { borderColor: colors.border }]}>
                    <Text style={{ color: sending ? colors.disabled : colors.muted }}>Discard</Text>
                  </Pressable>
                  <Pressable onPress={voice.send} disabled={sending} accessibilityRole="button"
                    accessibilityLabel="Send your message to Claude"
                    style={[styles.action, { backgroundColor: colors.pass, borderColor: colors.pass }]}>
                    <Text style={{ color: colors.onAccent, fontWeight: '600' }}>{sending ? 'Sending…' : 'Send'}</Text>
                  </Pressable>
                </View>
                {sendError && (
                  <Text accessibilityLiveRegion="polite" style={{ color: colors.error }}>{sendError}</Text>
                )}
              </>
            )}
            {voiceText && (
              <Text accessibilityLiveRegion="polite"
                style={{ color: mine && state.kind === 'error' ? colors.error : colors.muted }}>{voiceText}</Text>
            )}
          </View>
        )}
      </View>
      {sheet}
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  centre: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 16, gap: 12 },
  openButton: { minHeight: 48, paddingHorizontal: 24, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
  bar: { flexDirection: 'row', alignItems: 'center', borderBottomWidth: 1, paddingHorizontal: 4, minHeight: 48 },
  barButton: { minHeight: 44, minWidth: 44, paddingHorizontal: 10, alignItems: 'center', justifyContent: 'center' },
  label: { flex: 1, textAlign: 'center', fontSize: 15, fontWeight: '600' },
  note: { paddingHorizontal: 12, paddingVertical: 6, fontSize: 14 },
  edge: { position: 'absolute', right: 10, top: 0, bottom: 56, justifyContent: 'center', alignItems: 'center', gap: 6 },
  claude: { width: BUTTON, height: BUTTON, borderRadius: BUTTON / 2, alignItems: 'center', justifyContent: 'center' },
  claudeText: { color: '#ffffff', fontSize: 24, fontWeight: '700' },
  stopSquare: { width: 20, height: 20, borderRadius: 4, backgroundColor: '#ffffff' },
  clock: { fontSize: 13, fontWeight: '600', paddingHorizontal: 6, borderRadius: 4, overflow: 'hidden' },
  review: { position: 'absolute', left: 10, right: BUTTON + 24, top: 10, borderWidth: 1, borderRadius: 10, padding: 10, gap: 8 },
  actions: { flexDirection: 'row', gap: 8 },
  action: { flex: 1, minHeight: 44, borderWidth: 1, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
});
