import type { ReactElement } from 'react';
import { FlatList, Platform, ScrollView, StyleSheet, Text, useWindowDimensions, View } from 'react-native';
import type { TextStyle } from 'react-native';
import type { Token } from './highlight';
import { FILE_COLORS, useColors } from './theme';

/** The highlighter's class names, as the web dashboard colours them (fv-code in styles.css). */
function styleOf(cls: string | null, muted: string): TextStyle | undefined {
  if (!cls) return undefined;
  const has = (...names: string[]) => names.some((n) => cls.split(' ').includes(`hljs-${n}`));
  if (has('comment')) return { color: muted, fontStyle: 'italic' };
  if (has('keyword', 'built_in', 'literal')) return { color: FILE_COLORS.config };
  if (has('string', 'regexp')) return { color: FILE_COLORS.markdown };
  if (has('number', 'attr')) return { color: FILE_COLORS.js };
  if (has('title', 'name', 'tag')) return { color: FILE_COLORS.python };
  return undefined;
}

/** Highlighted source with line numbers. Lines are virtualized (a file can be a megabyte), and do not
 * wrap: the list sits in a horizontal scroller, so the code scrolls sideways as in an editor. */
export function CodeView({ lines, footer }: { lines: Token[][]; footer?: ReactElement | null }) {
  const colors = useColors();
  const { width } = useWindowDimensions();
  // Wide enough for the largest number, so the code column lines up.
  const gutter = String(lines.length).length;
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator style={styles.fill}>
      <FlatList
        style={{ minWidth: width }}
        data={lines}
        keyExtractor={(_, i) => String(i)}
        initialNumToRender={40}
        windowSize={7}
        maxToRenderPerBatch={40}
        ListHeaderComponent={<View style={styles.pad} />}
        ListFooterComponent={footer ?? <View style={styles.pad} />}
        renderItem={({ item: tokens, index }) => (
          <View style={styles.line}>
            <Text style={[styles.no, { color: colors.muted, width: gutter * 9 + 14 }]}>{index + 1}</Text>
            <Text style={[styles.text, { color: colors.text }]} selectable>
              {tokens.length === 0
                ? ' '
                : tokens.map((t, j) => <Text key={j} style={styleOf(t.cls, colors.muted)}>{t.text}</Text>)}
            </Text>
          </View>
        )}
      />
    </ScrollView>
  );
}

const mono = Platform.select({ ios: 'Menlo', default: 'monospace' });

const styles = StyleSheet.create({
  fill: { flex: 1 },
  pad: { height: 8 },
  line: { flexDirection: 'row' },
  no: { fontFamily: mono, fontSize: 12, lineHeight: 19, textAlign: 'right', paddingRight: 10 },
  text: { fontFamily: mono, fontSize: 12, lineHeight: 19, paddingRight: 16 },
});
