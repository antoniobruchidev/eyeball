import { useEffect, useState } from 'react';
import { AppState } from 'react-native';
import { terminalSocketUrl, terminalTicket } from './api';
import { runWhileForeground } from './foregroundConnection';
import { TerminalConnection, type SocketLike, type TerminalStatus } from './terminalConnection';
import type { TerminalStream } from './terminalStream';
import type { Connection } from './types';

/** React Native's WebSocket takes a third argument with request headers (its
 * own typings declare it), but tsconfig's DOM lib wins the global `WebSocket`
 * declaration and only knows two. This restates the RN constructor shape. */
type NativeWebSocketConstructor = new (
  uri: string,
  protocols?: string | string[] | null,
  options?: { headers: { [headerName: string]: string } } | null,
) => WebSocket;
const NativeWebSocket = WebSocket as unknown as NativeWebSocketConstructor;

/** The socket lives on the native side because only React Native's
 * WebSocket can send the Cookie header the server's remote check needs
 * before it even looks at the ticket; a web view's socket cannot. */
export function useTerminalSocket(conn: Connection, sessionId: string, stream: TerminalStream) {
  const [status, setStatus] = useState<TerminalStatus>('connecting');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    return runWhileForeground(() => new TerminalConnection({
      stream,
      fetchTicket: () => terminalTicket(conn, sessionId),
      createSocket: (ticket) =>
        new NativeWebSocket(terminalSocketUrl(conn, ticket), undefined, {
          headers: { Cookie: `eyeball_remote=${conn.token}` },
        }) as unknown as SocketLike,
      onStatus: (s, e) => {
        setStatus(s);
        setError(e);
      },
    }), AppState);
  }, [conn, sessionId, stream]);

  return { status, error };
}
