# Eyeball Mobile App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a small Expo app in `mobile/` that connects to an eyeball server on the LAN (host, port, token), lists the checks awaiting review, opens a check's instructions, and passes or fails it with a note.

**Architecture:** One fetch-based API client (`src/api.ts`) is the only code that knows about headers, the auth cookie and error mapping. Pure helpers (`src/connection.ts`, `src/review.ts`) hold every rule worth testing. A React context (`src/QueueContext.tsx`) holds the connection and the cached queue. Expo Router screens stay thin: `connect`, `queue`, `check/[id]`. The server is not changed.

**Tech Stack:** Expo SDK 57 (managed, Continuous Native Generation), React Native 0.86, Expo Router, TypeScript, `expo-secure-store`, `expo-build-properties`, Jest with `jest-expo`, EAS Build (cloud).

**Spec:** `docs/superpowers/specs/2026-10-06-mobile-app-design.md`

## Global Constraints

- All app code lives in `mobile/`. Never create or edit `mobile/ios/` or `mobile/android/`; native config goes in `mobile/app.json` and config plugins.
- Expo SDK 57 (`expo ~57.0.x`). Add packages only with `npx expo install` (run inside `mobile/`), then check with `npx expo-doctor`. Before using any Expo API, check the versioned docs at `https://docs.expo.dev/versions/v57.0.0/` rather than trusting memory.
- Bundle ID and Android package: `com.timesxave.eyeball`. EAS owner `antoniobruchidev`. Apple team `3GU4WFPCT2`. `supportsTablet: false`. `ITSAppUsesNonExemptEncryption: false`.
- Every API request sends `Cookie: eyeball_remote=<token>` and `X-Eyeball-Dashboard: 1`. JSON bodies also send `content-type: application/json`.
- Default port `7317`. Request timeout `5000` ms. Queue poll interval `5000` ms, only while the queue screen is focused and the app is in the foreground.
- A fail needs a note with non-whitespace text. A pass sends its note, or `null` when the note is blank.
- No server changes. The routes used are `POST /login`, `GET /api/tasks?status=pending,screened` and `POST /api/tasks/{id}/verdict`.
- `npx eas-cli@latest init`, any `eas build`, and creating anything on EAS or Apple are outward-facing. Each waits for the human's explicit OK. The first build per platform is run by the human with the `!` prefix, because Apple sign-in and keystore generation are interactive.
- Imports use the `@/` alias for `mobile/src/`.
- Deliberate deviation from the spec: the spec puts host and port in AsyncStorage. This plan stores all three fields as one JSON value in `expo-secure-store`. Behaviour is the same with one dependency fewer.

## Review Focus

1. **Host typed sloppily** (`http://192.168.1.5/`, surrounding spaces, `192.168.1.5:7317` in the host field). The scheme, slashes and spaces are stripped. A host containing a port is rejected with "Put the port in the Port field" so it never turns into a broken URL. Owned by Task 2.
2. **Token pasted with a trailing newline or space.** The token is trimmed before it's saved or sent. Owned by Task 2.
3. **Wrong IP or server down, so the request hangs.** After 5s the request is aborted and reported as `Can't reach <host>:<port>`, not an endless spinner. Owned by Task 3.
4. **Double-tapping Pass or Fail.** Both buttons are disabled while a verdict is in flight, so only one request goes out. Owned by Task 4 (pure rule) and Task 6 (ref guard).
5. **The open check gets a verdict elsewhere** (desktop dashboard). The check screen says it is no longer awaiting review and offers "Back to queue" instead of crashing. Owned by Task 4 (pure lookup) and Task 6 (screen).

Also pinned: a server 500 with an HTML body is reported as a server error, not as "token rejected" (Task 3).

---

### Task 1: Scaffold `mobile/` (Expo SDK 57, Expo Router, Jest, native config)

**Files:**
- Create: `mobile/` via the SDK 57 blank TypeScript template
- Create/overwrite: `mobile/app.json`, `mobile/eas.json`, `mobile/jest.config.js`, `mobile/tsconfig.json`, `mobile/app/_layout.tsx`, `mobile/app/index.tsx`
- Modify: `mobile/package.json` (main, scripts)
- Delete: `mobile/App.tsx`, `mobile/index.ts` (template entry, replaced by Expo Router)

**Interfaces:**
- Produces: a buildable Expo Router app with the `@/` alias working in TypeScript, Metro and Jest, and `npm test` / `npm run typecheck` scripts.

- [ ] **Step 1: Create the project from the SDK 57 template**

```bash
cd /media/dev/eyeball_tracker
npx create-expo-app@latest mobile --template blank-typescript@sdk-57 --no-install
test ! -d mobile/.git && echo "no nested repo: ok"
```

Expected: `mobile/` exists and `no nested repo: ok` prints. If `mobile/.git` exists, delete only `mobile/.git`.

- [ ] **Step 2: Install dependencies with SDK-matched versions**

```bash
cd /media/dev/eyeball_tracker/mobile
npm install
npx expo install expo-router react-native-safe-area-context react-native-screens expo-linking expo-constants expo-status-bar expo-secure-store expo-build-properties
npx expo install -- --save-dev jest-expo jest @types/jest
rm -f App.tsx index.ts
```

Then check `package.json`: `expo` must be `~57.0.x`. If it isn't, stop and report it.

- [ ] **Step 3: Point the entry at Expo Router and add scripts**

In `mobile/package.json`, set `"main": "expo-router/entry"` and make `scripts` exactly:

```json
"scripts": {
  "start": "expo start",
  "android": "expo start --android",
  "ios": "expo start --ios",
  "test": "jest",
  "typecheck": "tsc --noEmit"
}
```

- [ ] **Step 4: Write `mobile/app.json`**

Keep the asset paths the template created. Check `mobile/assets/` and adjust the `icon` and `adaptiveIcon` file names if the template uses different ones.

```json
{
  "expo": {
    "name": "Eyeball",
    "slug": "eyeball",
    "owner": "antoniobruchidev",
    "scheme": "eyeball",
    "version": "0.1.0",
    "orientation": "portrait",
    "icon": "./assets/icon.png",
    "userInterfaceStyle": "automatic",
    "ios": {
      "bundleIdentifier": "com.timesxave.eyeball",
      "supportsTablet": false,
      "appleTeamId": "3GU4WFPCT2",
      "infoPlist": {
        "ITSAppUsesNonExemptEncryption": false,
        "NSAppTransportSecurity": { "NSAllowsLocalNetworking": true },
        "NSLocalNetworkUsageDescription": "Eyeball connects to the eyeball server on your local network to show and review checks."
      }
    },
    "android": {
      "package": "com.timesxave.eyeball",
      "adaptiveIcon": {
        "backgroundColor": "#E6F4FE",
        "foregroundImage": "./assets/adaptive-icon.png"
      }
    },
    "plugins": [
      "expo-router",
      "expo-secure-store",
      ["expo-build-properties", { "android": { "usesCleartextTraffic": true } }]
    ],
    "experiments": { "typedRoutes": false }
  }
}
```

