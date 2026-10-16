import { useCallback, useEffect, useRef } from 'react';
import { AppState, Pressable, StyleSheet, Text, View } from 'react-native';
import { dismissInboxItem, fetchReply } from './api';
import { isRecording } from './micState';
import { ReplyControls } from './ReplyControls';
import type { TerminalStream } from './terminalStream';
import { useColors } from './theme';
import type { Connection } from './types';
import { useReplyPlayer } from './useReplyPlayer';

/** Reads Claude's finished replies aloud for the session on screen, stopping
 * at each code block or table until Continue. Speech never outlives the
 * screen, the foreground or an open microphone (see `useReplyPlayer`). */
export function ReplySheet({ conn, sessionId, stream, speakerOn, bottomOffset = 0, onSpeaking }: {
  conn: Connection; sessionId: string; stream: TerminalStream; speakerOn: boolean;
  /** Height of what must stay tappable below the sheet (the mic row). */
  bottomOffset?: number;
  /** Told when a reply starts and stops being read aloud. */
  onSpeaking?: (on: boolean) => void;
}) {
  const colors = useColors();
  // A reply heard to its end has been caught up on: its inbox item (same id) goes.
  const heard = useCallback((id: string) => { dismissInboxItem(conn, id).catch(() => {}); }, [conn]);
  const { state, dispatch } = useReplyPlayer(speakerOn, heard);
  const speaking = state.phase === 'speaking';
  useEffect(() => { onSpeaking?.(speaking); }, [speaking, onSpeaking]);
  const speaker = useRef(speakerOn);
  speaker.current = speakerOn;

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

  if (state.phase === 'idle' || !state.reply) return null;
  if (state.phase === 'ready') {
    return (
      <Pressable onPress={() => { if (!isRecording()) dispatch({ type: 'play' }); }} accessibilityRole="button"
        style={[styles.chip, { bottom: bottomOffset + 8, backgroundColor: colors.card, borderColor: colors.border }]}>
        <Text style={{ color: colors.text }}>reply ready ▶</Text>
      </Pressable>
    );
  }
  return (
    <View style={[styles.sheet, { bottom: bottomOffset, backgroundColor: colors.page, borderColor: colors.border }]}>
      <ReplyControls state={state} dispatch={dispatch} />
    </View>
  );
}

const styles = StyleSheet.create({
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, maxHeight: '55%', borderTopWidth: 1, padding: 12, gap: 8 },
  chip: { position: 'absolute', right: 12, borderWidth: 1, borderRadius: 16, paddingHorizontal: 14, paddingVertical: 8 },
});
