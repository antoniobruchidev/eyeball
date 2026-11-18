import { Pressable, StyleSheet, Text, View } from 'react-native';
import type { KeyName } from './shellBridge';
import { useColors } from './theme';

const KEYS: { name: KeyName | 'ctrl'; label: string; a11y: string }[] = [
  { name: 'esc', label: 'Esc', a11y: 'Escape' },
  { name: 'tab', label: 'Tab', a11y: 'Tab' },
  { name: 'ctrl', label: 'Ctrl', a11y: 'Control' },
  { name: 'left', label: '←', a11y: 'Left arrow' },
  { name: 'down', label: '↓', a11y: 'Down arrow' },
  { name: 'up', label: '↑', a11y: 'Up arrow' },
  { name: 'right', label: '→', a11y: 'Right arrow' },
];

/** The keys a phone keyboard lacks, in one row above it. Ctrl is a highlighted one-shot for the next key typed. */
export function KeyBar({ ctrlOn, onKey, onCtrl }: { ctrlOn: boolean; onKey: (name: KeyName) => void; onCtrl: () => void }) {
  const colors = useColors();
  return (
    <View style={[styles.bar, { backgroundColor: colors.card, borderColor: colors.border }]}>
      {KEYS.map((k) => {
        const active = k.name === 'ctrl' && ctrlOn;
        return (
          <Pressable
            key={k.name}
            onPress={() => (k.name === 'ctrl' ? onCtrl() : onKey(k.name))}
            accessibilityRole="button"
            accessibilityLabel={k.a11y}
            accessibilityState={k.name === 'ctrl' ? { selected: ctrlOn } : undefined}
            style={({ pressed }) => [
              styles.key,
              { borderColor: colors.border, backgroundColor: active ? colors.pass : colors.page },
              pressed && { opacity: 0.6 },
            ]}
          >
            <Text style={[styles.label, { color: active ? colors.onAccent : colors.text }]}>{k.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  bar: { flexDirection: 'row', gap: 4, paddingHorizontal: 4, paddingVertical: 4, borderTopWidth: 1 },
  key: { flex: 1, minHeight: 44, borderWidth: 1, borderRadius: 6, alignItems: 'center', justifyContent: 'center' },
  label: { fontSize: 15, fontWeight: '600' },
});