Check the `expo-build-properties` page in the SDK 57 docs to confirm `android.usesCleartextTraffic` is still the key name.

- [ ] **Step 5: Write `mobile/eas.json`**

```json
{
  "cli": { "version": ">= 24.0.0", "appVersionSource": "remote" },
  "build": {
    "preview": {
      "distribution": "internal",
      "android": { "buildType": "apk" }
    }
  }
}
```

- [ ] **Step 6: Write `mobile/tsconfig.json` and `mobile/jest.config.js`**

```json
{
  "extends": "expo/tsconfig.base",
  "compilerOptions": {
    "strict": true,
    "types": ["jest", "node"],
    "paths": { "@/*": ["./src/*"] }
  },
  "include": ["**/*.ts", "**/*.tsx", ".expo/types/**/*.ts", "expo-env.d.ts"]
}
```

```js
module.exports = {
  preset: 'jest-expo',
  moduleNameMapper: { '^@/(.*)$': '<rootDir>/src/$1' },
  testPathIgnorePatterns: ['/node_modules/', '/android/', '/ios/'],
};
```

- [ ] **Step 7: Placeholder router screens**

`mobile/app/_layout.tsx`:

```tsx
import { Stack } from 'expo-router';

export default function RootLayout() {
  return <Stack />;
}
```

`mobile/app/index.tsx`:

```tsx
import { Text, View } from 'react-native';

export default function Index() {
  return (
    <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}>
      <Text>Eyeball</Text>
    </View>
  );
}
```

- [ ] **Step 8: Make sure generated and native dirs stay untracked**

Check `mobile/.gitignore` (from the template) lists `node_modules/`, `.expo/`, `dist/`, `/ios` and `/android`. Append whichever are missing:

```
node_modules/
.expo/
dist/
/ios
/android
```

- [ ] **Step 9: Verify**

```bash
cd /media/dev/eyeball_tracker/mobile
npx tsc --noEmit
npx expo-doctor
npx jest --passWithNoTests
npx expo export --platform android --output-dir "$(mktemp -d)"
```

Expected: typecheck clean, expo-doctor reports no problems, jest exits 0, export prints a bundle summary with no errors.

- [ ] **Step 10: Commit**

```bash
cd /media/dev/eyeball_tracker
git add mobile
git status --short mobile | grep -E 'node_modules|\.expo/' && echo "STOP: generated files staged" || true
git commit -m "feat(mobile): scaffold the Expo SDK 57 app with Expo Router and Jest

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Types and connection parsing/storage

**Files:**
- Create: `mobile/src/types.ts`, `mobile/src/connection.ts`
- Test: `mobile/src/connection.test.ts`

**Interfaces:**
- Produces:
  - `types.ts`:
    - `Status`, `Priority`, `Verdict = 'pass' | 'fail'`
    - `Task { id: number; title: string; path: string; what_to_check: string; status: Status; feature: string | null; priority: Priority }`
    - `Counts { pending; screened; passed; failed; archived: number }`
    - `Connection { host: string; port: number; token: string }`
  - `connection.ts`:
    - `DEFAULT_PORT = 7317`
    - `ConnectionInput { host: string; port: string; token: string }`
    - `parseConnection(input: ConnectionInput): { ok: true; conn: Connection } | { ok: false; error: string }`
    - `loadConnection(): Promise<Connection | null>`
    - `saveConnection(conn: Connection): Promise<void>`

- [ ] **Step 1: Write `mobile/src/types.ts`**

```ts
export type Status = 'pending' | 'passed' | 'failed' | 'archived' | 'screened';
export type Priority = 'high' | 'normal' | 'low';
export type Verdict = 'pass' | 'fail';

/** The subset of the server's Task the app reads. */
export interface Task {
  id: number;
  title: string;
  path: string;
  what_to_check: string;
  status: Status;
  feature: string | null;
  priority: Priority;
}

export interface Counts {
  pending: number;
  screened: number;
  passed: number;
  failed: number;
  archived: number;
}

export interface Connection {
  host: string;
  port: number;
  token: string;
}
```

- [ ] **Step 2: Write the failing tests**

`mobile/src/connection.test.ts`:

```ts
import { DEFAULT_PORT, loadConnection, parseConnection, saveConnection } from './connection';

jest.mock('expo-secure-store', () => {
  const store = new Map<string, string>();
  return {
    getItemAsync: jest.fn(async (key: string) => store.get(key) ?? null),
    setItemAsync: jest.fn(async (key: string, value: string) => {
      store.set(key, value);
    }),
  };
});

describe('parseConnection', () => {
  it('accepts a plain IP, port and token', () => {
    expect(parseConnection({ host: '192.168.1.5', port: '7317', token: 'abc' })).toEqual({
      ok: true,
      conn: { host: '192.168.1.5', port: 7317, token: 'abc' },
    });
  });

  it('strips a scheme, trailing slashes and surrounding spaces from the host', () => {
    const r = parseConnection({ host: '  http://192.168.1.5/ ', port: '7317', token: 'abc' });
    expect(r).toEqual({ ok: true, conn: { host: '192.168.1.5', port: 7317, token: 'abc' } });
  });

  it('rejects a host that carries its own port', () => {
    expect(parseConnection({ host: '192.168.1.5:7317', port: '', token: 'abc' })).toEqual({
      ok: false,
      error: 'Put the port in the Port field',
    });
  });

  it('keeps an IPv6 literal, dropping brackets', () => {
    const r = parseConnection({ host: '[fd00::5]', port: '7317', token: 'abc' });
    expect(r).toEqual({ ok: true, conn: { host: 'fd00::5', port: 7317, token: 'abc' } });
  });

  it('defaults a blank port to 7317', () => {
    const r = parseConnection({ host: '10.0.0.2', port: '  ', token: 'abc' });
    expect(r).toEqual({ ok: true, conn: { host: '10.0.0.2', port: DEFAULT_PORT, token: 'abc' } });
  });

  it.each(['0', '65536', '73a', '-1', '7317.5'])('rejects port %p', (port) => {
    expect(parseConnection({ host: '10.0.0.2', port, token: 'abc' })).toEqual({
      ok: false,
      error: 'Port must be a number from 1 to 65535',
    });
  });

  it('trims a pasted token, including a trailing newline', () => {
    const r = parseConnection({ host: '10.0.0.2', port: '7317', token: ' abc\n' });
    expect(r).toEqual({ ok: true, conn: { host: '10.0.0.2', port: 7317, token: 'abc' } });
  });

  it('requires a host and a token', () => {
    expect(parseConnection({ host: ' ', port: '7317', token: 'abc' })).toEqual({ ok: false, error: 'Enter the host IP' });
    expect(parseConnection({ host: '10.0.0.2', port: '7317', token: ' ' })).toEqual({ ok: false, error: 'Enter the token' });
  });

  it('rejects a host with a path or inner spaces', () => {
    expect(parseConnection({ host: '10.0.0.2/x', port: '7317', token: 'abc' })).toEqual({ ok: false, error: 'Host must be an IP address or name' });
    expect(parseConnection({ host: '10.0 .0.2', port: '7317', token: 'abc' })).toEqual({ ok: false, error: 'Host must be an IP address or name' });
  });
});

