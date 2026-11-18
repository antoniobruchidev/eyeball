/// <reference lib="dom" />
// The page that runs inside the terminal web view. It makes no network requests:
// bytes cross a JSON bridge to the socket held by React Native.
import { FitAddon } from '@xterm/addon-fit';
import { Terminal } from '@xterm/xterm';
import type { Down, Up } from '../src/shellBridge';
import { ctrlOf, keySequence } from '../src/shellKeys';

declare global {
  interface Window {
    __eyeball: (msg: Down) => void;
    ReactNativeWebView?: { postMessage: (data: string) => void };
  }
}

const DARK = { background: '#0d1117', foreground: '#e6edf3', cursor: '#e6edf3' };
const LIGHT = { background: '#ffffff', foreground: '#1f2328', cursor: '#1f2328' };

const term = new Terminal({
  cursorBlink: true,
  scrollback: 5000,
  fontFamily: 'Menlo, monospace',
  fontSize: 13,
  theme: DARK,
});
const fit = new FitAddon();
term.loadAddon(fit);
term.open(document.body);

let ctrlOn = false;

function post(up: Up): void {
  window.ReactNativeWebView?.postMessage(JSON.stringify(up));
}

function send(text: string): void {
  if (ctrlOn) {
    text = ctrlOf(text);
    ctrlOn = false;
    post({ t: 'ctrlUsed' });
  }
  post({ t: 'data', text });
}

function refit(kind: 'ready' | 'resize'): void {
  fit.fit();
  post({ t: kind, cols: term.cols, rows: term.rows });
}

function decode(b64: string): Uint8Array {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

term.onData(send);

term.attachCustomKeyEventHandler((e) => {
  if (e.type === 'keydown' && e.key === 'Escape') post({ t: 'esc' });
  return true;
});

window.__eyeball = (msg: Down): void => {
  switch (msg.t) {
    case 'out':
      term.write(decode(msg.b64));
      break;
    case 'note':
      term.write(`\r\n\x1b[2m${msg.text}\x1b[0m\r\n`);
      break;
    case 'clear':
      term.reset();
      break;
    case 'key':
      send(keySequence(msg.name, term.modes.applicationCursorKeysMode));
      break;
    case 'ctrl':
      ctrlOn = msg.on;
      break;
    case 'theme': {
      const colors = msg.dark ? DARK : LIGHT;
      term.options.theme = colors;
      term.options.fontSize = msg.fontSize;
      document.documentElement.style.background = colors.background;
      document.body.style.background = colors.background;
      refit('resize');
      break;
    }
    case 'focus':
      term.focus();
      break;
  }
};

window.addEventListener('resize', () => refit('resize'));
refit('ready');
