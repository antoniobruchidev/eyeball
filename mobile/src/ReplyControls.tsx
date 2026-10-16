import * as Clipboard from 'expo-clipboard';
import type { Dispatch } from 'react';
import { Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { isBlock, utteranceFor, type PlayerEvent, type PlayerState } from './replyPlayer';
import { useColors } from './theme';

/** The reply being played: its current segment (a code block or table shown
 * with Copy and Continue), then Replay, Skip and Close. Rendered as siblings
 * inside the caller's container, for a reply that is speaking or waiting. */
export function ReplyControls({ state, dispatch }: { state: PlayerState; dispatch: Dispatch<PlayerEvent> }) {
  const colors = useColors();
  if (!state.reply) return null;
  const current = state.reply.segments[state.index];
  return (
    <>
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
    </>
  );
}

const styles = StyleSheet.create({
  label: { fontSize: 13 },
  block: { maxHeight: 220, borderRadius: 6, padding: 8 },
  code: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 12 },
  prose: { fontSize: 15, lineHeight: 21 },
  row: { flexDirection: 'row', gap: 16, justifyContent: 'flex-end' },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
});
