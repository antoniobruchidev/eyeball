import { StyleSheet, Text, View } from 'react-native';
import { oneLine } from './ask';
import { Button, Card } from './parts';
import { Framed } from './QuestionCard';
import { useColors } from './theme';

/** A notice that Claude asks something which only its terminal can show. */
export function NoticeCard({ title, detail, seen = '', says, button, label, onOpen, dismissLabel, onDismiss }: {
  title: string;
  /** What the notice says. The name of a tool is in it. */
  detail: string;
  /** When its repo last answered. */
  seen?: string;
  /** As a screen reader says it. */
  says: string;
  button: string;
  label?: string;
  onOpen: () => void;
  dismissLabel?: string;
  /** Takes the notice away. It answers nothing. */
  onDismiss: () => void;
}) {
  const colors = useColors();
  return (
    <Card>
      <View accessible accessibilityLabel={says} style={styles.words}>
        <Text style={[styles.title, { color: colors.text }]}>{title}</Text>
        <Framed name="notice" text={oneLine(detail, 300).text} lines={4} />
        {seen !== '' && <Text style={[styles.detail, { color: colors.muted }]}>{seen}</Text>}
      </View>
      <View style={styles.ways}>
        <Button title={button} tone="go" label={label} onPress={onOpen} />
        <Button title="Dismiss" label={dismissLabel} onPress={onDismiss} />
      </View>
    </Card>
  );
}

const styles = StyleSheet.create({
  words: { gap: 6 },
  ways: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
  title: { fontSize: 16, fontWeight: '600' },
  detail: { fontSize: 15 },
});