describe('connection storage', () => {
  it('round-trips a saved connection', async () => {
    const conn = { host: '10.0.0.2', port: 7317, token: 'abc' };
    await saveConnection(conn);
    await expect(loadConnection()).resolves.toEqual(conn);
  });

  it('returns null for a corrupt stored value', async () => {
    const SecureStore = jest.requireMock('expo-secure-store');
    await SecureStore.setItemAsync('eyeball.connection', '{not json');
    await expect(loadConnection()).resolves.toBeNull();
    await SecureStore.setItemAsync('eyeball.connection', JSON.stringify({ host: 'x', port: '7317', token: 'y' }));
    await expect(loadConnection()).resolves.toBeNull();
  });
});
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `cd /media/dev/eyeball_tracker/mobile && npx jest src/connection.test.ts`
Expected: FAIL with "Cannot find module './connection'".

- [ ] **Step 4: Write `mobile/src/connection.ts`**

```ts
import * as SecureStore from 'expo-secure-store';
import type { Connection } from './types';

export const DEFAULT_PORT = 7317;
const KEY = 'eyeball.connection';

export interface ConnectionInput {
  host: string;
  port: string;
  token: string;
}

type Parsed = { ok: true; conn: Connection } | { ok: false; error: string };

export function parseConnection(input: ConnectionInput): Parsed {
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

  return { ok: true, conn: { host, port, token } };
}

export async function loadConnection(): Promise<Connection | null> {
  try {
    const raw = await SecureStore.getItemAsync(KEY);
    if (!raw) return null;
    const c = JSON.parse(raw);
    if (typeof c?.host === 'string' && typeof c?.port === 'number' && typeof c?.token === 'string') {
      return { host: c.host, port: c.port, token: c.token };
    }
    return null;
  } catch {
    return null;
  }
}

export async function saveConnection(conn: Connection): Promise<void> {
  await SecureStore.setItemAsync(KEY, JSON.stringify(conn));
}
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `cd /media/dev/eyeball_tracker/mobile && npx jest src/connection.test.ts && npx tsc --noEmit`
Expected: all tests PASS, typecheck clean.

- [ ] **Step 6: Commit**

```bash
cd /media/dev/eyeball_tracker
git add mobile/src/types.ts mobile/src/connection.ts mobile/src/connection.test.ts
git commit -m "feat(mobile): connection parsing and secure storage

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: API client

**Files:**
- Create: `mobile/src/api.ts`
- Test: `mobile/src/api.test.ts`

**Interfaces:**
- Consumes: `Connection`, `Task`, `Counts`, `Verdict` from `@/types` (Task 2).
- Produces:
  - `TIMEOUT_MS = 5000`
  - `TaskList { tasks: Task[]; counts: Counts }`
  - `ApiErrorKind = 'unreachable' | 'unauthorized' | 'server'`
  - `class ApiError extends Error { kind: ApiErrorKind }`
  - `isApiError(e: unknown, kind?: ApiErrorKind): e is ApiError`
  - `describeError(e: unknown): string`
  - `baseUrl(conn: Connection): string`
  - `connect(conn: Connection): Promise<TaskList>`
  - `listTasks(conn: Connection): Promise<TaskList>`
  - `setVerdict(conn: Connection, id: number, verdict: Verdict, note: string | null): Promise<Task>`

Error mapping, in order:
1. `fetch` throws or the request is aborted after `TIMEOUT_MS` → `unreachable`, message `Can't reach <host>:<port>`.
2. Status 401, or a final `res.url` whose path is `/login` → `unauthorized`, message `Token rejected`.
3. Status not 2xx → `server`, message is the JSON `detail` if present, otherwise `Server error (HTTP <status>)`.
4. Status 2xx but the body isn't JSON → `unauthorized` (it's the login page).

`connect` posts the token to `/login`. A 403 there means `unauthorized`. Otherwise it calls `listTasks` to prove the API answers with that token, and returns the list.

`isApiError` checks `name === 'ApiError'` rather than `instanceof`, so it keeps working whatever Babel does to `Error` subclasses.

- [ ] **Step 1: Write the failing tests**

`mobile/src/api.test.ts`:

