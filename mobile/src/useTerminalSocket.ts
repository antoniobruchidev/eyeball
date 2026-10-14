import { useEffect, useState } from 'react';
import { terminalSocketUrl, terminalTicket } from './api';
import { afterClose, type TerminalStream } from './terminalStream';
import type { Connection } from './types';

const RECONNECT_MS = 1000;
const OVERFLOW_CHECK_MS = 250;

/** React Native's WebSocket takes a third argument with request headers (its
 * own typings declare it), but tsconfig's DOM lib wins the global `WebSocket`
 * declaration and only knows two. This restates the RN constructor shape. */
type NativeWebSocketConstructor = new (
  uri: string,
  protocols?: string | string[] | null,
  options?: { headers: { [headerName: string]: string } } | null,
) => WebSocket;
const NativeWebSocket = WebSocket as unknown as NativeWebSocketConstructor;

type Status = 'connecting' | 'live' | 'ended' | 'error';

/** The socket lives on the native side because only React Native's
 * WebSocket can send the Cookie header the server's remote check needs
 * before it even looks at the ticket; a web view's socket cannot. */
export function useTerminalSocket(conn: Connection, sessionId: string, stream: TerminalStream) {
  const [status, setStatus] = useState<Status>('connecting');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stopped = false;
    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;

    const open = async () => {
      if (stopped) return;
      setStatus('connecting');
      let ticket: string;
      try {
        ticket = await terminalTicket(conn, sessionId);
      } catch (e) {
        if (stopped) return;
        setStatus('error');
        setError(e instanceof Error ? e.message : 'could not reach the terminal');
        retry = setTimeout(open, RECONNECT_MS * 3);
        return;
      }
      if (stopped) return;
      stream.restart();
      const ws = new NativeWebSocket(terminalSocketUrl(conn, ticket), undefined, {
        headers: { Cookie: `eyeball_remote=${conn.token}` },
      });
      ws.binaryType = 'arraybuffer';
      socket = ws;
      ws.onopen = () => { if (!stopped) { setStatus('live'); setError(null); } };
      ws.onmessage = (event) => {
        if (typeof event.data === 'string') stream.pushText(event.data);
        else stream.pushBytes(event.data as ArrayBuffer);
      };
      ws.onclose = (event) => {
        if (stopped || socket !== ws) return;
        const next = afterClose(event.code, stream.ended);
        if (next === 'stop') setStatus('ended');
        else if (next === 'refused') { setStatus('error'); setError('the server refused the terminal connection'); }
        else retry = setTimeout(open, RECONNECT_MS);
      };
    };

    // A view that fell more than MAX_PENDING_BYTES behind resyncs from the
    // server's replay instead of growing without bound.
    const overflowWatch = setInterval(() => {
      if (stream.overflowed && socket) {
        const old = socket;
        socket = null;
        old.close();
        void open();
      }
    }, OVERFLOW_CHECK_MS);

    void open();
    return () => {
      stopped = true;
      clearInterval(overflowWatch);
      if (retry) clearTimeout(retry);
      socket?.close();
    };
  }, [conn, sessionId, stream]);

  return { status, error };
}
