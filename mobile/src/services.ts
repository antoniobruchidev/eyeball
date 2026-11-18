import { isApiError, type ApiError, type ServiceRow } from './api';

/** The port a service's URL points at: the explicit one, else the scheme's default; null for no URL or one that does not parse. */
export function servicePort(url: string | null): number | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    if (u.port) return Number(u.port);
    if (u.protocol === 'https:') return 443;
    if (u.protocol === 'http:') return 80;
    return null;
  } catch {
    return null;
  }
}

/** A running or starting service is stopped; one that is down or has exited is started. */
export function actionFor(state: ServiceRow['state']): 'start' | 'stop' {
  return state === 'up' || state === 'starting' ? 'stop' : 'start';
}

export interface GateDeps {
  token(): string | undefined;
  forget(): void;
  ask(): Promise<boolean>;
}

/** Runs a terminal-locked call with the current unlock token. A `locked` refusal means the server ended the token:
 * forget it, ask for an unlock, and retry once if unlocked. A closed sheet gives null; any other error propagates,
 * including the lock refusals an unlock cannot fix (no terminal password set, locked out), so their message is shown. */
function askable(e: ApiError): boolean {
  return e.lockReason !== 'no_password' && e.lockReason !== 'locked_out';
}

export async function runGated<T>(call: (unlock?: string) => Promise<T>, deps: GateDeps): Promise<T | null> {
  try {
    return await call(deps.token());
  } catch (e) {
    if (!isApiError(e, 'locked') || !askable(e)) throw e;
    deps.forget();
    if (!(await deps.ask())) return null;
    return call(deps.token());
  }
}
