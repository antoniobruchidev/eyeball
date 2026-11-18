// Messages crossing the React Native <-> terminal web view bridge.
// Pure types and helpers: no React Native imports (jest and esbuild both load this).

export type KeyName = 'esc' | 'tab' | 'up' | 'down' | 'left' | 'right';

/** React Native -> page. */
export type Down =
  | { t: 'out'; b64: string }
  | { t: 'note'; text: string }
  | { t: 'clear' }
  | { t: 'key'; name: KeyName }
  | { t: 'ctrl'; on: boolean }
  | { t: 'theme'; dark: boolean; fontSize: number }
  | { t: 'focus' };

/** Page -> React Native. */
export type Up =
  | { t: 'ready'; cols: number; rows: number }
  | { t: 'resize'; cols: number; rows: number }
  | { t: 'data'; text: string }
  | { t: 'ctrlUsed' }
  | { t: 'esc' };

/** JavaScript for `injectJavaScript` that delivers a message to the page. */
export function injectCall(msg: Down): string {
  return `window.__eyeball(${JSON.stringify(msg)});true;`;
}
