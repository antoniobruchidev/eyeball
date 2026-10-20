import { StyleSheet, View } from 'react-native';
import { dotKey } from './files';
import { FILE_COLORS } from './theme';
import type { FileCategory } from './types';

/** A file's type as a coloured dot, or a ring when it is a test. */
export function FileDot({ category, test }: { category: FileCategory; test?: boolean }) {
  const c = FILE_COLORS[dotKey(category)];
  return (
    <View
      accessibilityElementsHidden
      importantForAccessibility="no"
      style={[styles.dot, test ? { borderColor: c, borderWidth: 2 } : { backgroundColor: c }]}
    />
  );
}

const styles = StyleSheet.create({ dot: { width: 10, height: 10, borderRadius: 5 } });
