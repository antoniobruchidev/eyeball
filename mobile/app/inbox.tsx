import { router, useLocalSearchParams } from 'expo-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppState, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { dismissInboxItem, getInboxItem, listInbox, type InboxItem, type Reply } from '@/api';
import { ageOf, groupInbox } from '@/inbox';
import { isRecording } from '@/micState';
import { startPolling } from '@/polling';
import { isBlock, utteranceFor } from '@/replyPlayer';
import { serverKey, type Server } from '@/servers';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';
import { useReplyPlayer } from '@/useReplyPlayer';

const POLL_MS = 5000;

/** Everything Claude left while the owner was away, one section per repo:
 * a reply plays when tapped, a permission prompt opens its terminal session.
 * Nothing plays by itself. */
export default function InboxScreen() {
  const colors = useColors();
  const { server: focus } = useLocalSearchParams<{ server?: string }>();
  const { servers, roles, select } = useServers();
  const owners = useMemo(() => servers.filter((s) => s.id !== null && roles[s.id] === 'owner'), [servers, roles]);
  const ownersRef = useRef(owners);
  ownersRef.current = owners;
  // Each owner server's items by id; a server that did not answer is absent.
  const [byId, setById] = useState<Record<string, InboxItem[]>>({});
  const [loaded, setLoaded] = useState(false);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);

  const load = useCallback(async () => {
    const answers = await Promise.all(ownersRef.current.map(async (s) => {
      try {
        return [s.id!, await listInbox(s.conn)] as const;
      } catch {
        return null;
      }
    }));
    if (!alive.current) return;
    setById(Object.fromEntries(answers.filter((a) => a !== null)));
    setLoaded(true);
  }, []);

  const ownerIds = owners.map((s) => s.id).join(' ');
  useEffect(() => startPolling(() => { void load(); }, POLL_MS, AppState), [ownerIds, load]);

  const groups = groupInbox(owners.filter((s) => byId[s.id!]).map((s) => ({ server: s, items: byId[s.id!] })));

  // Which server each reply on the player came from, to dismiss it there.
  const playedFrom = useRef(new Map<string, Server>());
  const dismiss = useCallback((server: Server, id: string) => {
    dismissInboxItem(server.conn, id).catch(() => {}).then(() => load());
  }, [load]);
  const heard = useCallback((id: string) => {
    const server = playedFrom.current.get(id);
    if (server) dismiss(server, id);
  }, [dismiss]);
  // Tapping is the only way anything plays here, so the speaker pref does not apply.
  const { state, dispatch } = useReplyPlayer(true, heard);

  const play = (server: Server, item: InboxItem) => {
    if (AppState.currentState !== 'active') return;
    getInboxItem(server.conn, item.id)
      .then((detail) => {
        if (!alive.current) return;
        const reply: Reply = { id: detail.id, created_at: detail.created_at, markdown: detail.markdown ?? '', segments: detail.segments ?? [] };
        playedFrom.current.set(reply.id, server);
        // Decided when the reply lands: the mic may have opened or the app gone to the background since the tap.
        const autoplay = !isRecording() && AppState.currentState === 'active';
        // A tap plays now: whatever was playing gives way.
        dispatch({ type: 'close' });
        dispatch({ type: 'arrived', reply, autoplay });
      })
      .catch(() => {});
  };

  const openSession = (server: Server, item: InboxItem) => {
    select(serverKey(server));
    router.push({ pathname: '/terminal', params: { session: item.session_id } });
  };

  const remove = (server: Server, item: InboxItem) => {
    if (state.reply?.id === item.id) dispatch({ type: 'close' });
    setById((prev) => ({ ...prev, [server.id!]: (prev[server.id!] ?? []).filter((i) => i.id !== item.id) }));
    dismiss(server, item.id);
  };

  // A buzz names its repo: bring that section into view once it is laid out.
  const scroll = useRef<ScrollView>(null);
  const scrolled = useRef(false);
  const onGroupLayout = (server: Server, y: number) => {
    if (scrolled.current || !focus || server.id !== focus) return;
    scrolled.current = true;
    scroll.current?.scrollTo({ y, animated: false });
  };

  const now = Date.now();
  return (
    <View style={{ flex: 1 }}>
      <ScrollView ref={scroll} contentContainerStyle={styles.list}>
        {loaded && groups.length === 0 && (
          <Text style={[styles.empty, { color: colors.muted }]}>Nothing to catch up on.</Text>
        )}
        {groups.map(({ server, items }) => (
          <View key={server.id!} onLayout={(e) => onGroupLayout(server, e.nativeEvent.layout.y)} style={styles.group}>
            <Text style={[styles.heading, { color: colors.text }]}>{server.project ?? server.conn.host}</Text>
            {items.map((item) => {
              const permission = item.kind === 'permission';
              const playing = state.reply?.id === item.id;
              return (
                <View key={item.id} style={[styles.item, { borderColor: playing ? colors.text : colors.border, backgroundColor: colors.card }]}>
                  <Pressable
                    style={styles.itemBody}
                    onPress={() => (permission ? openSession(server, item) : play(server, item))}
                    accessibilityRole="button"
                    accessibilityHint={permission ? 'Opens the terminal session' : 'Reads the reply aloud'}
                  >
                    <Text style={[styles.meta, { color: permission ? colors.fail : colors.muted }]}>
                      {permission ? 'needs permission' : 'reply'} · {ageOf(item.created_at, now)}
                    </Text>
                    <Text style={{ color: colors.text, fontSize: 15 }} numberOfLines={2}>
                      {(permission ? item.message : item.first_line) || item.first_line || '(empty)'}
                    </Text>
                  </Pressable>
                  <Pressable onPress={() => remove(server, item)} accessibilityRole="button" accessibilityLabel="Dismiss" style={styles.button}>
                    <Text style={{ color: colors.muted }}>Dismiss</Text>
                  </Pressable>
                </View>
              );
            })}
          </View>
        ))}
      </ScrollView>
      {state.reply && state.phase !== 'idle' && (
        <View style={[styles.player, { backgroundColor: colors.page, borderColor: colors.border }]}>
          {state.phase === 'ready' ? (
            <Text style={{ color: colors.muted }}>Paused</Text>
          ) : isBlock(state.reply.segments[state.index]) ? (
            <>
              <Text style={{ color: colors.muted, fontSize: 13 }}>{utteranceFor(state.reply.segments[state.index])}</Text>
              <ScrollView style={[styles.block, { backgroundColor: colors.card }]}>
                <Text selectable style={[styles.code, { color: colors.text }]}>{state.reply.segments[state.index].text}</Text>
              </ScrollView>
            </>
          ) : (
            <Text style={{ color: colors.text, fontSize: 15, lineHeight: 21 }} numberOfLines={6}>{state.reply.segments[state.index].text}</Text>
          )}
          <View style={styles.row}>
            {state.phase === 'ready' && (
              <Pressable onPress={() => { if (!isRecording()) dispatch({ type: 'play' }); }} style={styles.button}>
                <Text style={{ color: colors.text }}>Play</Text>
              </Pressable>
            )}
            {state.phase === 'waiting' && (
              <Pressable onPress={() => dispatch({ type: 'continue' })} style={styles.button}>
                <Text style={{ color: colors.text }}>Continue</Text>
              </Pressable>
            )}
            <Pressable onPress={() => dispatch({ type: 'close' })} style={styles.button}>
              <Text style={{ color: colors.muted }}>Stop</Text>
            </Pressable>
          </View>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  list: { padding: 16, gap: 20 },
  empty: { fontSize: 15, textAlign: 'center', marginTop: 40 },
  group: { gap: 8 },
  heading: { fontSize: 17, fontWeight: '600' },
  item: { flexDirection: 'row', alignItems: 'center', borderWidth: 1, borderRadius: 8, paddingLeft: 12 },
  itemBody: { flex: 1, paddingVertical: 10, gap: 2 },
  meta: { fontSize: 12 },
  player: { borderTopWidth: 1, padding: 12, gap: 8, maxHeight: '55%' },
  block: { maxHeight: 220, borderRadius: 6, padding: 8 },
  code: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 12 },
  row: { flexDirection: 'row', gap: 16, justifyContent: 'flex-end' },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
});
