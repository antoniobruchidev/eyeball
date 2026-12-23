import { StyleSheet, View, type ViewStyle } from 'react-native';

export type IconName = 'list' | 'repos' | 'add' | 'more' | 'mic' | 'play' | 'pause' | 'check';

/** One stroke or shape on a field of 24 by 24. */
type Part = ViewStyle & { left: number; top: number; width: number; height: number };

const W = 2;
const bar = (left: number, top: number, width: number): Part => ({ left, top, width, height: W, borderRadius: 1 });
const tile = (left: number, top: number): Part => ({ left, top, width: 7, height: 7, borderWidth: W, borderRadius: 1.5 });
const dot = (left: number): Part => ({ left, top: 10, width: 4, height: 4, borderRadius: 2 });

const PARTS: Record<IconName, Part[]> = {
  list: [bar(4, 6, 16), bar(4, 11, 16), bar(4, 16, 10)],
  repos: [tile(4, 4), tile(13, 4), tile(4, 13), tile(13, 13)],
  add: [bar(4, 11, 16), { ...bar(4, 11, 16), transform: [{ rotate: '90deg' }] }],
  more: [dot(3), dot(10), dot(17)],
  mic: [
    { left: 8.5, top: 2, width: 7, height: 12, borderRadius: 3.5, backgroundColor: 'fill' },
    { left: 5, top: 8, width: 14, height: 10, borderWidth: W, borderTopWidth: 0, borderBottomLeftRadius: 7, borderBottomRightRadius: 7 },
    { left: 11, top: 18, width: W, height: 4 },
  ],
  play: [{ left: 7, top: 4, width: 0, height: 0, borderTopWidth: 8, borderBottomWidth: 8, borderLeftWidth: 13, borderTopColor: 'transparent', borderBottomColor: 'transparent' }],
  pause: [{ left: 6, top: 4, width: 4, height: 16, borderRadius: 1 }, { left: 14, top: 4, width: 4, height: 16, borderRadius: 1 }],
  check: [{ left: 5, top: 5, width: 15, height: 8, borderLeftWidth: W, borderBottomWidth: W, transform: [{ rotate: '-45deg' }] }],
};

/** A small drawing made of plain views, so that it needs no native module and looks the same on every phone. It says
 * nothing to a screen reader: the button around it has the words. */
export function Icon({ name, color, size = 24 }: { name: IconName; color: string; size?: number }) {
  return (
    <View
      style={{ width: size, height: size }}
      pointerEvents="none"
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants"
      aria-hidden
    >
      <View style={[styles.field, { transform: [{ scale: size / 24 }] }]}>
        {PARTS[name].map((part, i) => {
          const outlined = part.borderWidth !== undefined || part.borderTopWidth !== undefined || part.borderLeftWidth !== undefined;
          return (
            <View key={i} style={[styles.part, outlined && part.backgroundColor !== 'fill' ? { borderColor: color } : { backgroundColor: color }, part.backgroundColor === 'fill' ? { ...part, backgroundColor: color } : part]} />
          );
        })}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  field: { width: 24, height: 24, transformOrigin: 'top left' },
  part: { position: 'absolute' },
});
