import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { useFocusEffect, useLocalSearchParams, useRouter } from 'expo-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AppState, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import {
  dismissInboxItem, getConfig, getInboxItem, isApiError, listInbox, listTerminalSessions, sendVoiceClip, terminalFlagsOf,
  type AgentSession, type InboxItem, type Reply,
} from '@/api';
import { ClaudeVoiceCard } from '@/ClaudeVoiceCard';
import { ageOf, groupInbox, itemRoute, kindLabel, unreachableNames } from '@/inbox';
import { staysAwake } from '@/keepAwake';
import { isRecording } from '@/micState';
import { startPolling } from '@/polling';
import { ReplyControls } from '@/ReplyControls';
import { serverKey, type Server } from '@/servers';
import { useServers } from '@/ServersContext';
import { agentSessions } from '@/terminalSessions';
import { useColors } from '@/theme';
import { useTerminalLock } from '@/TerminalLockContext';
import { useUnlockPrompt } from '@/UnlockSheet';
import { useReplyPlayer } from '@/useReplyPlayer';
import { useVoiceMessage } from '@/useVoiceMessage';
import type { VoiceTarget } from '@/voiceState';

const POLL_MS = 5000;

/** Everything Claude left while the owner was away, one section per repo: a
 * reply plays when tapped. Nothing plays by itself. Above it, one card per repo
 * with Claude running: record a message, listen back, then send or discard it. */
