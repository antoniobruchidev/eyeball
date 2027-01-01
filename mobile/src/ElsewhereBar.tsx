import { router } from 'expo-router';
import { StyleSheet, View } from 'react-native';
import { isChatId } from './agentChats';
import { Button } from './parts';
import type { OpenRepo } from './RepoScreen';
import { repoHref } from './serverRoutes';

/** On the page of one chat, opened by itself: the way to what waits in the repo's other ones. */
export function ElsewhereBar({ repo: { key, status }, session }: { repo: OpenRepo; session: string }) {
  const elsewhere = status.items.filter((i) => i.session_id !== session);
  if (elsewhere.length === 0) return null;
  const others = elsewhere.some((i) => isChatId(i.session_id)) ? 'chats and terminals' : 'terminals';
  return (
    <View style={styles.bar}>
      <Button title={`${elsewhere.length} more from other ${others}`} onPress={() => router.push(repoHref(key, 'claude', { all: '1' }) as never)} />
    </View>
  );
}

const styles = StyleSheet.create({ bar: { paddingHorizontal: 16, paddingTop: 8 } });