```ts
import { ApiError, TIMEOUT_MS, baseUrl, connect, describeError, isApiError, listTasks, setVerdict } from './api';

const conn = { host: '10.0.0.2', port: 7317, token: 'tok' };
const LIST = { tasks: [], counts: { pending: 0, screened: 0, passed: 0, failed: 2, archived: 0 } };

function respond(status: number, body: string, url = 'http://10.0.0.2:7317/api/tasks') {
  return {
    status,
    ok: status >= 200 && status < 300,
    url,
    json: async () => JSON.parse(body),
  } as unknown as Response;
}

const fetchMock = jest.fn();
beforeEach(() => {
  fetchMock.mockReset();
  global.fetch = fetchMock as unknown as typeof fetch;
});
afterEach(() => jest.useRealTimers());

async function kindOf(p: Promise<unknown>) {
  try {
    await p;
  } catch (e) {
    return isApiError(e) ? e.kind : 'not-api-error';
  }
  return 'resolved';
}

describe('baseUrl', () => {
  it('builds http URLs and brackets IPv6', () => {
    expect(baseUrl(conn)).toBe('http://10.0.0.2:7317');
    expect(baseUrl({ ...conn, host: 'fd00::5' })).toBe('http://[fd00::5]:7317');
  });
});

describe('listTasks', () => {
  it('asks for pending+screened with the cookie and dashboard header', async () => {
    fetchMock.mockResolvedValue(respond(200, JSON.stringify(LIST)));
    await expect(listTasks(conn)).resolves.toEqual(LIST);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/tasks?status=pending,screened');
    expect(init.headers).toMatchObject({ cookie: 'eyeball_remote=tok', 'x-eyeball-dashboard': '1' });
  });

  it('maps a 401 to unauthorized', async () => {
    fetchMock.mockResolvedValue(respond(401, 'remote access requires login'));
    expect(await kindOf(listTasks(conn))).toBe('unauthorized');
  });

  it('maps a redirect to /login to unauthorized', async () => {
    fetchMock.mockResolvedValue(respond(200, '<html>', 'http://10.0.0.2:7317/login'));
    expect(await kindOf(listTasks(conn))).toBe('unauthorized');
  });

  it('maps a 200 non-JSON body to unauthorized', async () => {
    fetchMock.mockResolvedValue(respond(200, '<html>login</html>'));
    expect(await kindOf(listTasks(conn))).toBe('unauthorized');
  });

  it('maps a 500 with an HTML body to a server error, not unauthorized', async () => {
    fetchMock.mockResolvedValue(respond(500, '<html>boom</html>'));
    await listTasks(conn).catch((e) => {
      expect(isApiError(e, 'server')).toBe(true);
      expect(e.message).toBe('Server error (HTTP 500)');
    });
    expect.assertions(2);
  });

  it('maps a network failure to unreachable with host:port', async () => {
    fetchMock.mockRejectedValue(new TypeError('Network request failed'));
    await listTasks(conn).catch((e) => {
      expect(isApiError(e, 'unreachable')).toBe(true);
      expect(describeError(e)).toBe("Can't reach 10.0.0.2:7317");
    });
    expect.assertions(2);
  });

  it('aborts a hanging request after the timeout', async () => {
    jest.useFakeTimers();
    fetchMock.mockImplementation(
      (_url: string, init: RequestInit) =>
        new Promise((_resolve, reject) => {
          init.signal?.addEventListener('abort', () => reject(new Error('aborted')));
        }),
    );
    const p = kindOf(listTasks(conn));
    jest.advanceTimersByTime(TIMEOUT_MS);
    expect(await p).toBe('unreachable');
  });
});

describe('setVerdict', () => {
  it('posts the verdict body as JSON', async () => {
    const task = { id: 7, title: 't', path: '/', what_to_check: 'w', status: 'passed', feature: null, priority: 'normal' };
    fetchMock.mockResolvedValue(respond(200, JSON.stringify(task)));
    await expect(setVerdict(conn, 7, 'fail', 'broken')).resolves.toEqual(task);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/tasks/7/verdict');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({
      cookie: 'eyeball_remote=tok',
      'x-eyeball-dashboard': '1',
      'content-type': 'application/json',
    });
    expect(JSON.parse(init.body)).toEqual({ verdict: 'fail', note: 'broken', preview_version: null });
  });

  it('surfaces the server detail', async () => {
    fetchMock.mockResolvedValue(respond(400, JSON.stringify({ detail: 'a fail needs a note' })));
    await setVerdict(conn, 7, 'fail', null).catch((e) => {
      expect(isApiError(e, 'server')).toBe(true);
      expect(e.message).toBe('a fail needs a note');
    });
    expect.assertions(2);
  });
});

describe('connect', () => {
  it('posts the token form to /login, then proves it with the queue', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(200, '<html>dashboard</html>', 'http://10.0.0.2:7317/'))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    await expect(connect(conn)).resolves.toEqual(LIST);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/login');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ 'content-type': 'application/x-www-form-urlencoded' });
    expect(init.body).toBe('token=tok');
  });

  it('url-encodes the token', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, 'wrong token', 'http://10.0.0.2:7317/login'));
    await connect({ ...conn, token: 'a+b&c' }).catch(() => {});
    expect(fetchMock.mock.calls[0][1].body).toBe('token=a%2Bb%26c');
  });

  it('maps a 403 from /login to unauthorized without listing', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, 'wrong token', 'http://10.0.0.2:7317/login'));
    expect(await kindOf(connect(conn))).toBe('unauthorized');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('describeError', () => {
  it('falls back for unknown errors', () => {
    expect(describeError(new Error('x'))).toBe('Something went wrong');
    expect(describeError(new ApiError('server', 'nope'))).toBe('nope');
  });
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /media/dev/eyeball_tracker/mobile && npx jest src/api.test.ts`
Expected: FAIL with "Cannot find module './api'".

- [ ] **Step 3: Write `mobile/src/api.ts`**

```ts
import type { Connection, Counts, Task, Verdict } from './types';

export const TIMEOUT_MS = 5000;

export interface TaskList {
  tasks: Task[];
  counts: Counts;
}

export type ApiErrorKind = 'unreachable' | 'unauthorized' | 'server';

export class ApiError extends Error {
  readonly kind: ApiErrorKind;

  constructor(kind: ApiErrorKind, message: string) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
  }
}

export function isApiError(e: unknown, kind?: ApiErrorKind): e is ApiError {
  if (typeof e !== 'object' || e === null) return false;
  const err = e as { name?: unknown; kind?: unknown };
  return err.name === 'ApiError' && (kind === undefined || err.kind === kind);
}

export function describeError(e: unknown): string {
  return isApiError(e) ? e.message : 'Something went wrong';
}

export function baseUrl(conn: Connection): string {
  const host = conn.host.includes(':') ? `[${conn.host}]` : conn.host;
  return `http://${host}:${conn.port}`;
}

function apiHeaders(conn: Connection, json: boolean): Record<string, string> {
  const headers: Record<string, string> = {
    cookie: `eyeball_remote=${conn.token}`,
    'x-eyeball-dashboard': '1',
  };
  if (json) headers['content-type'] = 'application/json';
  return headers;
}

async function send(conn: Connection, path: string, init: RequestInit): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    return await fetch(`${baseUrl(conn)}${path}`, { ...init, signal: controller.signal });
  } catch {
    throw new ApiError('unreachable', `Can't reach ${conn.host}:${conn.port}`);
  } finally {
    clearTimeout(timer);
  }
}

// RN's URL polyfill doesn't implement `pathname`, so match the string.
function landedOnLogin(url: string | undefined): boolean {
  return !!url && /^[a-z]+:\/\/[^/]+\/login(?:[?#]|$)/i.test(url);
}

async function parse<T>(res: Response): Promise<T> {
  if (res.status === 401 || landedOnLogin(res.url)) {
    throw new ApiError('unauthorized', 'Token rejected');
  }
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json())?.detail;
    } catch {
      detail = undefined;
    }
    throw new ApiError('server', typeof detail === 'string' ? detail : `Server error (HTTP ${res.status})`);
  }
  try {
    return (await res.json()) as T;
  } catch {
    // A 2xx that isn't JSON is the login page served after a redirect.
    throw new ApiError('unauthorized', 'Token rejected');
  }
}

export async function listTasks(conn: Connection): Promise<TaskList> {
  const res = await send(conn, '/api/tasks?status=pending,screened', {
    headers: apiHeaders(conn, false),
  });
  return parse<TaskList>(res);
}

export async function setVerdict(
  conn: Connection,
  id: number,
  verdict: Verdict,
  note: string | null,
): Promise<Task> {
  const res = await send(conn, `/api/tasks/${id}/verdict`, {
    method: 'POST',
    headers: apiHeaders(conn, true),
    body: JSON.stringify({ verdict, note, preview_version: null }),
  });
  return parse<Task>(res);
}

