import { Alert } from 'react-native';

/** `button` is the way on. */
export interface Question { title: string; body: string; button: string }

/** A question with one way on, settling with the answer. */
export function askPerson({ title, body, button }: Question): Promise<boolean> {
  return new Promise((resolve) => {
    Alert.alert(title, body, [
      { text: 'Cancel', style: 'cancel', onPress: () => resolve(false) },
      { text: button, style: 'destructive', onPress: () => resolve(true) },
    ], { cancelable: true, onDismiss: () => resolve(false) });
  });
}
