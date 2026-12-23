import { Alert, AppState, Platform } from 'react-native';

/** `button` is the way on. */
export interface Question { title: string; body: string; button: string }

/** Android drops an alert, and says nothing, if the app goes away just as it is put. One older than this was seen. */
const LOST_WITHIN_MS = 2000;
/** Whatever the phone does with the question, nobody waits longer for its answer while the app is in front. */
const AT_MOST_MS = 120_000;

/** A question with one way on, settling with the answer. With the app away it waits until the app is back in front;
 * `still` is asked just before it is put, and no longer true, the answer is no. */
export function askPerson({ title, body, button }: Question, still: () => boolean = () => true): Promise<boolean> {
  return new Promise((resolve) => {
    let times = 0;
    let putAt = 0;
    let lost = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const end = (yes: boolean) => { clearTimeout(timer); sub.remove(); resolve(yes); };
    const wait = () => { clearTimeout(timer); timer = setTimeout(() => end(false), AT_MOST_MS); };
    const put = () => {
      if (!still()) { end(false); return; }
      const mine = (times += 1);
      putAt = Date.now();
      lost = false;
      wait();
      Alert.alert(title, body, [
        { text: 'Cancel', style: 'cancel', onPress: () => end(false) },
        { text: button, style: 'destructive', onPress: () => end(true) },
      // Put again, it takes away the one before, which is no answer.
      ], { cancelable: true, onDismiss: () => { if (mine === times) end(false); } });
    };
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') {
        if (times === 0 || lost) put(); else wait();
        return;
      }
      clearTimeout(timer);
      if (times > 0 && Platform.OS === 'android' && Date.now() - putAt < LOST_WITHIN_MS) lost = true;
    });
    if (AppState.currentState === 'active') put();
  });
}