export async function connect(conn: Connection): Promise<TaskList> {
  const res = await send(conn, '/login', {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: `token=${encodeURIComponent(conn.token)}`,
  });
  if (res.status === 403) throw new ApiError('unauthorized', 'Token rejected');
  return listTasks(conn);
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /media/dev/eyeball_tracker/mobile && npx jest src/api.test.ts && npx tsc --noEmit`
Expected: all PASS, typecheck clean.

- [ ] **Step 5: Commit**

```bash
cd /media/dev/eyeball_tracker
git add mobile/src/api.ts mobile/src/api.test.ts
git commit -m "feat(mobile): API client — cookie auth, timeout, typed errors

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Review rules (pure helpers)

**Files:**
- Create: `mobile/src/review.ts`
- Test: `mobile/src/review.test.ts`

**Interfaces:**
- Consumes: `TaskList` from `@/api` (Task 3), `Task` from `@/types`.
- Produces:
  - `headerLine(list: TaskList): string`
  - `findTask(list: TaskList, id: number): Task | undefined`
  - `verdictButtons(state: { note: string; busy: boolean }): { pass: boolean; fail: boolean }` (true means enabled)
  - `notePayload(note: string): string | null`

- [ ] **Step 1: Write the failing tests**

`mobile/src/review.test.ts`:

```ts
import { findTask, headerLine, notePayload, verdictButtons } from './review';
import type { TaskList } from './api';

const task = (id: number) => ({
  id,
  title: `t${id}`,
  path: '/',
  what_to_check: 'w',
  status: 'pending' as const,
  feature: null,
  priority: 'normal' as const,
});

const list = (ids: number[], failed = 0): TaskList => ({
  tasks: ids.map(task),
  counts: { pending: ids.length, screened: 0, passed: 9, failed, archived: 3 },
});

describe('headerLine', () => {
  it('counts what is listed', () => {
    expect(headerLine(list([1, 2]))).toBe('2 awaiting review');
  });
  it('appends failed only when there are some', () => {
    expect(headerLine(list([1], 3))).toBe('1 awaiting review · 3 failed');
    expect(headerLine(list([], 0))).toBe('0 awaiting review');
  });
});

describe('findTask', () => {
  it('finds a listed task and misses one that left the queue', () => {
    expect(findTask(list([1, 2]), 2)?.id).toBe(2);
    expect(findTask(list([1]), 2)).toBeUndefined();
  });
});

describe('verdictButtons', () => {
  it('fail needs a note with real text; pass never does', () => {
    expect(verdictButtons({ note: '', busy: false })).toEqual({ pass: true, fail: false });
    expect(verdictButtons({ note: ' \n ', busy: false })).toEqual({ pass: true, fail: false });
    expect(verdictButtons({ note: 'broken', busy: false })).toEqual({ pass: true, fail: true });
  });
  it('disables both while a verdict is in flight', () => {
    expect(verdictButtons({ note: 'broken', busy: true })).toEqual({ pass: false, fail: false });
  });
});

describe('notePayload', () => {
  it('sends a trimmed note, or null when blank', () => {
    expect(notePayload('  looks good \n')).toBe('looks good');
    expect(notePayload('   ')).toBeNull();
  });
});
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /media/dev/eyeball_tracker/mobile && npx jest src/review.test.ts`
Expected: FAIL with "Cannot find module './review'".

- [ ] **Step 3: Write `mobile/src/review.ts`**

```ts
import type { TaskList } from './api';
import type { Task } from './types';

export function headerLine(list: TaskList): string {
  const awaiting = `${list.tasks.length} awaiting review`;
  return list.counts.failed > 0 ? `${awaiting} · ${list.counts.failed} failed` : awaiting;
}

export function findTask(list: TaskList, id: number): Task | undefined {
  return list.tasks.find((t) => t.id === id);
}

/** Which verdict buttons are enabled. Mirrors the server: a fail needs a note. */
export function verdictButtons({ note, busy }: { note: string; busy: boolean }): {
  pass: boolean;
  fail: boolean;
} {
  if (busy) return { pass: false, fail: false };
  return { pass: true, fail: note.trim().length > 0 };
}

export function notePayload(note: string): string | null {
  const trimmed = note.trim();
  return trimmed ? trimmed : null;
}
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd /media/dev/eyeball_tracker/mobile && npx jest && npx tsc --noEmit`
Expected: all suites PASS, typecheck clean.

- [ ] **Step 5: Commit**

```bash
cd /media/dev/eyeball_tracker
git add mobile/src/review.ts mobile/src/review.test.ts
git commit -m "feat(mobile): review rules — header line, fail needs a note, busy lock

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Queue context, theme, root layout and the Connect screen

**Files:**
- Create: `mobile/src/QueueContext.tsx`, `mobile/src/theme.ts`, `mobile/app/connect.tsx`
- Modify (replace): `mobile/app/_layout.tsx`, `mobile/app/index.tsx`
- Create (temporary): `mobile/app/queue.tsx` stub, so `/queue` resolves until Task 6

**Interfaces:**
- Consumes: `connect`, `listTasks`, `isApiError`, `describeError`, `TaskList` (Task 3); `parseConnection`, `loadConnection`, `saveConnection`, `DEFAULT_PORT` (Task 2).
- Produces:
  - `useQueue(): QueueState`, where `QueueState` is `{ ready: boolean; conn: Connection | null; list: TaskList | null; error: string | null; rejected: boolean; refresh(): Promise<void>; adopt(conn: Connection, list: TaskList): Promise<void>; markRejected(): void }`
  - `QueueProvider`
  - `useColors(): Colors` with keys `page, card, text, muted, border, pass, fail, error, disabled, onAccent`
  - Route `/connect` accepting the optional param `reason=rejected`

These are screens. They're checked with typecheck, an export build, and on-device eyeball checks in Task 8, not with Jest.

- [ ] **Step 1: Write `mobile/src/theme.ts`**

```ts
import { useColorScheme } from 'react-native';

const light = {
  page: '#ffffff',
  card: '#f3f5f7',
  text: '#111418',
  muted: '#5b6470',
  border: '#d9dde3',
  pass: '#1f8a4c',
  fail: '#c0392b',
  error: '#b3261e',
  disabled: '#9aa3ad',
  onAccent: '#ffffff',
};

export type Colors = typeof light;

const dark: Colors = {
  page: '#0f1215',
  card: '#1a1f24',
  text: '#e8ebee',
  muted: '#9aa3ad',
  border: '#2c333a',
  pass: '#2ea164',
  fail: '#e05545',
  error: '#ff8a80',
  disabled: '#4a525a',
  onAccent: '#ffffff',
};

export function useColors(): Colors {
  return useColorScheme() === 'dark' ? dark : light;
}
```

- [ ] **Step 2: Write `mobile/src/QueueContext.tsx`**

```tsx
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { describeError, isApiError, listTasks, type TaskList } from './api';
import { loadConnection, saveConnection } from './connection';
import type { Connection } from './types';

interface QueueState {
  ready: boolean;
  conn: Connection | null;
  list: TaskList | null;
  error: string | null;
  rejected: boolean;
  refresh: () => Promise<void>;
  adopt: (conn: Connection, list: TaskList) => Promise<void>;
  markRejected: () => void;
}

const QueueContext = createContext<QueueState | null>(null);

export function QueueProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [conn, setConn] = useState<Connection | null>(null);
  const [list, setList] = useState<TaskList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rejected, setRejected] = useState(false);
  const current = useRef<Connection | null>(null);
  const inFlight = useRef(false);

  useEffect(() => {
    loadConnection().then((saved) => {
      current.current = saved;
      setConn(saved);
      setReady(true);
    });
  }, []);

  const refresh = useCallback(async () => {
    if (!conn || inFlight.current) return;
    inFlight.current = true;
    try {
      const next = await listTasks(conn);
      // A reply for a connection the user has since replaced is dropped.
      if (current.current !== conn) return;
      setList(next);
      setError(null);
    } catch (e) {
      if (current.current !== conn) return;
      if (isApiError(e, 'unauthorized')) setRejected(true);
      else setError(describeError(e));
    } finally {
      inFlight.current = false;
    }
  }, [conn]);

  const adopt = useCallback(async (next: Connection, nextList: TaskList) => {
    await saveConnection(next);
    current.current = next;
    setConn(next);
    setList(nextList);
    setError(null);
    setRejected(false);
  }, []);

  const markRejected = useCallback(() => setRejected(true), []);

  const value = useMemo(
    () => ({ ready, conn, list, error, rejected, refresh, adopt, markRejected }),
    [ready, conn, list, error, rejected, refresh, adopt, markRejected],
  );

  return <QueueContext.Provider value={value}>{children}</QueueContext.Provider>;
}

