'use dom';

import { useEffect, useRef } from 'react';
import { Terminal } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { decodeBase64 } from './base64';
import { fitFontSize, pinchFontSize } from './pinch';
import type { PullResult } from './terminalStream';

const PULL_MS = 50;

/** A read-only xterm at the session's real size, fitted to the screen
 * width, pinch-zoomable and pannable. It never sends input: the server
 * ignores a passive viewer's keystrokes anyway. */
export default function TerminalView({
  pull,
  viewportWidth,
}: {
  pull: () => Promise<PullResult>;
  viewportWidth: number;
  dom?: import('expo/dom').DOMProps;
}) {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const term = new Terminal({ disableStdin: true, cursorBlink: false, scrollback: 2000, fontSize: 10 });
    term.open(host.current!);
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = async () => {
      try {
        const r = await pull();
        if (r.reset) term.reset();
        if (r.size && (r.size.cols !== term.cols || r.size.rows !== term.rows)) {
          term.resize(r.size.cols, r.size.rows);
          term.options.fontSize = fitFontSize(viewportWidth, r.size.cols);
        }
        if (r.data) term.write(decodeBase64(r.data));
      } catch {
        // The native side is gone (screen closing); the cleanup below stops us.
      }
      if (!stopped) timer = setTimeout(tick, PULL_MS);
    };
    void tick();

    // Two-finger pinch changes the font size; one finger pans (overflow scroll).
    let start: { font: number; distance: number } | null = null;
    const distance = (e: TouchEvent) =>
      Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
    const onStart = (e: TouchEvent) => {
      if (e.touches.length === 2) start = { font: term.options.fontSize ?? 10, distance: distance(e) };
    };
    const onMove = (e: TouchEvent) => {
      if (start && e.touches.length === 2) {
        e.preventDefault();
        term.options.fontSize = pinchFontSize(start.font, start.distance, distance(e));
      }
    };
    const onEnd = () => { start = null; };
    const el = host.current!;
    el.addEventListener('touchstart', onStart, { passive: true });
    el.addEventListener('touchmove', onMove, { passive: false });
    el.addEventListener('touchend', onEnd);

    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      el.removeEventListener('touchstart', onStart);
      el.removeEventListener('touchmove', onMove);
      el.removeEventListener('touchend', onEnd);
      term.dispose();
    };
  }, [pull, viewportWidth]);

  return <div ref={host} style={{ width: '100%', height: '100%', overflow: 'auto', background: '#000' }} />;
}
