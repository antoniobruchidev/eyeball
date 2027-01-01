import { Pressable, StyleSheet, Text, View } from 'react-native';
import { isChatId } from './agentChats';
import type { InboxItem } from './api';
import { ageOf, kindLabel } from './inbox';
import { Markdown } from './Markdown';
import { Button } from './parts';
import { useColors } from './theme';

/** One thing Claude left: a question opens its terminal or chat, a file the file, a reply is read aloud. `onRead` shows all of a
 * reply, which then comes as `whole`. */
export function InboxItemCard({ item, playing, onOpen, onDismiss, onRead, whole }: {
  item: InboxItem; playing: boolean; onOpen: () => void; onDismiss: () => void; onRead?: () => void; whole?: string;
}) {
  const colors = useColors();
  const question = item.kind === 'permission';
  const text = (question ? item.message : item.kind === 'file' ? item.reason || item.path : null) || item.first_line || '(empty)';
  return (
    <View style={[styles.card, { borderColor: playing ? colors.text : colors.border, backgroundColor: colors.card }]}>
      <Pressable onPress={onOpen} accessibilityRole="button" style={styles.body}
        accessibilityHint={question ? (isChatId(item.session_id) ? 'Opens the chat' : 'Opens the terminal') : item.kind === 'file' ? 'Opens the file' : 'Reads the reply aloud'}>
        <Text style={[styles.meta, { color: question ? colors.error : colors.muted }]}>{`${kindLabel(item)}, ${ageOf(item.created_at, Date.now())}`}</Text>
        {whole === undefined && <Text style={[styles.text, { color: colors.text }]} numberOfLines={question ? 6 : 3}>{text}</Text>}
      </Pressable>
      {whole !== undefined && <Markdown text={whole} document />}
      <View style={styles.buttons}>
        {onRead && whole === undefined && <Button title="Read" onPress={onRead} />}
        <Button title={item.kind === 'reply' ? 'Listen' : 'Open'} tone={question ? 'go' : 'plain'} onPress={onOpen} />
        <Button title="Dismiss" onPress={onDismiss} />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: { borderWidth: 1, borderRadius: 14, padding: 14, gap: 10 },
  body: { gap: 4 },
  meta: { fontSize: 13 },
  text: { fontSize: 16, lineHeight: 22 },
  buttons: { flexDirection: 'row', flexWrap: 'wrap', gap: 10 },
});