export function useQueue(): QueueState {
  const state = useContext(QueueContext);
  if (!state) throw new Error('useQueue must be used inside QueueProvider');
  return state;
}
```

- [ ] **Step 3: Replace `mobile/app/_layout.tsx`**

```tsx
import { Stack } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { QueueProvider } from '@/QueueContext';
import { useColors } from '@/theme';

export default function RootLayout() {
  const colors = useColors();
  return (
    <QueueProvider>
      <StatusBar style="auto" />
      <Stack
        screenOptions={{
          headerStyle: { backgroundColor: colors.page },
          headerTintColor: colors.text,
          contentStyle: { backgroundColor: colors.page },
        }}
      >
        <Stack.Screen name="index" options={{ headerShown: false }} />
        <Stack.Screen name="connect" options={{ title: 'Connect' }} />
        <Stack.Screen name="queue" options={{ title: 'Eyeball' }} />
        <Stack.Screen name="check/[id]" options={{ title: 'Check' }} />
      </Stack>
    </QueueProvider>
  );
}
```

- [ ] **Step 4: Replace `mobile/app/index.tsx`**

```tsx
import { Redirect } from 'expo-router';
import { useQueue } from '@/QueueContext';

export default function Index() {
  const { ready, conn } = useQueue();
  if (!ready) return null;
  return <Redirect href={conn ? '/queue' : '/connect'} />;
}
```

- [ ] **Step 5: Write `mobile/app/connect.tsx`**

```tsx
import { router, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
} from 'react-native';
import { connect, describeError, isApiError } from '@/api';
import { DEFAULT_PORT, parseConnection } from '@/connection';
import { useQueue } from '@/QueueContext';
import { useColors } from '@/theme';

export default function ConnectScreen() {
  const colors = useColors();
  const { conn, adopt } = useQueue();
  const { reason } = useLocalSearchParams<{ reason?: string }>();
  const [host, setHost] = useState(conn?.host ?? '');
  const [port, setPort] = useState(String(conn?.port ?? DEFAULT_PORT));
  const [token, setToken] = useState(conn?.token ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(
    reason === 'rejected' ? 'Token rejected — re-enter it' : null,
  );

  async function onConnect() {
    const parsed = parseConnection({ host, port, token });
    if (!parsed.ok) {
      setError(parsed.error);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const list = await connect(parsed.conn);
      await adopt(parsed.conn, list);
      if (router.canGoBack()) router.back();
      else router.replace('/queue');
    } catch (e) {
      setError(isApiError(e, 'unauthorized') ? 'Wrong token' : describeError(e));
    } finally {
      setBusy(false);
    }
  }

  const input = [styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }];
  const label = [styles.label, { color: colors.muted }];

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <Text style={label}>Host IP</Text>
        <TextInput
          style={input}
          value={host}
          onChangeText={setHost}
          placeholder="192.168.1.20"
          placeholderTextColor={colors.disabled}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType={Platform.OS === 'ios' ? 'numbers-and-punctuation' : 'default'}
        />
        <Text style={label}>Port</Text>
        <TextInput
          style={input}
          value={port}
          onChangeText={setPort}
          placeholder={String(DEFAULT_PORT)}
          placeholderTextColor={colors.disabled}
          keyboardType="number-pad"
        />
        <Text style={label}>Token</Text>
        <TextInput
          style={input}
          value={token}
          onChangeText={setToken}
          placeholder="from .eyeball/remote_token"
          placeholderTextColor={colors.disabled}
          autoCapitalize="none"
          autoCorrect={false}
          secureTextEntry
        />
        {error && <Text style={[styles.error, { color: colors.error }]}>{error}</Text>}
        <Pressable
          onPress={onConnect}
          disabled={busy}
          style={[styles.button, { backgroundColor: busy ? colors.disabled : colors.pass }]}
          accessibilityRole="button"
        >
          {busy ? (
            <ActivityIndicator color={colors.onAccent} />
          ) : (
            <Text style={[styles.buttonText, { color: colors.onAccent }]}>Connect</Text>
          )}
        </Pressable>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  body: { padding: 16, gap: 6 },
  label: { fontSize: 13, marginTop: 10 },
  input: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 10, fontSize: 16 },
  error: { marginTop: 12, fontSize: 14 },
  button: { marginTop: 20, borderRadius: 8, paddingVertical: 14, alignItems: 'center' },
  buttonText: { fontSize: 16, fontWeight: '600' },
});
```

- [ ] **Step 6: Temporary `mobile/app/queue.tsx` stub (replaced in Task 6)**

```tsx
import { Text } from 'react-native';

export default function QueueScreen() {
  return <Text>Queue</Text>;
}
```

- [ ] **Step 7: Verify**

```bash
cd /media/dev/eyeball_tracker/mobile
npx tsc --noEmit
npx jest
npx expo export --platform ios --output-dir "$(mktemp -d)"
```

Expected: typecheck clean, all tests pass, export succeeds.

- [ ] **Step 8: Commit**

```bash
cd /media/dev/eyeball_tracker
git add mobile/src/QueueContext.tsx mobile/src/theme.ts mobile/app
git commit -m "feat(mobile): connect screen, queue context and theme

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Queue and Check screens

**Files:**
- Modify (replace): `mobile/app/queue.tsx`
- Create: `mobile/app/check/[id].tsx`

**Interfaces:**
- Consumes: `useQueue` (Task 5), `useColors` (Task 5), `headerLine`, `findTask`, `verdictButtons`, `notePayload` (Task 4), `setVerdict`, `isApiError`, `describeError` (Task 3), `Verdict` (Task 2).
- Produces: routes `/queue` and `/check/[id]`.

