import { Pressable, ScrollView, StyleSheet, Text } from 'react-native';
import { routeChips } from './groups';
import { useColors } from './theme';
import type { Task } from './types';

interface Props {
  /** Every live check, unfiltered, so a chip never vanishes by being on. */
  tasks: Task[];
  on: Set<string>;
  onChange: (next: Set<string>) => void;
}

/** One chip per route plus Previews; tapping narrows every group to those
 * routes (several are ORed), tapping again turns it off, `All` clears.
 * Hidden while there is nothing to choose between. */
export function RouteChips({ tasks, on, onChange }: Props) {
  const colors = useColors();
  const chips = routeChips(tasks);
  if (chips.length < 2) return null;
  const toggle = (key: string) => {
    const next = new Set(on);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    onChange(next);
  };
  const render = (key: string, label: string, isOn: boolean, press: () => void, pending?: number) => (
    <Pressable
      key={key}
      onPress={press}
      accessibilityRole="button"
      accessibilityState={{ selected: isOn }}
      style={[
        styles.chip,
        { borderColor: isOn ? colors.text : colors.border, backgroundColor: isOn ? colors.card : 'transparent' },
      ]}
    >
      <Text style={{ color: colors.text, fontSize: 14 }}>
        {label}
        {pending ? <Text style={{ color: colors.muted }}> {pending}</Text> : null}
      </Text>
    </Pressable>
  );
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.bar} contentContainerStyle={styles.row}>
      {render('all', 'All', on.size === 0, () => onChange(new Set()))}
      {chips.map((c) => render(c.key, c.label, on.has(c.key), () => toggle(c.key), c.pending))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  bar: { flexGrow: 0 },
  row: { gap: 8, paddingHorizontal: 16, paddingVertical: 10, alignItems: 'center' },
  chip: { borderWidth: 1, borderRadius: 16, paddingHorizontal: 12, paddingVertical: 6 },
});
