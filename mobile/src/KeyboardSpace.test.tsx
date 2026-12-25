import { HeaderHeightContext } from 'expo-router/react-navigation';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';
import { DeviceEventEmitter, Platform, StyleSheet, Text, View } from 'react-native';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { KeyboardSpace } from './KeyboardSpace';

// The page begins under a header of 100 and reaches the bottom of a screen of 800.
const layout = { nativeEvent: { layout: { x: 0, y: 0, width: 400, height: 700 } }, persist: () => {} };
let tree: ReactTestRenderer;
const outer = () => tree.root.findAllByType(View).find((v) => v.props.onLayout)!;
const space = () => StyleSheet.flatten(outer().props.style).paddingBottom ?? 0;
const keyboard = (name: string, screenY: number) => act(async () => {
  DeviceEventEmitter.emit(name, { duration: 0, easing: 'keyboard', endCoordinates: { screenX: 0, screenY, width: 400, height: 800 - screenY } });
});

const os = Platform.OS;
afterEach(async () => { await act(async () => tree.unmount()); Platform.OS = os; });

test.each([['android', 'keyboardDidShow', 'keyboardDidHide'], ['ios', 'keyboardWillShow', 'keyboardWillHide']] as const)(
  'on %s what is written stays above the keyboard, also under a header', async (system, shows, hides) => {
    Platform.OS = system;
    await act(async () => { tree = create(<HeaderHeightContext.Provider value={100}><KeyboardSpace><Text>field</Text></KeyboardSpace></HeaderHeightContext.Provider>); });
    await act(async () => { await outer().props.onLayout(layout); });
    expect(space()).toBe(0);
    await keyboard(shows, 500);
    expect(space()).toBe(300);
    await keyboard(hides, 800);
    expect(space()).toBe(0);
  });

test('no page makes room for the keyboard on one system only', () => {
  const sources = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap((f) => (f.isDirectory() ? sources(join(dir, f.name))
    : /(?<!\.test)\.tsx$/.test(f.name) ? [join(dir, f.name)] : []));
  const root = join(__dirname, '..');
  const own = [...sources(join(root, 'app')), ...sources(join(root, 'src'))];
  const left = own.filter((f) => (readFileSync(f, 'utf8').match(/<KeyboardAvoidingView[^>]*>/g) ?? []).some((tag) => !tag.includes('behavior="padding"')));
  expect(left).toEqual([]);
});
