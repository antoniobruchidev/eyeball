import { useState } from 'react';
import { Linking, StyleSheet, Text } from 'react-native';
import type { Device } from './api';
import { answerAt, askText } from './devices';
import { Button, Card } from './parts';
import { useColors } from './theme';
import type { Connection } from './types';

/** A device that needs the owner, with the way to where that is answered: not here, but in a browser. */
export function DeviceAsk({ device, repo, manager }: { device: Device; repo: Connection; manager: Connection | null }) {
  const colors = useColors();
  const [failed, setFailed] = useState(false);
  const { title, detail } = askText(device);
  const { url, where } = answerAt(device.kind, repo, manager);
  return (
    <Card>
      <Text style={[styles.title, { color: colors.text }]}>{title}</Text>
      <Text style={[styles.text, { color: colors.muted }]}>{detail}</Text>
      <Text style={[styles.text, { color: colors.text }]}>
        {`Answer on the computer, in ${where} under Devices. Or in this phone’s browser: it may ask you to sign in, and a browser used for the first time has to be let in on the computer itself.`}
      </Text>
      <Button title="Open in the browser" onPress={() => { setFailed(false); Linking.openURL(url).catch(() => setFailed(true)); }} />
      {failed && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.error }]}>The browser could not be opened. Answer on the computer.</Text>}
    </Card>
  );
}

/** What is said once nobody asks any more, which is also what a late tap on a buzz finds. */
export function NobodyAsks() {
  const colors = useColors();
  return <Text style={[styles.text, styles.none, { color: colors.muted }]}>No device is asking now.</Text>;
}

const styles = StyleSheet.create({
  title: { fontSize: 17, fontWeight: '600' },
  text: { fontSize: 15, lineHeight: 21 },
  none: { textAlign: 'center', paddingVertical: 32 },
});