export default function InboxScreen() {
  const colors = useColors();
  const router = useRouter();
  const { server: focus } = useLocalSearchParams<{ server?: string }>();
  const { servers, roles, summaries } = useServers();
  const owners = useMemo(() => servers.filter((s) => s.id !== null && !s.off && roles[serverKey(s)] === 'owner'), [servers, roles]);
  const ownersRef = useRef(owners);
  ownersRef.current = owners;
  // Each owner server's items by id; a server that did not answer is absent.
  const [byId, setById] = useState<Record<string, InboxItem[]>>({});
  const [loaded, setLoaded] = useState(false);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  // Bumped by every dismiss: a load begun before one would bring the item back.
  const dismissals = useRef(0);
  // Each owner server's running Claude sessions, when it has the terminal and voice on.
  const [claude, setClaude] = useState<Record<string, AgentSession[]>>({});
  // Whether a server can take voice at all: read once per server, from its config.
  const voiceOn = useRef(new Map<string, boolean>());
  // Which session a new message goes to, per server.
  const [picked, setPicked] = useState<Record<string, string>>({});

  const loadClaude = useCallback(async () => {
    const answers = await Promise.all(ownersRef.current.map(async (s) => {
      try {
        if (!voiceOn.current.has(serverKey(s))) {
          const flags = terminalFlagsOf(await getConfig(s.conn));
          voiceOn.current.set(serverKey(s), flags.terminal && flags.voice);
        }
        if (!voiceOn.current.get(serverKey(s))) return null;
        return [serverKey(s), agentSessions(await listTerminalSessions(s.conn))] as const;
      } catch {
        return null;
      }
    }));
    if (!alive.current) return;
    setClaude(Object.fromEntries(answers.filter((a) => a !== null && a[1].length > 0) as [string, AgentSession[]][]));
  }, []);

  const lock = useTerminalLock();
  const lockRef = useRef(lock);
  lockRef.current = lock;
  const unlockPrompt = useUnlockPrompt();
  const { ask } = unlockPrompt;
  const voiceRef = useRef<ReturnType<typeof useVoiceMessage> | null>(null);
  const voice = useVoiceMessage(useCallback(async (target: VoiceTarget, clip: Blob) => {
    const server = ownersRef.current.find((s) => serverKey(s) === target.server);
    if (!server) throw new Error('that repo is no longer connected');
    try {
      return await sendVoiceClip(server.conn, target.session, clip, lockRef.current.state.tokenFor(server.conn));
    } catch (e) {
      // The server ended the token: forget it so the card asks for an unlock again.
      if (isApiError(e, 'locked')) lockRef.current.state.forget(server.conn);
      throw e;
    }
  }, []), useCallback((target: VoiceTarget) => {
    // The take stays in review; once unlocked it is sent again, once.
    const server = ownersRef.current.find((s) => serverKey(s) === target.server);
    if (!server) return;
    void ask(server.conn).then((unlocked) => { if (unlocked) voiceRef.current?.send(); });
  }, [ask]));
  voiceRef.current = voice;

  const load = useCallback(async () => {
    const started = dismissals.current;
    const answers = await Promise.all(ownersRef.current.map(async (s) => {
      try {
        return [serverKey(s), await listInbox(s.conn)] as const;
      } catch {
        return null;
      }
    }));
    if (!alive.current || started !== dismissals.current) return;
    setById(Object.fromEntries(answers.filter((a) => a !== null)));
    setLoaded(true);
  }, []);

  const ownerIds = owners.map(serverKey).join(' ');
  useEffect(() => {
    setLoaded(false);
    return startPolling(() => { void load(); void loadClaude(); }, POLL_MS, AppState);
  }, [ownerIds, load, loadClaude]);
  // Until some server's role is known (its config read on launch), an empty list proves nothing.
  const anyRoleKnown = servers.some((s) => roles[serverKey(s)] !== undefined);
  const settled = loaded && anyRoleKnown;
  // Every server's first poll failed (a buzz tapped with the laptop asleep):
  // say so rather than load forever. Polling goes on, so it recovers.
  const unreachable = unreachableNames(servers, roles, summaries);
  const emptyText = unreachable
    ? `Can't reach ${unreachable.join(', ')}. Is it awake and on the network?`
    : settled ? 'Nothing to catch up on.' : 'Loading…';

  const groups = groupInbox(owners.filter((s) => byId[serverKey(s)]).map((s) => ({ server: s, items: byId[serverKey(s)] })));

  // Which server each reply on the player came from, to dismiss it there.
  const playedFrom = useRef(new Map<string, Server>());
  const dismiss = useCallback((server: Server, id: string) => {
    dismissals.current += 1;
    dismissInboxItem(server.conn, id).catch(() => {}).then(() => {
      // Loads begun while the dismiss was on its way may still list the item.
      dismissals.current += 1;
      return load();
    });
  }, [load]);
  const heard = useCallback((id: string) => {
    const server = playedFrom.current.get(id);
    if (server) dismiss(server, id);
  }, [dismiss]);
  // Tapping is the only way anything plays here, so the speaker pref does not apply.
  const { state, dispatch } = useReplyPlayer(true, heard);

  const awake = staysAwake(state.phase, voice.state.kind);
  useEffect(() => {
    if (!awake) return;
    const tag = 'catch-up';
    activateKeepAwakeAsync(tag).catch(() => {});
    return () => { deactivateKeepAwake(tag).catch(() => {}); };
  }, [awake]);
  // Another screen on top ends playback here: speech is for this screen only.
  useFocusEffect(useCallback(() => () => dispatch({ type: 'close' }), [dispatch]));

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

  const remove = (server: Server, item: InboxItem) => {
    if (state.reply?.id === item.id) dispatch({ type: 'close' });
    setById((prev) => ({ ...prev, [serverKey(server)]: (prev[serverKey(server)] ?? []).filter((i) => i.id !== item.id) }));
    dismiss(server, item.id);
  };

  // A buzz names its repo: bring that section into view once it is laid out.
  const scroll = useRef<ScrollView>(null);
  const scrolled = useRef(false);
  const onGroupLayout = (server: Server, y: number) => {
    if (scrolled.current || !focus || serverKey(server) !== focus) return;
    scrolled.current = true;
    scroll.current?.scrollTo({ y, animated: false });
  };

  const now = Date.now();
  return (
    <View style={{ flex: 1 }}>
      <ScrollView ref={scroll} contentContainerStyle={styles.list}>
        {owners.filter((s) => claude[serverKey(s)] || ('target' in voice.state && voice.state.target?.server === serverKey(s)))
          .map((s) => {
            const sessions = claude[serverKey(s)] ?? [];
            const session = sessions.some((x) => x.id === picked[serverKey(s)]) ? picked[serverKey(s)] : sessions[0]?.id;
            return (
              <ClaudeVoiceCard key={`claude-${serverKey(s)}`} serverKey={serverKey(s)}
                title={`Claude · ${s.project ?? s.conn.host}`} sessions={sessions}
                session={session ?? ''} onSession={(id) => setPicked((prev) => ({ ...prev, [serverKey(s)]: id }))}
                voice={voice} locked={lock.needsUnlock(s.conn)} onUnlock={() => void ask(s.conn)} />
            );
          })}
        {groups.length === 0 && (
          <Text style={[styles.empty, { color: colors.muted }]}>{emptyText}</Text>
        )}
        {groups.map(({ server, items }) => (
          <View key={serverKey(server)} onLayout={(e) => onGroupLayout(server, e.nativeEvent.layout.y)} style={styles.group}>
            <Text style={[styles.heading, { color: colors.text }]}>{server.project ?? server.conn.host}</Text>
            {items.map((item) => {
              const permission = item.kind === 'permission';
              const route = itemRoute(serverKey(server), item);
              const playing = state.reply?.id === item.id;
              return (
                <View key={item.id} style={[styles.item, { borderColor: playing ? colors.text : colors.border, backgroundColor: colors.card }]}>
                  <Pressable
                    style={styles.itemBody}
                    onPress={() => { if (route) router.push(route as never); else if (!permission) play(server, item); }}
                    disabled={permission}
                    accessibilityRole={permission ? 'text' : 'button'}
                    accessibilityHint={permission ? undefined : route ? 'Opens the file' : 'Reads the reply aloud'}
                  >
                    <Text style={[styles.meta, { color: permission ? colors.fail : colors.muted }]}>
                      {kindLabel(item)} · {ageOf(item.created_at, now)}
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
            <View style={styles.row}>
              <Text style={[styles.paused, { color: colors.muted }]}>Paused</Text>
              <Pressable onPress={() => { if (!isRecording()) dispatch({ type: 'play' }); }} style={styles.button}>
                <Text style={{ color: colors.text }}>Play</Text>
              </Pressable>
              <Pressable onPress={() => dispatch({ type: 'close' })} style={styles.button}>
                <Text style={{ color: colors.muted }}>Close</Text>
              </Pressable>
            </View>
          ) : (
            <ReplyControls state={state} dispatch={dispatch} />
          )}
        </View>
      )}
      {unlockPrompt.sheet}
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
  paused: { flex: 1, alignSelf: 'center' },
  row: { flexDirection: 'row', gap: 16, justifyContent: 'flex-end' },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
});