Behaviour this task must deliver:
- **Queue screen:**
  - Polls every 5s, but only while it's focused (`useFocusEffect`) and the app is active (`AppState`). It also refreshes once on focus.
  - Pull-to-refresh calls the same `refresh`.
  - If there's no connection, or the server rejected the token, it redirects to `/connect` (with `reason=rejected` for a rejected token).
  - A network error shows a banner above the list and keeps showing the last data.
- **Check screen:**
  - Refreshes the queue once when it gains focus. The queue doesn't poll while a check is open, so without this a check passed on the desktop meanwhile would still look open, and a verdict from the phone would overwrite it.
  - Reads the task from the cached list. If the list has loaded and the task isn't in it, shows "This check is no longer awaiting review." with a Back to queue button.
  - A ref guards against a double tap in the same frame. `verdictButtons` drives the disabled state.
  - On success it goes back first, then refreshes, so the "no longer awaiting" message never flashes.
  - On `unauthorized` it calls `markRejected()` and goes back; the queue then redirects to Connect.
  - Any other error is shown inline and the note is kept.

- [ ] **Step 1: Replace `mobile/app/queue.tsx`**

```tsx
import { Redirect, router, Stack, useFocusEffect } from 'expo-router';
import { useCallback, useState } from 'react';
import { ActivityIndicator, AppState, FlatList, Pressable, RefreshControl, StyleSheet, Text, View } from 'react-native';
import { useQueue } from '@/QueueContext';
import { headerLine } from '@/review';
import { useColors } from '@/theme';

const POLL_MS = 5000;

export default function QueueScreen() {
  const colors = useColors();
  const { conn, list, error, rejected, refresh } = useQueue();
  const [pulling, setPulling] = useState(false);

  useFocusEffect(
    useCallback(() => {
      refresh();
      let timer: ReturnType<typeof setInterval> | null = setInterval(refresh, POLL_MS);
      const sub = AppState.addEventListener('change', (state) => {
        if (timer) clearInterval(timer);
        timer = null;
        if (state === 'active') {
          refresh();
          timer = setInterval(refresh, POLL_MS);
        }
      });
      return () => {
        if (timer) clearInterval(timer);
        sub.remove();
      };
    }, [refresh]),
  );

  const onPull = useCallback(async () => {
    setPulling(true);
    await refresh();
    setPulling(false);
  }, [refresh]);

  if (rejected) return <Redirect href={{ pathname: '/connect', params: { reason: 'rejected' } }} />;
  if (!conn) return <Redirect href="/connect" />;

  return (
    <>
      <Stack.Screen
        options={{
          headerRight: () => (
            <Pressable
              onPress={() => router.push('/connect')}
              accessibilityRole="button"
              accessibilityLabel="Connection settings"
              hitSlop={12}
            >
              <Text style={{ color: colors.text, fontSize: 22 }}>⚙</Text>
            </Pressable>
          ),
        }}
      />
      <FlatList
        data={list?.tasks ?? []}
        keyExtractor={(t) => String(t.id)}
        refreshControl={<RefreshControl refreshing={pulling} onRefresh={onPull} />}
        ListHeaderComponent={
          <View>
            {error && <Text style={[styles.banner, { color: colors.error, borderColor: colors.error }]}>{error}</Text>}
            {list && <Text style={[styles.header, { color: colors.muted }]}>{headerLine(list)}</Text>}
          </View>
        }
        ListEmptyComponent={
          list ? (
            <Text style={[styles.empty, { color: colors.muted }]}>Nothing awaiting review.</Text>
          ) : (
            <ActivityIndicator style={styles.empty} />
          )
        }
        renderItem={({ item }) => (
          <Pressable
            onPress={() => router.push({ pathname: '/check/[id]', params: { id: String(item.id) } })}
            style={[styles.row, { borderColor: colors.border }]}
            accessibilityRole="button"
          >
            <Text style={[styles.id, { color: colors.muted }]}>#{item.id}</Text>
            <Text style={[styles.title, { color: colors.text }]} numberOfLines={2}>
              {item.title}
            </Text>
            {item.priority !== 'normal' && (
              <Text style={[styles.priority, { color: item.priority === 'high' ? colors.fail : colors.muted }]}>
                {item.priority}
              </Text>
            )}
          </Pressable>
        )}
      />
    </>
  );
}

const styles = StyleSheet.create({
  banner: { margin: 16, marginBottom: 0, padding: 10, borderWidth: 1, borderRadius: 8, fontSize: 14 },
  header: { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 6, fontSize: 13 },
  empty: { padding: 32, textAlign: 'center', fontSize: 15 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 16,
    paddingVertical: 14,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  id: { fontSize: 13, fontVariant: ['tabular-nums'], minWidth: 36 },
  title: { flex: 1, fontSize: 16 },
  priority: { fontSize: 12, fontWeight: '600', textTransform: 'uppercase' },
});
```

- [ ] **Step 2: Write `mobile/app/check/[id].tsx`**

```tsx
import { router, Stack, useFocusEffect, useLocalSearchParams } from 'expo-router';
import { useCallback, useRef, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { describeError, isApiError, setVerdict } from '@/api';
import { useQueue } from '@/QueueContext';
import { findTask, notePayload, verdictButtons } from '@/review';
import { useColors } from '@/theme';
import type { Verdict } from '@/types';

export default function CheckScreen() {
  const colors = useColors();
  const { id } = useLocalSearchParams<{ id: string }>();
  const { conn, list, refresh, markRejected } = useQueue();
  const task = list ? findTask(list, Number(id)) : undefined;
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sending = useRef(false);
  const buttons = verdictButtons({ note, busy });

  // The queue stops polling while this screen is up; check it's still open.
  useFocusEffect(
    useCallback(() => {
      refresh();
    }, [refresh]),
  );

  async function submit(verdict: Verdict) {
    if (!conn || !task || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      await setVerdict(conn, task.id, verdict, notePayload(note));
      router.back();
      refresh();
    } catch (e) {
      if (isApiError(e, 'unauthorized')) {
        markRejected();
        router.back();
        return;
      }
      setError(describeError(e));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  const title = <Stack.Screen options={{ title: `#${id}` }} />;

  if (!list) {
    return (
      <>
        {title}
        <ActivityIndicator style={{ marginTop: 32 }} />
      </>
    );
  }

  if (!task) {
    return (
      <>
        {title}
        <View style={styles.body}>
          <Text style={[styles.what, { color: colors.text }]}>This check is no longer awaiting review.</Text>
          <Pressable
            onPress={() => router.back()}
            style={[styles.button, { backgroundColor: colors.card, borderColor: colors.border, borderWidth: 1 }]}
            accessibilityRole="button"
          >
            <Text style={[styles.buttonText, { color: colors.text }]}>Back to queue</Text>
          </Pressable>
        </View>
      </>
    );
  }

  return (
    <>
      {title}
      <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <Text style={[styles.title, { color: colors.text }]}>{task.title}</Text>
          <Text style={[styles.meta, { color: colors.muted }]} selectable>
            {task.path}
            {task.feature ? ` · ${task.feature}` : ''}
          </Text>
          <Text style={[styles.what, { color: colors.text }]} selectable>
            {task.what_to_check}
          </Text>
          <TextInput
            style={[styles.note, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }]}
            value={note}
            onChangeText={setNote}
            placeholder="Note (required to fail)"
            placeholderTextColor={colors.disabled}
            multiline
            textAlignVertical="top"
          />
          {error && <Text style={[styles.error, { color: colors.error }]}>{error}</Text>}
          <View style={styles.buttons}>
            <Pressable
              onPress={() => submit('fail')}
              disabled={!buttons.fail}
              style={[styles.button, styles.half, { backgroundColor: buttons.fail ? colors.fail : colors.disabled }]}
              accessibilityRole="button"
              accessibilityState={{ disabled: !buttons.fail }}
            >
              <Text style={[styles.buttonText, { color: colors.onAccent }]}>Fail</Text>
            </Pressable>
            <Pressable
              onPress={() => submit('pass')}
              disabled={!buttons.pass}
              style={[styles.button, styles.half, { backgroundColor: buttons.pass ? colors.pass : colors.disabled }]}
              accessibilityRole="button"
              accessibilityState={{ disabled: !buttons.pass }}
            >
              {busy ? (
                <ActivityIndicator color={colors.onAccent} />
              ) : (
                <Text style={[styles.buttonText, { color: colors.onAccent }]}>Pass</Text>
              )}
            </Pressable>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </>
  );
}

