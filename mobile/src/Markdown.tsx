import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { Linking, Platform, StyleSheet, Text, View } from 'react-native';
import { parseInstructions } from './markdown';
import type { Block, Inline } from './markdown';
import { useColors } from './theme';
import type { Colors } from './theme';

/** Agent-written markdown as React Native elements. See markdown.ts for why
 * no markup from the text ever reaches the screen as markup. */
export function Markdown({ text }: { text: string }) {
  const colors = useColors();
  const blocks = useMemo(() => parseInstructions(text), [text]);
  return <View style={styles.root}>{blocks.map((b, i) => block(b, i, colors))}</View>;
}

function block(b: Block, key: number, colors: Colors): ReactNode {
  switch (b.t) {
    case 'p':
      return (
        <Text key={key} style={[styles.text, { color: colors.text }]} selectable>
          {b.c.map((n, i) => inline(n, i, colors))}
        </Text>
      );
    case 'h':
      return (
        <Text key={key} style={[styles.text, styles.heading, { color: colors.text }]} selectable>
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
              <View style={styles.itemBody}>{item.map((c, j) => block(c, j, colors))}</View>
            </View>
          ))}
        </View>
      );
    case 'quote':
      return (
        <View key={key} style={[styles.quote, { borderColor: colors.border }]}>
          {b.c.map((c, i) => block(c, i, colors))}
        </View>
      );
    case 'code':
      return (
        <View key={key} style={[styles.pre, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Text style={[styles.mono, { color: colors.text }]} selectable>{b.v}</Text>
        </View>
      );
    case 'hr':
      return <View key={key} style={[styles.hr, { backgroundColor: colors.border }]} />;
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
  strong: { fontWeight: '700' },
  em: { fontStyle: 'italic' },
  link: { textDecorationLine: 'underline' },
  hr: { height: StyleSheet.hairlineWidth, marginVertical: 4 },
});
