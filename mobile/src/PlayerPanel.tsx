import { activateKeepAwakeAsync, deactivateKeepAwake } from 'expo-keep-awake';
import { useEffect, type Dispatch } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { staysAwake } from './keepAwake';
import { isRecording } from './micState';
import { Button } from './parts';
import { ReplyControls } from './ReplyControls';
import type { PlayerEvent, PlayerState } from './replyPlayer';
import { useColors } from './theme';
import type { VoiceState } from './voiceState';

/** Holds the screen on while something is read aloud or recorded. */
export function useStayAwake(state: PlayerState, voice: VoiceState): void {
  const awake = staysAwake(state.phase, voice.kind);
  useEffect(() => {
    if (!awake) return;
    const tag = 'claude';
    activateKeepAwakeAsync(tag).catch(() => {});
    return () => { deactivateKeepAwake(tag).catch(() => {}); };
  }, [awake]);
}

/** The reply that is being read aloud, at the foot of the page. */
export function PlayerPanel({ state, dispatch }: { state: PlayerState; dispatch: Dispatch<PlayerEvent> }) {
  const colors = useColors();
  if (!state.reply || state.phase === 'idle') return null;
  return (
    <View style={[styles.player, { backgroundColor: colors.page, borderColor: colors.border }]}>
      {state.phase === 'ready' ? (
        <View style={styles.row}>
          <Text style={[styles.paused, { color: colors.muted }]}>Paused</Text>
          <Button title="Play" onPress={() => { if (!isRecording()) dispatch({ type: 'play' }); }} />
          <Button title="Close" onPress={() => dispatch({ type: 'close' })} />
        </View>
      ) : (
        <ReplyControls state={state} dispatch={dispatch} />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  player: { borderTopWidth: 1, padding: 12, gap: 8, maxHeight: '55%' },
  row: { flexDirection: 'row', gap: 12, justifyContent: 'flex-end' },
  paused: { flex: 1, alignSelf: 'center' },
});
