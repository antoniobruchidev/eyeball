import { router } from 'expo-router';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { Row } from './parts';
import { useColors } from './theme';

const STEPS = ['On the computer, open the repo manager.', 'Click “Connect phone”.', 'Point this phone’s camera at the code, and open the link.'];

export function ConnectSteps() {
  const colors = useColors();
  return (
    <View style={styles.steps}>
      {STEPS.map((step, i) => <Text key={step} style={[styles.text, { color: colors.text }]}>{`${i + 1}. ${step}`}</Text>)}
    </View>
  );
}

/** How a computer gets here: what an app with nothing in it shows, and the page behind the plus. */
export function ConnectIntro() {
  const colors = useColors();
  return (
    <ScrollView contentContainerStyle={styles.page}>
      <Text accessibilityRole="header" style={[styles.title, { color: colors.text }]}>Connect a computer</Text>
      <Text style={[styles.text, { color: colors.text }]}>Scan once, and all of its repos are here, also those you add later.</Text>
      <ConnectSteps />
      <Row title="Connect to a single repo" detail="With its address and token, or as a tester" onPress={() => router.push('/connect?mode=repo')} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 16, gap: 12 },
  steps: { gap: 6 },
  title: { fontSize: 20, fontWeight: '600' },
  text: { fontSize: 16, lineHeight: 23 },
});
