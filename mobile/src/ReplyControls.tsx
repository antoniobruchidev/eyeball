import * as Clipboard from 'expo-clipboard';
import type { Dispatch } from 'react';
import { Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import type { ReplySegment } from './api';
import { isBlock, utteranceFor, type PlayerEvent, type PlayerState } from './replyPlayer';
import { parseTable } from './table';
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
            {/* Sideways scroll: code keeps its lines and a table its columns instead of wrapping. */}
            <ScrollView horizontal>
              <BlockBody segment={current} />
            </ScrollView>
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
        // Whole, never cut: a long passage scrolls inside the player instead.
        <ScrollView style={styles.proseBox}>
          <Text selectable style={[styles.prose, { color: colors.text }]}>{current.text}</Text>
        </ScrollView>
      )}
      <View style={styles.row}>
        <Pressable onPress={() => dispatch({ type: 'replay' })} style={styles.button}><Text style={{ color: colors.muted }}>Replay</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'skip' })} style={styles.button}><Text style={{ color: colors.muted }}>Skip</Text></Pressable>
        <Pressable onPress={() => dispatch({ type: 'close' })} style={styles.button}><Text style={{ color: colors.muted }}>Close</Text></Pressable>
      </View>
    </>
  );
}

/** A code block as monospace lines; a table as a grid, or its raw text when it does not parse. */
function BlockBody({ segment }: { segment: ReplySegment }) {
  const colors = useColors();
  const table = segment.kind === 'table' ? parseTable(segment.text) : null;
  if (!table) {
    return <Text selectable style={[styles.code, { color: colors.text }]}>{segment.text}</Text>;
  }
  // Column by column, so every cell in a column shares its widest cell's width.
  return (
    <View style={styles.table}>
      {table.header.map((head, col) => (
        <View key={col} style={[styles.column, col > 0 && { borderLeftWidth: StyleSheet.hairlineWidth, borderColor: colors.border }]}>
          <Text style={[styles.cell, styles.head, { color: colors.text, textAlign: table.align[col], borderColor: colors.border }]}>{head}</Text>
          {table.rows.map((row, r) => (
            <Text key={r} selectable style={[styles.cell, { color: colors.text, textAlign: table.align[col] }]}>{row[col]}</Text>
          ))}
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  table: { flexDirection: 'row' },
  column: { flexDirection: 'column' },
  cell: { fontSize: 13, lineHeight: 18, paddingHorizontal: 8, paddingVertical: 4 },
  head: { fontWeight: '600', borderBottomWidth: StyleSheet.hairlineWidth },
  label: { fontSize: 13 },
  block: { maxHeight: 220, borderRadius: 6, padding: 8 },
  code: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 12 },
  proseBox: { flexShrink: 1 },
  prose: { fontSize: 15, lineHeight: 21 },
  row: { flexDirection: 'row', gap: 16, justifyContent: 'flex-end' },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
});
