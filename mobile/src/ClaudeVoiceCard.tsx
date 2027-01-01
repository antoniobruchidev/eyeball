import { Pressable, StyleSheet, Text, View } from 'react-native';
import type { AgentSession } from './api';
import { Icon } from './Icon';
import { tabLabel } from './terminalSessions';
import { useColors } from './theme';
import { voiceCardLabel } from './unlockText';
import type { useVoiceMessage } from './useVoiceMessage';
import { canRecord, type VoiceState } from './voiceState';

type Voice = ReturnType<typeof useVoiceMessage>;

const RECORD_SIZE = 72;

function clock(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

/** One repo's running Claude sessions, with the button that records a message for the chosen one. */
export function ClaudeVoiceCard({ serverKey, title, sessions, session, onSession, voice, locked, onUnlock, blocked = false, agent = 'Claude' }: {
  serverKey: string;
  title: string;
  sessions: AgentSession[];
  /** The session a new message goes to. */
  session: string;
  onSession: (id: string) => void;
  voice: Voice;
  /** The terminal is locked on this computer: the record button asks for an unlock first. */
  locked: boolean;
  onUnlock: () => void;
  /** Nothing may be sent to Claude now. */
  blocked?: boolean;
  /** Who is spoken to. */
  agent?: string;
}) {
  const colors = useColors();
  const { state } = voice;
  const mine = 'target' in state && state.target?.server === serverKey;
  const here: VoiceState = mine ? state : { kind: 'idle' };
  const free = canRecord(state) && session !== '' && !blocked;
  const recording = here.kind === 'recording';

  const onRecordPress = () => {
    if (recording) voice.stop();
    else if (free && locked) onUnlock();
    else if (free) voice.record({ server: serverKey, session });
  };

  return (
    <View style={[styles.card, { borderColor: colors.border, backgroundColor: colors.card }]}>
      <Text style={[styles.title, { color: colors.text }]}>{title}</Text>
      {sessions.length > 1 && (
        <View style={styles.chips}>
          {sessions.map((s) => (
            <Pressable key={s.id} onPress={() => onSession(s.id)} disabled={!free} accessibilityRole="tab"
              accessibilityState={{ selected: s.id === session }}
              style={[styles.chip, { borderColor: s.id === session ? colors.text : colors.border }]}>
              <Text style={{ color: s.id === session ? colors.text : colors.muted }}>{tabLabel(s)}</Text>
            </Pressable>
          ))}
        </View>
      )}

      {here.kind === 'review' || here.kind === 'sending' ? (
        <View style={styles.review}>
          <Text style={{ color: colors.muted }}>Your message · {clock(here.take.durationMs)}</Text>
          <View style={styles.actions}>
            <Pressable onPress={voice.replay} disabled={here.kind === 'sending'} accessibilityRole="button"
              accessibilityLabel={voice.replaying ? 'Pause' : 'Replay your message'}
              style={[styles.action, { borderColor: colors.border }]}>
              <Text style={{ color: colors.text }}>{voice.replaying ? 'Pause' : 'Replay'}</Text>
            </Pressable>
            <Pressable onPress={voice.discard} disabled={here.kind === 'sending'} accessibilityRole="button"
              accessibilityLabel="Discard your message"
              style={[styles.action, { borderColor: colors.border }]}>
              <Text style={{ color: here.kind === 'sending' ? colors.disabled : colors.muted }}>Discard</Text>
            </Pressable>
            <Pressable onPress={voice.send} disabled={here.kind === 'sending' || blocked} accessibilityRole="button"
              accessibilityLabel={`Send your message to ${agent}`}
              style={[styles.action, { backgroundColor: colors.pass, borderColor: colors.pass }, blocked && { opacity: 0.4 }]}>
              <Text style={{ color: colors.onAccent, fontWeight: '600' }}>{here.kind === 'sending' ? 'Sending…' : 'Send'}</Text>
            </Pressable>
          </View>
          {here.kind === 'review' && here.error && (
            <Text accessibilityLiveRegion="polite" style={{ color: colors.error }}>{here.error}</Text>
          )}
        </View>
      ) : (
        <View style={styles.recordRow}>
          <Pressable
            onPress={onRecordPress}
            disabled={!recording && (!free || here.kind === 'stopping')}
            accessibilityRole="button"
            accessibilityLabel={recording ? 'Stop recording' : `Record a message for ${agent}`}
            style={({ pressed }) => [styles.record, {
              backgroundColor: colors.fail,
              opacity: !recording && !free ? 0.35 : pressed ? 0.8 : 1,
            }]}
          >
            {recording ? <View style={styles.stopSquare} /> : <Icon name="mic" color="#ffffff" size={32} />}
          </Pressable>
          <Text accessibilityLiveRegion="polite" numberOfLines={3}
            style={[styles.status, { color: here.kind === 'error' ? colors.error : colors.muted }]}>
            {recording ? `Recording ${clock(here.now - here.startedAt)} · tap to stop`
              : here.kind === 'asking' ? 'Starting the microphone…'
              : here.kind === 'stopping' ? 'Stopping…'
              : here.kind === 'done' || here.kind === 'error' ? here.message
              : voiceCardLabel(locked)}
          </Text>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  card: { borderWidth: 1, borderRadius: 12, padding: 14, gap: 12 },
  title: { fontSize: 15, fontWeight: '600' },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { borderWidth: 1, borderRadius: 6, paddingHorizontal: 10, paddingVertical: 6, minHeight: 44, justifyContent: 'center' },
  recordRow: { flexDirection: 'row', alignItems: 'center', gap: 16 },
  record: { width: RECORD_SIZE, height: RECORD_SIZE, borderRadius: RECORD_SIZE / 2, alignItems: 'center', justifyContent: 'center' },
  stopSquare: { width: 24, height: 24, borderRadius: 4, backgroundColor: '#fff' },
  status: { flex: 1, fontSize: 14 },
  review: { gap: 10 },
  actions: { flexDirection: 'row', gap: 10 },
  action: { flex: 1, minHeight: 48, borderWidth: 1, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
});
