import * as SecureStore from 'expo-secure-store';
import type { Connection } from './types';

export const DEFAULT_PORT = 7317;
export const LEGACY_KEY = 'eyeball.connection';

export interface ConnectionInput {
  host: string;
  port: string;
  token: string;
}

type Parsed = { ok: true; conn: Connection } | { ok: false; error: string };

export function parseConnection(input: ConnectionInput): Parsed {
  const scheme = /^(https?):\/\//i.exec(input.host.trim())?.[1]?.toLowerCase();
  const secure = scheme === 'https' ? true : scheme === 'http' ? false : undefined;
  const host = input.host
    .trim()
    .replace(/^https?:\/\//i, '')
    .replace(/\/+$/, '')
    .replace(/^\[(.*)\]$/, '$1');
  if (!host) return { ok: false, error: 'Enter the host IP' };
  if (/[\s/]/.test(host)) return { ok: false, error: 'Host must be an IP address or name' };
  // One colon is "host:port" typed into the host field; two or more is IPv6.
  if ((host.match(/:/g) ?? []).length === 1) {
    return { ok: false, error: 'Put the port in the Port field' };
  }

  const portText = input.port.trim();
  const port = portText === '' ? DEFAULT_PORT : Number(portText);
  if (!/^\d*$/.test(portText) || !Number.isInteger(port) || port < 1 || port > 65535) {
    return { ok: false, error: 'Port must be a number from 1 to 65535' };
  }

  const token = input.token.trim();
  if (!token) return { ok: false, error: 'Enter the token' };

  return { ok: true, conn: { host, port, token, ...(secure === undefined ? {} : { secure }) } };
}

/** Shape-check a parsed value; null when it is not a usable Connection. */
export function validConnection(c: any): Connection | null {
  if (typeof c?.host === 'string' && typeof c?.port === 'number' && typeof c?.token === 'string') {
    return { host: c.host, port: c.port, token: c.token, ...(typeof c.secure === 'boolean' ? { secure: c.secure } : {}) };
  }
  return null;
}

export async function loadConnection(): Promise<Connection | null> {
  try {
    const raw = await SecureStore.getItemAsync(LEGACY_KEY);
    if (!raw) return null;
    return validConnection(JSON.parse(raw));
  } catch {
    return null;
  }
}

export async function saveConnection(conn: Connection): Promise<void> {
  await SecureStore.setItemAsync(LEGACY_KEY, JSON.stringify(conn));
}
