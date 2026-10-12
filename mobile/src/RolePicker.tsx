import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import type { PickerRole, Tier } from './roles';
import { useColors } from './theme';

interface Props {
  roles: PickerRole[];
  pick: string | null;
  count: (pick: string | null) => number;
  onPick: (pick: string | null) => void;
  /** Present only once some listed task is paid. */
  tier?: { pick: Tier | null; count: (tier: Tier | null) => number; onPick: (tier: Tier | null) => void };
}

interface Chip { key: string; label: string; on: boolean; undeclared: boolean; count: number; press: () => void }

export function RolePicker({ roles, pick, count, onPick, tier }: Props) {
  const colors = useColors();
  if (!roles.length && !tier) return null;
  const roleChips: Chip[] = roles.length
    ? [
        { key: 'r*', label: 'All', on: pick === null, undeclared: false, count: count(null), press: () => onPick(null) },
        ...roles.map((r) => ({
          key: `r:${r.name}`, label: r.name, on: pick === r.name, undeclared: r.undeclared,
          count: count(r.name), press: () => onPick(r.name),
        })),
      ]
    : [];
  const tierChips: Chip[] = tier
    ? ([[null, 'All tiers'], ['free', 'Free'], ['paid', 'Paid']] as [Tier | null, string][]).map(([value, label]) => ({
        key: `t:${label}`, label, on: tier.pick === value, undeclared: false,
        count: tier.count(value), press: () => tier.onPick(value),
      }))
    : [];
  const render = (c: Chip) => (
    <Pressable
      key={c.key}
      onPress={c.press}
      accessibilityRole="button"
      accessibilityState={{ selected: c.on }}
      accessibilityHint={c.undeclared ? 'undeclared role' : undefined}
      style={[
        styles.chip,
        { borderColor: c.on ? colors.text : colors.border, backgroundColor: c.on ? colors.card : 'transparent' },
        c.undeclared && styles.undeclared,
      ]}
    >
      <Text style={{ color: colors.text, fontSize: 14 }}>
        {c.label} <Text style={{ color: colors.muted }}>{c.count}</Text>
      </Text>
    </Pressable>
  );
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.bar} contentContainerStyle={styles.row}>
      {roleChips.map(render)}
      {roleChips.length > 0 && tierChips.length > 0 && (
        <View style={[styles.divider, { backgroundColor: colors.border }]} />
      )}
      {tierChips.map(render)}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  bar: { flexGrow: 0 },
  row: { gap: 8, paddingHorizontal: 16, paddingVertical: 10, alignItems: 'center' },
  chip: { borderWidth: 1, borderRadius: 16, paddingHorizontal: 12, paddingVertical: 6 },
  undeclared: { opacity: 0.6 },
  divider: { width: StyleSheet.hairlineWidth, alignSelf: 'stretch', marginHorizontal: 4 },
});
