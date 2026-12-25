import { HeaderHeightContext } from 'expo-router/react-navigation';
import { useContext, type ReactNode } from 'react';
import { KeyboardAvoidingView, StyleSheet } from 'react-native';

/** Fills a page and keeps what is in it above the keyboard. Neither system makes the page smaller by itself: Android no
 * longer does since apps reach the edges of its screen. It has to be the outermost view of the page, as it knows of
 * nothing above it but the header. */
export function KeyboardSpace({ children }: { children: ReactNode }) {
  const header = useContext(HeaderHeightContext) ?? 0;
  return <KeyboardAvoidingView style={styles.fill} behavior="padding" keyboardVerticalOffset={header}>{children}</KeyboardAvoidingView>;
}

const styles = StyleSheet.create({ fill: { flex: 1 } });
