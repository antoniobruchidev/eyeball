import { Ref, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';
import {
  AppState,
  BackHandler, Pressable, StyleSheet, Text, useColorScheme, useWindowDimensions, View,
} from 'react-native';
import { WebView, type WebViewMessageEvent } from 'react-native-webview';
import { terminalSocketHeaders, terminalSocketUrl, terminalTicket } from './api';
import { KeyBar } from './KeyBar';
import { isSplit, paneWidth } from './layout';
import { runGated } from './services';
import { injectCall, type Down, type KeyName, type Up } from './shellBridge';
import { swallowBack } from './shellKeys';
import { ShellLink, ShellSocket, type LinkPhase, type WebSocketCtor } from './shellSocket';
import { useTerminalLock } from './TerminalLockContext';
import { TERMINAL_HTML } from './terminalHtml.generated';
import { useColors } from './theme';
import type { Connection } from './types';

export interface ShellViewHandle {
  /** Types text into the shell, as if from the keyboard (the Claude button). */
  type(text: string): void;
}

interface Props {
  conn: Connection;
  session: string;
  /** This server's current unlock token. A token arriving while the view shows Locked reattaches it
   * (the host was unlocked, by this view's ask or any other). */
  unlockToken: string | undefined;
  /** Ask the user to unlock this host; resolves true once unlocked. Called when a ticket is refused
   * as locked, when an open socket closes 4002, and when the Locked overlay is tapped. */
  onLocked: () => Promise<boolean>;
  /** The shell ended on its own. */
  onEnded: (status: number | null) => void;
  ref?: Ref<ShellViewHandle>;
}

const PAGE_BG = { dark: '#0d1117', light: '#ffffff' };

/** One shell session: the bundled xterm page over the terminal socket, with a key bar beneath it. */
export function ShellView({ conn, session, unlockToken, onLocked, onEnded, ref }: Props) {
  const colors = useColors();
  const dark = useColorScheme() === 'dark';
  const { width } = useWindowDimensions();
  const fontSize = isSplit(paneWidth(width)) ? 15 : 13;
  const lock = useTerminalLock();

  const web = useRef<WebView>(null);
  const ready = useRef(false);
  const pending = useRef<Down[]>([]);
  const link = useRef<ShellLink | null>(null);
  const phaseNow = useRef<LinkPhase | null>(null);
  const lastEsc = useRef<number | null>(null);
  const [phase, setPhase] = useState<LinkPhase | null>(null);
  const [ctrlOn, setCtrlOn] = useState(false);

  // Callbacks read through refs, so a socket outlives a parent re-render.
  const latest = useRef({ conn, onLocked, onEnded, lock, unlockToken });
  useLayoutEffect(() => { latest.current = { conn, onLocked, onEnded, lock, unlockToken }; });

  const post = useCallback((msg: Down) => {
    if (ready.current && web.current) web.current.injectJavaScript(injectCall(msg));
    else pending.current.push(msg);
  }, []);

  const askThenRevive = useCallback((l: ShellLink) => {
    latest.current.onLocked().then((ok) => { if (ok) l.revive(); }, () => {});
  }, []);

  const hostKey = `${conn.host}:${conn.port}`;
  // A fresh link per session: the cleanup closes the old socket before the next one is opened.
  useEffect(() => {
    // The token the latest ticket was asked for with: a refusal or a 4002 forgets that token only, never a fresher one.
    let used: string | undefined;
    const l: ShellLink = new ShellLink({
      ticket: () => {
        const { conn: c, lock: lk } = latest.current;
        return runGated((unlock) => terminalTicket(c, session, unlock), {
          token: () => (used = lk.state.tokenFor(c)),
          forget: () => {
            if (used === undefined || lk.state.tokenFor(c) !== used) return;
            l.expectOwnLoss();
            lk.state.forget(c, used);
          },
          ask: () => latest.current.onLocked(),
        });
      },
      socket: (ticket, events) => {
        const c = latest.current.conn;
        return new ShellSocket({
          url: terminalSocketUrl(c, ticket),
          headers: terminalSocketHeaders(c),
          WebSocketImpl: WebSocket as unknown as WebSocketCtor,
          ...events,
        });
      },
      view: post,
      onPhase: (p) => {
        phaseNow.current = p;
        setPhase(p);
        // Focused on every attach, so a hardware Esc reaches the page (unfocused, Android turns it into Back).
        if (p === 'open') post({ t: 'focus' });
      },
      onLocked: () => {
        const { conn: c, lock: lk } = latest.current;
        const held = lk.state.tokenFor(c);
        if (held !== undefined && held !== used) {
          // A fresh unlock landed before this late 4002: use it rather than asking again.
          l.revive();
          return;
        }
        if (used !== undefined) lk.state.forget(c, used);
        askThenRevive(l);
      },
      onExited: (status) => latest.current.onEnded(status),
      now: () => Date.now(),
    }, latest.current.unlockToken);
    link.current = l;
    l.attach();
    let away = false;
    const app = AppState.addEventListener('change', (state) => {
      if (state === 'background') away = true;
      else if (state === 'active' && away) {
        away = false;
        const { conn: c, lock: lk } = latest.current;
        l.appReturned(lk.state.tokenFor(c));
      }
    });
    return () => {
      app.remove();
      l.dispose();
      if (link.current === l) link.current = null;
    };
  }, [hostKey, session, post, askThenRevive]);

  // Unlocked from anywhere (this view's sheet, another shell's) revives a Locked view; the unlock going away
  // (a background) closes an open one, even if the server never heard the lock.
  useEffect(() => {
    link.current?.unlockChanged(unlockToken);
  }, [unlockToken]);

  useEffect(() => {
    if (ready.current) post({ t: 'theme', dark, fontSize });
  }, [dark, fontSize, post]);

  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => swallowBack(lastEsc.current, Date.now()));
    return () => sub.remove();
  }, []);

  useImperativeHandle(ref, () => ({ type: (text: string) => link.current?.send(text) }), []);

  const onMessage = (e: WebViewMessageEvent) => {
    let up: Up;
    try {
      up = JSON.parse(e.nativeEvent.data) as Up;
    } catch {
      return;
    }
    switch (up.t) {
      case 'ready': {
        ready.current = true;
        post({ t: 'theme', dark, fontSize });
        const queued = pending.current;
        pending.current = [];
        queued.forEach(post);
        post({ t: 'focus' });
        link.current?.resize(up.cols, up.rows);
        break;
      }
      case 'resize':
        link.current?.resize(up.cols, up.rows);
        break;
      case 'data':
        link.current?.send(up.text);
        break;
      case 'ctrlUsed':
        setCtrlOn(false);
        break;
      case 'esc':
        lastEsc.current = Date.now();
        break;
    }
  };

  const onKey = (name: KeyName) => {
    post({ t: 'key', name });
    post({ t: 'focus' });
  };
  const onCtrl = () => {
    const next = !ctrlOn;
    setCtrlOn(next);
    post({ t: 'ctrl', on: next });
    post({ t: 'focus' });
  };

  const reconnectable = phase === 'reconnect' || phase === 'dropped' || phase === 'refused';
  return (
    <View style={styles.fill}>
      <View style={styles.fill}>
        <WebView
          ref={web}
          source={{ html: TERMINAL_HTML }}
          originWhitelist={['*']}
          onMessage={onMessage}
          keyboardDisplayRequiresUserAction={false}
          hideKeyboardAccessoryView
          textZoom={100}
          overScrollMode="never"
          bounces={false}
          style={{ backgroundColor: dark ? PAGE_BG.dark : PAGE_BG.light }}
        />
        {phase === 'locked' && (
          <Pressable
            style={[styles.overlay, { backgroundColor: 'rgba(0,0,0,0.45)' }]}
            onPress={() => { if (link.current) askThenRevive(link.current); }}
            accessibilityRole="button"
            accessibilityLabel="Locked, tap to unlock"
          >
            <Text style={[styles.overlayText, { color: '#ffffff' }]}>Locked — tap to unlock</Text>
          </Pressable>
        )}
        {reconnectable && (
          <View style={styles.overlay} pointerEvents="box-none">
            <Pressable
              onPress={() => link.current?.revive()}
              accessibilityRole="button"
              style={[styles.reconnect, { backgroundColor: colors.pass }]}
            >
              <Text style={{ color: colors.onAccent, fontWeight: '600' }}>Reconnect</Text>
            </Pressable>
          </View>
        )}
      </View>
      <KeyBar ctrlOn={ctrlOn} onKey={onKey} onCtrl={onCtrl} />
    </View>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  overlay: { ...StyleSheet.absoluteFill, alignItems: 'center', justifyContent: 'center' },
  overlayText: { fontSize: 17, fontWeight: '600' },
  reconnect: { minHeight: 44, paddingHorizontal: 20, borderRadius: 8, alignItems: 'center', justifyContent: 'center' },
});