const styles = StyleSheet.create({
  body: { padding: 16, gap: 12 },
  title: { fontSize: 20, fontWeight: '600' },
  meta: { fontSize: 13 },
  what: { fontSize: 16, lineHeight: 23 },
  note: { minHeight: 96, borderWidth: 1, borderRadius: 8, padding: 12, fontSize: 16 },
  error: { fontSize: 14 },
  buttons: { flexDirection: 'row', gap: 12 },
  button: { borderRadius: 8, paddingVertical: 14, alignItems: 'center' },
  half: { flex: 1 },
  buttonText: { fontSize: 16, fontWeight: '600' },
});
```

- [ ] **Step 3: Verify**

```bash
cd /media/dev/eyeball_tracker/mobile
npx tsc --noEmit
npx jest
npx expo export --platform android --output-dir "$(mktemp -d)"
npx expo export --platform ios --output-dir "$(mktemp -d)"
```

Expected: typecheck clean, all tests pass, both exports succeed.

- [ ] **Step 4: Commit**

```bash
cd /media/dev/eyeball_tracker
git add mobile/app
git commit -m "feat(mobile): queue with polling and the check screen with pass/fail

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Document the mobile app

**Files:**
- Modify: `README.md` (new `## Mobile app` section, inserted directly before `## The terminal`)

- [ ] **Step 1: Insert the README section before `## The terminal`**

````markdown
## Mobile app

`mobile/` is a small Expo app for clearing the queue from a phone on the
same LAN. It does three things: lists the checks awaiting review (pending
and screened), opens one to read what to check, and passes or fails it
with a note. A fail needs a note, the same rule as the dashboard.

To connect it:

1. Serve with `eyeball serve --host 0.0.0.0`, which turns on the token.
2. In the app, enter the dev box's LAN IP, the port (7317 unless serve fell
   back to another one), and the token from `.eyeball/remote_token`.

The app talks plain HTTP, so the token crosses the LAN unencrypted. Use it
on a network you trust. On iOS, enter an IP address or a `.local` name; a
fully-qualified hostname is blocked by App Transport Security.

Development (inside `mobile/`): `npm test`, `npm run typecheck`. Builds go
through EAS (`npx eas-cli@latest build --profile preview`), using internal
distribution: an ad-hoc build for registered iPhones and an APK for
Android.
````

- [ ] **Step 2: Commit**

```bash
cd /media/dev/eyeball_tracker
git add README.md
git commit -m "docs: mobile app section

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: EAS project, first builds, on-device checks (human-gated)

Nothing in this task runs without the human's explicit OK at each gate.

**Files:**
- Modify: `mobile/app.json` (`extra.eas.projectId`, written by `eas init`)

- [ ] **Step 1: GATE: ask the human before creating the EAS project**

Ask: "OK to run `npx eas-cli@latest init` in `mobile/`? It creates an EAS project `@antoniobruchidev/eyeball` and writes its projectId into app.json." On yes:

```bash
cd /media/dev/eyeball_tracker/mobile
npx eas-cli@latest init --non-interactive --force
grep -n projectId app.json
```

Expected: `app.json` has `extra.eas.projectId`. Commit:

```bash
cd /media/dev/eyeball_tracker
git add mobile/app.json
git commit -m "chore(mobile): link the EAS project

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 2: GATE: the human runs the first builds**

The first iOS build needs an Apple sign-in, and the first Android build generates a keystore. Both are interactive, so ask the human to run:

```
! cd /media/dev/eyeball_tracker/mobile && npx eas-cli@latest build --platform all --profile preview
```

Then poll each build until it's finished (the free-tier queue can take an hour or more):

```bash
cd /media/dev/eyeball_tracker/mobile && npx eas-cli@latest build:list --limit 2 --json --non-interactive
```

Report each build's status and its page URL. Installing works like this: on iOS, open the build page on a computer and scan the QR code with the iPhone (Developer Mode must be on); on Android, download the APK from the build page.

- [ ] **Step 3: File eyeball checks for on-device behaviour**

Use the eyeball skill / `create_eyeball` and set the feature to `mobile`. Each check is one observable outcome:

1. "Connect with the right token lands on the queue". Serve with `--host 0.0.0.0`, enter IP, 7317 and the token. iOS asks for Local Network permission once; after allowing it the queue shows.
2. "Wrong token says 'Wrong token'": enter a wrong token and Connect. The message appears and you stay on Connect.
3. "Unreachable host says so within ~5s": enter an unused LAN IP. "Can't reach <ip>:7317" appears within about 5 seconds.
4. "Queue refreshes on its own": file a new check from the desktop. It appears on the phone within about 5s without pulling.
5. "A check passed on the desktop shows as gone on the phone": pass a check on the desktop, then within a second or two (before the next poll) tap that same row on the phone. The check screen says "This check is no longer awaiting review." and offers Back to queue.
6. "Fail stays disabled until there's a note": open a check. Fail is greyed out until you type something; Pass works with an empty note.
7. "A verdict from the phone shows on the dashboard": pass one check with a note. It leaves the phone queue, and the desktop dashboard shows it passed with that note.
8. "Restart remembers the connection": kill and reopen the app. It opens straight on the queue.
9. "Token rotation sends you back to Connect": delete `.eyeball/remote_token` and restart serve. Within about 5s the app shows Connect with "Token rejected — re-enter it".

- [ ] **Step 4: Update memory**

Update `mobile-app-followup.md` in the project memory: mark the app built, list the filed eyeball check ids, and note the iOS cookie-header result once check 1 passes.
