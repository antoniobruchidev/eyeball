import type { ReactNode } from 'react';
import { ActivityIndicator, Platform, Pressable, StyleSheet, Text, View } from 'react-native';
import { Icon } from './Icon';
import type { Dot } from './repoStatus';
import { useColors } from './theme';

/** The pieces the lists and pages are made of: on phones and tablets, light and dark, the same ones. */

export function Heading({ children }: { children: string }) {
  const colors = useColors();
  return <Text accessibilityRole="header" style={[styles.heading, { color: colors.muted }]}>{children}</Text>;
}

/** How many wait. A row says it in words too, so a screen reader is not told twice. */
export function Count({ n, fixed = false }: { n: number; fixed?: boolean }) {
  const colors = useColors();
  if (n === 0) return null;
  return (
    <Text aria-hidden accessibilityElementsHidden importantForAccessibility="no" maxFontSizeMultiplier={fixed ? 1 : 1.4}
      style={[styles.count, { backgroundColor: colors.fail, color: colors.onAccent }]}>
      {n}
    </Text>
  );
}

interface RowProps {
  title: string;
  detail?: string | null;
  /** Without it the row is only read. */
  onPress?: () => void;
  /** Goes before the text. */
  left?: ReactNode;
  count?: number;
  /** The detail is something gone wrong. */
  trouble?: boolean;
  /** Its page is the open one, beside the list. */
  open?: boolean;
  /** What a screen reader says, if not title and detail. */
  label?: string;
}

export function Row({ title, detail, onPress, left, count = 0, trouble, open, label }: RowProps) {
  const colors = useColors();
  const says = label ?? [title, detail].filter(Boolean).join(', ');
  const inner = (
    <>
      {left}
      <View style={styles.text}>
        <Text style={[styles.title, { color: onPress ? colors.text : colors.muted }]}>{title}</Text>
        {detail ? <Text style={[styles.detail, { color: trouble ? colors.error : colors.muted }]} numberOfLines={3}>{detail}</Text> : null}
      </View>
      <Count n={count} />
    </>
  );
  const style = [styles.row, { borderColor: colors.border }];
  if (!onPress) return <View accessible accessibilityLabel={says} style={style}>{inner}</View>;
  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityLabel={says} accessibilityState={{ selected: open === true }}
      style={({ pressed }) => [...style, (pressed || open) && { backgroundColor: colors.card }]}>
      {inner}
    </Pressable>
  );
}

export function Card({ children }: { children: ReactNode }) {
  const colors = useColors();
  return <View style={[styles.card, { backgroundColor: colors.card }]}>{children}</View>;
}

/** `go`: the way on. `no`: something ends or goes. `busy` shows that it is under way. */
export function Button({ title, onPress, onPressIn, tone = 'plain', disabled = false, busy = false, label, wide = false }: {
  title: string; onPress: () => void; onPressIn?: () => void; tone?: 'plain' | 'go' | 'no'; disabled?: boolean; busy?: boolean; label?: string; wide?: boolean;
}) {
  const colors = useColors();
  const bg = tone === 'go' ? colors.pass : tone === 'no' ? colors.fail : colors.page;
  const fg = tone === 'plain' ? colors.text : colors.onAccent;
  const still = disabled || busy;
  return (
    <Pressable onPress={onPress} onPressIn={onPressIn} disabled={still} accessibilityRole="button" accessibilityLabel={label ?? title} accessibilityState={{ disabled: still, busy }}
      style={({ pressed }) => [styles.button, wide && styles.wide, { backgroundColor: bg, borderColor: tone === 'plain' ? colors.border : bg },
        (still || pressed) && { opacity: 0.55 }]}>
      {busy && <ActivityIndicator size="small" color={fg} />}
      <Text style={[styles.buttonText, { color: fg }]}>{title}</Text>
    </Pressable>
  );
}

const DOT_COLOR = { on: 'pass', starting: 'wait', failed: 'fail', away: 'muted', off: 'disabled' } as const;

/** The state beside a repo's name. The line under the name says it in words; the shape differs too, not only the colour. */
export function StateDot({ kind }: { kind: Dot }) {
  const color = useColors()[DOT_COLOR[kind]];
  const ring = kind === 'off' || kind === 'away' || kind === 'starting';
  return <View aria-hidden style={[styles.dot, ring ? { borderWidth: 2, borderColor: color } : { backgroundColor: color }, kind === 'failed' && styles.square]} />;
}

/** The last lines of a log, to read and copy. */
export function LogEnd({ text }: { text: string }) {
  const colors = useColors();
  return (
    <View style={[styles.log, { borderColor: colors.border, backgroundColor: colors.card }]}>
      <Text selectable style={[styles.logText, { color: colors.text }]}>{text}</Text>
    </View>
  );
}

/** A square button that is only an icon. */
export function IconButton({ name, label, onPress, disabled = false }: { name: Parameters<typeof Icon>[0]['name']; label: string; onPress: () => void; disabled?: boolean }) {
  const colors = useColors();
  return (
    <Pressable onPress={onPress} disabled={disabled} accessibilityRole="button" accessibilityLabel={label} accessibilityState={{ disabled }}
      style={({ pressed }) => [styles.iconButton, (pressed || disabled) && { opacity: 0.5 }]}>
      <Icon name={name} color={colors.text} size={22} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  heading: { fontSize: 14, fontWeight: '600', marginTop: 20, marginBottom: 4 },
  row: {
    flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 60, paddingVertical: 12,
    marginHorizontal: -8, paddingHorizontal: 8, borderBottomWidth: StyleSheet.hairlineWidth,
  },
  text: { flex: 1, minWidth: 0, gap: 1 },
  title: { fontSize: 16, fontWeight: '600' },
  detail: { fontSize: 14 },
  count: {
    fontSize: 13, fontWeight: '700', minWidth: 22, textAlign: 'center', borderRadius: 11, paddingHorizontal: 6, paddingVertical: 2,
    overflow: 'hidden', fontVariant: ['tabular-nums'],
  },
  dot: { width: 11, height: 11, borderRadius: 6 },
  square: { borderRadius: 2 },
  card: { borderRadius: 14, padding: 14, marginVertical: 8, gap: 10 },
  button: {
    minHeight: 44, borderRadius: 10, borderWidth: 1, paddingHorizontal: 16, paddingVertical: 8, flexDirection: 'row', gap: 8,
    alignItems: 'center', justifyContent: 'center',
  },
  wide: { flex: 1 },
  buttonText: { fontSize: 16, fontWeight: '600', textAlign: 'center' },
  log: { borderWidth: 1, borderRadius: 10, padding: 12, marginVertical: 8 },
  logText: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 12, lineHeight: 18 },
  iconButton: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
});
