'use dom';

import { useEffect, useRef } from 'react';
import { Terminal } from '@xterm/xterm';
import '@xterm/xterm/css/xterm.css';
import { decodeBase64 } from './base64';
import { fontOnSize, fontOnWidth, pinchFontSize } from './pinch';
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
  const term = useRef<Terminal | null>(null);
  const widthRef = useRef(viewportWidth);
  const cols = useRef<number | null>(null);
  const pinched = useRef(false);

  // The terminal is created once per stream; a width change only refits the
  // font (the stream reports the size once and never replays output).
  useEffect(() => {
    widthRef.current = viewportWidth;
    const t = term.current;
    if (!t) return;
    t.options.fontSize = fontOnWidth({
      cols: cols.current, viewportWidth, current: t.options.fontSize ?? 10, pinched: pinched.current,
    });
  }, [viewportWidth]);

  useEffect(() => {
    const term_ = new Terminal({ disableStdin: true, cursorBlink: false, scrollback: 2000, fontSize: 10 });
    term.current = term_;
    term_.open(host.current!);
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = async () => {
      try {
        const r = await pull();
        if (stopped) return;
        if (r.reset) term_.reset();
        if (r.size) {
          const { cols: c, rows } = r.size;
          if (c !== term_.cols || rows !== term_.rows) term_.resize(c, rows);
          const font = fontOnSize({
            cols: c, lastCols: cols.current, viewportWidth: widthRef.current,
            current: term_.options.fontSize ?? 10, pinched: pinched.current,
          });
          if (c !== cols.current) pinched.current = false;
          cols.current = c;
          term_.options.fontSize = font;
        }
        if (r.data) term_.write(decodeBase64(r.data));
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
      if (e.touches.length === 2) start = { font: term_.options.fontSize ?? 10, distance: distance(e) };
    };
    const onMove = (e: TouchEvent) => {
      if (start && e.touches.length === 2) {
        e.preventDefault();
        pinched.current = true;
        term_.options.fontSize = pinchFontSize(start.font, start.distance, distance(e));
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
      term_.dispose();
      term.current = null;
      cols.current = null;
      pinched.current = false;
    };
  }, [pull]);

  return <div ref={host} style={{ width: '100%', height: '100%', overflow: 'auto', background: '#000' }} />;
}
