import { setAudioModeAsync } from 'expo-audio';
import * as Clipboard from 'expo-clipboard';
import * as Speech from 'expo-speech';
import { useEffect, useReducer, useRef } from 'react';
import { AppState, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { fetchReply } from './api';
import { isRecording, subscribeRecording } from './micState';
import { chunkUtterance, CUE_PAUSE_MS, initialPlayer, isBlock, playerReducer, speakKey, utteranceFor } from './replyPlayer';
import type { TerminalStream } from './terminalStream';
import { useColors } from './theme';
import type { Connection } from './types';

const stopSpeech = () => { Speech.stop().catch(() => {}); };

/** Reads Claude's finished replies aloud for the session on screen, stopping
 * at each code block or table until Continue. Speech never outlives the
 * screen, the foreground or an open microphone. */
export function ReplySheet({ conn, sessionId, stream, speakerOn, bottomOffset = 0, onSpeaking }: {
  conn: Connection; sessionId: string; stream: TerminalStream; speakerOn: boolean;
  /** Height of what must stay tappable below the sheet (the mic row). */
  bottomOffset?: number;
  /** Told when a reply starts and stops being read aloud. */
  onSpeaking?: (on: boolean) => void;
}) {
  const colors = useColors();
  const [state, dispatch] = useReducer(playerReducer, initialPlayer);
  const speaking = state.phase === 'speaking';
  useEffect(() => { onSpeaking?.(speaking); }, [speaking, onSpeaking]);
  const speaker = useRef(speakerOn);
  speaker.current = speakerOn;
  const phase = useRef(state.phase);
  phase.current = state.phase;

  useEffect(() => {
    let alive = true;
    // Runs inside the socket message handler: it must never throw.
    stream.setReplyListener((id) => {
      try {
        fetchReply(conn, sessionId, id)
          .then((reply) => {
            if (!alive) return;
            // Decided when the reply lands, not when the notice came: the
            // mic may have opened or the app gone to the background since.
            const autoplay = speaker.current && !isRecording() && AppState.currentState !== 'background';
            dispatch({ type: 'arrived', reply, autoplay });
          })
          .catch(() => {});
      } catch {
        // A reply that cannot be fetched is simply not read.
      }
    });
    return () => {
      alive = false;
      stream.setReplyListener(null);
    };
  }, [conn, sessionId, stream]);

  // Opening the microphone ends playback: the phone would otherwise record
  // Claude's own spoken reply and send it back as the next prompt.
  // When it closes under a reply that should be speaking, say it again.
  useEffect(() => subscribeRecording((on) => {
    if (on) {
      stopSpeech();
      dispatch({ type: 'micOpened' });
    } else if (phase.current === 'speaking') {
      dispatch({ type: 'resume' });
    }
  }), []);

  // 🔇 silences at once: what is playing becomes the chip and nothing queued
  // starts on its own.
  useEffect(() => {
    if (speakerOn) return;
    stopSpeech();
    dispatch({ type: 'muted' });
  }, [speakerOn]);

  // Speak whatever segment the state machine says is current.
  const seg = state.reply && state.phase === 'speaking' ? state.reply.segments[state.index] : null;
  const key = speakKey(state);
  useEffect(() => {
    if (!seg) return;
    let cancelled = false;
    const timers: ReturnType<typeof setTimeout>[] = [];
    const block = isBlock(seg);
    const done = () => { if (!cancelled) dispatch({ type: 'utteranceDone' }); };
    const say = async () => {
      if (cancelled || isRecording()) return;
      // Only playsInSilentMode: this call resets every field it omits, and
      // the mic's own recording mode must not be touched. Awaited, because
      // leaving the recording mode resets it and speech must not race that.
      await setAudioModeAsync({ playsInSilentMode: true }).catch(() => {});
      if (cancelled || isRecording()) return;
      // Android drops input over its limit without any callback, so a long
      // utterance is spoken as sentence-sized chunks, one after another.
      const chunks = chunkUtterance(utteranceFor(seg), Speech.maxSpeechInputLength || 1500);
      const speakChunk = (i: number) => {
        if (cancelled) return;
        if (i >= chunks.length) {
          if (block) timers.push(setTimeout(done, CUE_PAUSE_MS));
          else done();
          return;
        }
        Speech.speak(chunks[i], { onDone: () => speakChunk(i + 1), onError: done });
      };
      speakChunk(0);
    };
    if (block) timers.push(setTimeout(() => { void say(); }, CUE_PAUSE_MS));
    else void say();
    return () => {
      cancelled = true;
      timers.forEach(clearTimeout);
      stopSpeech();
    };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps -- `key` is the start/restart/end signal

  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => {
      if (s === 'background') {
        stopSpeech();
        dispatch({ type: 'background' });
      }
    });
    return () => {
      sub.remove();
      stopSpeech();
    };
  }, []);

  if (state.phase === 'idle' || !state.reply) return null;
  if (state.phase === 'ready') {
    return (
      <Pressable onPress={() => { if (!isRecording()) dispatch({ type: 'play' }); }} accessibilityRole="button"
        style={[styles.chip, { bottom: bottomOffset + 8, backgroundColor: colors.card, borderColor: colors.border }]}>
        <Text style={{ color: colors.text }}>reply ready ▶</Text>
      </Pressable>
    );
  }
  const current = state.reply.segments[state.index];
  return (
    <View style={[styles.sheet, { bottom: bottomOffset, backgroundColor: colors.page, borderColor: colors.border }]}>
      {isBlock(current) ? (
        <>
          <Text style={[styles.label, { color: colors.muted }]}>{utteranceFor(current)}</Text>
          <ScrollView style={[styles.block, { backgroundColor: colors.card }]}>
            <Text selectable style={[styles.code, { color: colors.text }]}>{current.text}</Text>
          </ScrollView>
          <View style={styles.row}>
            <Pressable onPress={() => Clipboard.setStringAsync(current.text).catch(() => {})} style={styles.button}>
              <Text style={{ color: colors.text }}>Copy</Text>
            </Pressable>
            <Pressable onPress={() => dispatch({ type: 'continue' })} disabled={state.phase !== 'waiting'} style={styles.button}>
              <Text style={{ color: state.phase === 'waiting' ? colors.text : colors.muted }}>Continue</Text>
            </Pressable>
          </View>
        </>
      ) : (
        <Text style={[styles.prose, { color: colors.text }]} numberOfLines={6}>{current.text}</Text>
      )}
      <View style={styles.row}>
        <Pressable onPress={() => dispatch({ type: 'replay' })} style={styles.button}><Text style={{ color: colors.muted }}>Replay</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'skip' })} style={styles.button}><Text style={{ color: colors.muted }}>Skip</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'close' })} style={styles.button}><Text style={{ color: colors.muted }}>Close</Text></Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, maxHeight: '55%', borderTopWidth: 1, padding: 12, gap: 8 },
  chip: { position: 'absolute', right: 12, borderWidth: 1, borderRadius: 16, paddingHorizontal: 14, paddingVertical: 8 },
  label: { fontSize: 13 },
  block: { maxHeight: 220, borderRadius: 6, padding: 8 },
  code: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 12 },
  prose: { fontSize: 15, lineHeight: 21 },
  row: { flexDirection: 'row', gap: 16, justifyContent: 'flex-end' },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
});
