import { Text, View } from 'react-native';
import { useQueue } from '@/QueueContext';
import { tabLabel } from '@/terminalSessions';
import { useColors } from '@/theme';

export default function TerminalScreen() {
  const colors = useColors();
  const { agentSessions } = useQueue();
  return (
    <View style={{ flex: 1, padding: 16 }}>
      {agentSessions.map((s) => <Text key={s.id} style={{ color: colors.text }}>{tabLabel(s)}</Text>)}
    </View>
  );
}
