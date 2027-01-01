import * as Clipboard from 'expo-clipboard';
import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { Linking, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { parseDocument, parseInstructions } from './markdown';
import type { Block, Inline } from './markdown';
import { useColors } from './theme';
import type { Colors } from './theme';

/** Agent-written markdown as React Native elements. See markdown.ts for why
 * no markup from the text ever reaches the screen as markup. `document` is a
 * repo file the owner reads: tables, and headings sized by level. `copy`: a code block has a Copy button. */
export function Markdown({ text, document, copy }: { text: string; document?: boolean; copy?: boolean }) {
  const colors = useColors();
  const blocks = useMemo(() => (document ? parseDocument(text) : parseInstructions(text)), [text, document]);
  return <View style={styles.root}>{blocks.map((b, i) => block(b, i, colors, document, copy))}</View>;
}

/** Heading sizes for a document, h1 to h6. */
const HEADING_SIZE = [26, 21, 18, 16, 15, 14];

function block(b: Block, key: number, colors: Colors, document?: boolean, copy?: boolean): ReactNode {
  switch (b.t) {
    case 'p':
      return (
        <Text key={key} style={[styles.text, { color: colors.text }]} selectable>
          {b.c.map((n, i) => inline(n, i, colors))}
        </Text>
      );
    case 'h':
      return (
        <Text
          key={key}
          style={[
            styles.text, styles.heading, { color: colors.text },
            document && { fontSize: HEADING_SIZE[Math.min(b.level, 6) - 1], lineHeight: HEADING_SIZE[Math.min(b.level, 6) - 1] * 1.3 },
          ]}
          selectable
        >
          {b.c.map((n, i) => inline(n, i, colors))}
        </Text>
      );
    case 'ul':
    case 'ol':
      return (
        <View key={key} style={styles.list}>
          {b.items.map((item, i) => (
            <View key={i} style={styles.item}>
              <Text style={[styles.text, styles.marker, { color: colors.muted }]}>
                {b.t === 'ol' ? `${b.start + i}.` : '•'}
              </Text>
              <View style={styles.itemBody}>{item.map((c, j) => block(c, j, colors, document, copy))}</View>
            </View>
          ))}
        </View>
      );
    case 'quote':
      return (
        <View key={key} style={[styles.quote, { borderColor: colors.border }]}>
          {b.c.map((c, i) => block(c, i, colors, document, copy))}
        </View>
      );
    case 'code':
      return (
        <View key={key} style={[styles.pre, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Text style={[styles.mono, { color: colors.text }]} selectable>{b.v}</Text>
          {copy && (
            <Pressable onPress={() => Clipboard.setStringAsync(b.v).catch(() => {})} accessibilityRole="button" accessibilityLabel="Copy code" style={styles.copy}>
              <Text style={{ color: colors.muted }}>Copy</Text>
            </Pressable>
          )}
        </View>
      );
    case 'hr':
      return <View key={key} style={[styles.hr, { backgroundColor: colors.border }]} />;
    case 'table':
      // Wider than the screen is normal: the table scrolls sideways on its own.
      return (
        <ScrollView key={key} horizontal showsHorizontalScrollIndicator>
          <View style={[styles.table, { borderColor: colors.border }]}>
            {[b.head, ...b.rows].map((row, r) => (
              <View key={r} style={styles.row}>
                {row.map((cell, c) => (
                  <Text
                    key={c}
                    style={[
                      styles.cell, { borderColor: colors.border, color: colors.text },
                      r === 0 && [styles.th, { backgroundColor: colors.card }],
                    ]}
                    selectable
                  >
                    {cell.map((n, i) => inline(n, i, colors))}
                  </Text>
                ))}
              </View>
            ))}
          </View>
        </ScrollView>
      );
  }
}

function inline(n: Inline, key: number, colors: Colors): ReactNode {
  switch (n.t) {
    case 'text':
      return n.v;
    case 'br':
      return '\n';
    case 'code':
      return (
        <Text key={key} style={[styles.mono, { backgroundColor: colors.card }]}>{n.v}</Text>
      );
    case 'strong':
      return <Text key={key} style={styles.strong}>{n.c.map((c, i) => inline(c, i, colors))}</Text>;
    case 'em':
      return <Text key={key} style={styles.em}>{n.c.map((c, i) => inline(c, i, colors))}</Text>;
    case 'span':
      return <Text key={key}>{n.c.map((c, i) => inline(c, i, colors))}</Text>;
    case 'link': {
      const href = n.href;
      return (
        <Text
          key={key}
          style={styles.link}
          accessibilityRole="link"
          onPress={() => { Linking.openURL(href).catch(() => {}); }}
        >
          {n.c.map((c, i) => inline(c, i, colors))}
        </Text>
      );
    }
  }
}

const mono = Platform.select({ ios: 'Menlo', default: 'monospace' });

const styles = StyleSheet.create({
  root: { gap: 8 },
  text: { fontSize: 16, lineHeight: 23 },
  heading: { fontWeight: '600' },
  list: { gap: 4 },
  item: { flexDirection: 'row', gap: 6 },
  marker: { minWidth: 18, fontVariant: ['tabular-nums'] },
  itemBody: { flex: 1, gap: 4 },
  quote: { borderLeftWidth: 3, paddingLeft: 10, gap: 6 },
  pre: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 6, padding: 10 },
  mono: { fontFamily: mono, fontSize: 14 },
  copy: { alignSelf: 'flex-end', minHeight: 44, minWidth: 44, alignItems: 'flex-end', justifyContent: 'center' },
  strong: { fontWeight: '700' },
  em: { fontStyle: 'italic' },
  link: { textDecorationLine: 'underline' },
  table: { borderTopWidth: StyleSheet.hairlineWidth, borderLeftWidth: StyleSheet.hairlineWidth },
  row: { flexDirection: 'row' },
  cell: {
    width: 140, padding: 6, fontSize: 14, lineHeight: 20,
    borderRightWidth: StyleSheet.hairlineWidth, borderBottomWidth: StyleSheet.hairlineWidth,
  },
  th: { fontWeight: '600' },
  hr: { height: StyleSheet.hairlineWidth, marginVertical: 4 },
});
