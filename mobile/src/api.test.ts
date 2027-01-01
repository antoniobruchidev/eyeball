import { answerQuestion, getChat, hideQuestion, sendText, ApiError, TIMEOUT_MS, baseUrl, connect, describeError, getConfig, identityOf, isApiError, declarationOf, listTasks, listTerminalSessions, roleOf, rolesOf, sendVoiceClip, setVerdict, terminalFlagsOf, sameFlags, VoiceUploadError, registerPush, unregisterPush, listInbox, getInboxItem, dismissInboxItem, setDeviceListener, setSchemeListener, resetDeviceGate, listDevices, getRoom, roomUnread, sendRoomMessage, sendRoomVoice, roomAudioSource, deleteRoomMessage, markRoomRead, clearRoom, unlockTerminal, lockTerminal, UnlockRefused, openTerminalSession, closeTerminalSession, terminalTicket, terminalSocketUrl, terminalSocketHeaders, terminalLockOf, listServices, startService, stopService, serviceLogs } from './api';

const conn = { host: '10.0.0.2', port: 7317, token: 'tok', secure: false };
const LIST = { tasks: [], counts: { pending: 0, screened: 0, passed: 0, failed: 2, archived: 0 } };

function respond(status: number, body: string, url = 'http://10.0.0.2:7317/api/tasks', headers: Record<string, string> = {}) {
  return {
    status,
    ok: status >= 200 && status < 300,
    url,
    headers: { get: (k: string) => headers[k.toLowerCase()] ?? null },
    clone() { return this; },
    json: async () => JSON.parse(body),
  } as unknown as Response;
}

const fetchMock = jest.fn();
beforeEach(() => {
  fetchMock.mockReset();
  resetDeviceGate();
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
      expect(e.message).toBe('Something went wrong on the computer (HTTP 500)');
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
    await expect(connect(conn)).resolves.toEqual({ conn, list: LIST });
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

describe('cookie handling', () => {
  // Without this, iOS NSURLSession and Android's OkHttp jar merge or replace
  // the hand-set Cookie with whatever /login stored, so it's not deterministic.
  it('opts every request out of the platform cookie jars', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(200, '<html>dashboard</html>', 'http://10.0.0.2:7317/'))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST)))
      .mockResolvedValueOnce(respond(200, JSON.stringify({ id: 7 })));
    await connect(conn);
    await setVerdict(conn, 7, 'pass', null);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    for (const [, init] of fetchMock.mock.calls) expect(init.credentials).toBe('omit');
  });
});

describe('describeError', () => {
  it('falls back for unknown errors', () => {
    expect(describeError(new Error('x'))).toBe('Something went wrong');
    expect(describeError(new ApiError('server', 'nope'))).toBe('nope');
  });
});

describe('getConfig', () => {
  it('reads /api/config with the cookie', async () => {
    fetchMock.mockResolvedValue(respond(200, JSON.stringify({ role: 'tester' }), 'http://10.0.0.2:7317/api/config'));
    expect(await getConfig(conn)).toEqual({ role: 'tester' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/config');
    expect(init.headers.cookie).toBe('eyeball_remote=tok');
  });
});

describe('identityOf', () => {
  it('reads the server id and project', () => {
    expect(identityOf({ server_id: '0123456789abcdef', project: 'alpha', role: 'owner' }))
      .toEqual({ id: '0123456789abcdef', project: 'alpha' });
  });
  it('is null when either is missing or not a string (an older server)', () => {
    expect(identityOf({ role: 'owner' })).toBeNull();
    expect(identityOf({ server_id: '0123456789abcdef' })).toBeNull();
    expect(identityOf({ project: 'alpha' })).toBeNull();
    expect(identityOf({ server_id: 12, project: 'alpha' })).toBeNull();
    expect(identityOf({ server_id: '0123456789abcdef', project: null })).toBeNull();
    expect(identityOf(null)).toBeNull();
  });
});

describe('roleOf', () => {
  it('is tester only when the server says so', () => {
    expect(roleOf({ role: 'tester' })).toBe('tester');
    expect(roleOf({ role: 'owner' })).toBe('owner');
    expect(roleOf({})).toBe('owner'); // an older server
    expect(roleOf(null)).toBe('owner');
    expect(roleOf({ role: 42 })).toBe('owner');
  });
});

describe('rolesOf', () => {
  it('reads the declared roles', () => {
    expect(rolesOf({ roles: ['guest', 'admin'] })).toEqual(['guest', 'admin']);
  });
  it('treats a missing or malformed list as none', () => {
    expect(rolesOf({})).toEqual([]);
    expect(rolesOf(null)).toEqual([]);
    expect(rolesOf({ roles: 'admin' })).toEqual([]);
    expect(rolesOf({ roles: ['ok', 3] })).toEqual(['ok']);
  });
});

describe('declarationOf', () => {
  it('reads tiers, roles and duties', () => {
    expect(declarationOf({ tiers: ['free', 'pro'], roles: ['admin'], duties: { bookings: 'free', coaching: null } })).toEqual({
      tiers: ['free', 'pro'], roles: ['admin'], duties: { bookings: 'free', coaching: null },
    });
  });
  it('treats missing or malformed fields as an empty declaration', () => {
    const none = { tiers: [], roles: [], duties: {} };
    expect(declarationOf({})).toEqual(none);
    expect(declarationOf(null)).toEqual(none);
    expect(declarationOf({ tiers: 'free', roles: 3, duties: ['x'] })).toEqual(none);
    expect(declarationOf({ tiers: ['free', 1], duties: { a: 'free', b: 2 } })).toEqual({
      tiers: ['free'], roles: [], duties: { a: 'free', b: null },
    });
  });
});

describe('roleOf with the probe token', () => {
  it('reads the probe role and still treats unknown values as owner', () => {
    expect(roleOf({ role: 'probe' })).toBe('probe');
    expect(roleOf({ role: 'tester' })).toBe('tester');
    expect(roleOf({ role: 'root' })).toBe('owner');
  });
});

describe('https', () => {
  it('builds https URLs for a secure connection', () => {
    expect(baseUrl({ ...conn, host: 'box.tail.ts.net', secure: true })).toBe('https://box.tail.ts.net:7317');
  });

  it('tries https first when the scheme is unknown, and remembers it', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(200, '<html>dashboard</html>', 'https://box:7317/'))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST), 'https://box:7317/api/tasks'));
    const result = await connect({ host: 'box', port: 7317, token: 'tok' });
    expect(fetchMock.mock.calls[0][0]).toBe('https://box:7317/login');
    expect(result.conn.secure).toBe(true);
  });

  it('falls back to http only when https is unreachable', async () => {
    fetchMock
      .mockRejectedValueOnce(new TypeError('Network request failed'))
      .mockResolvedValueOnce(respond(200, '<html>dashboard</html>', 'http://box:7317/'))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    const result = await connect({ host: 'box', port: 7317, token: 'tok' });
    expect(fetchMock.mock.calls[1][0]).toBe('http://box:7317/login');
    expect(result.conn.secure).toBe(false);
  });

  it('never falls back after https rejected the token', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, 'wrong token', 'https://box:7317/login'));
    expect(await kindOf(connect({ host: 'box', port: 7317, token: 'tok' }))).toBe('unauthorized');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe('terminal helpers', () => {
  it('lists sessions with the cookie and dashboard header', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ sessions: [{ id: 'a', agent: 'claude', exited: false }] })));
    await expect(listTerminalSessions(conn)).resolves.toEqual([
      { id: 'a', agent: 'claude', exited: false, foreground_agent: null, at_prompt: false, label: null, handoff: null },
    ]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions');
    expect(init.headers).toMatchObject({ cookie: 'eyeball_remote=tok', 'x-eyeball-dashboard': '1' });
  });

  it('reads the terminal and voice flags, false when absent', () => {
    expect(terminalFlagsOf({ terminal: true, voice: true })).toEqual({ terminal: true, voice: true });
    expect(terminalFlagsOf({})).toEqual({ terminal: false, voice: false });
    expect(terminalFlagsOf(null)).toEqual({ terminal: false, voice: false });
    expect(terminalFlagsOf({ terminal: true }).voiceStatus).toBeUndefined();
  });

  it('carries voice_status when the server sends a string', () => {
    expect(terminalFlagsOf({ terminal: true, voice: false, voice_status: 'unreachable' }))
      .toEqual({ terminal: true, voice: false, voiceStatus: 'unreachable' });
    expect(terminalFlagsOf({ voice_status: 7 }).voiceStatus).toBeUndefined();
  });

  it('carries voice_reason when the server sends a non-empty string', () => {
    const reason = "transcribe refused eyeball's token; run eyeball voice-setup";
    expect(terminalFlagsOf({ terminal: true, voice: false, voice_status: 'error', voice_reason: reason }))
      .toEqual({ terminal: true, voice: false, voiceStatus: 'error', voiceReason: reason });
    expect(terminalFlagsOf({ voice_reason: 7 }).voiceReason).toBeUndefined();
    expect(terminalFlagsOf({ voice_reason: '' }).voiceReason).toBeUndefined();
  });

  it('compares flags including the voice status', () => {
    const a = { terminal: true, voice: false, voiceStatus: 'unreachable' };
    expect(sameFlags(a, { ...a })).toBe(true);
    expect(sameFlags(a, { ...a, voiceStatus: 'ready', voice: true })).toBe(false);
    expect(sameFlags(a, { terminal: true, voice: false })).toBe(false);
    const e = { terminal: true, voice: false, voiceStatus: 'error', voiceReason: 'x' };
    expect(sameFlags(e, { ...e, voiceReason: 'y' })).toBe(false);
  });
});

describe('sendVoiceClip', () => {
  it('POSTs the raw clip to the session voice route with the cookie', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ text: 'hi', injected: true })));
    const clip = { size: 3 } as unknown as Blob;
    await expect(sendVoiceClip(conn, 'abc', clip)).resolves.toEqual({ text: 'hi', injected: true });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions/abc/voice?proof=1');
    expect(init.method).toBe('POST');
    expect(init.body).toBe(clip);
    expect(init.headers).toMatchObject({ cookie: 'eyeball_remote=tok', 'x-eyeball-dashboard': '1' });
  });

  it('carries the detail and the transcript of a 409', async () => {
    fetchMock.mockResolvedValueOnce(respond(409, JSON.stringify({ detail: 'session ended', text: 'my words' })));
    const error = await sendVoiceClip(conn, 'abc', {} as Blob).catch((e) => e);
    expect(error).toBeInstanceOf(VoiceUploadError);
    expect(error.message).toBe('session ended');
    expect(error.transcript).toBe('my words');
  });

  it('keeps the server detail of a 409 when Claude is not in front', async () => {
    fetchMock.mockResolvedValueOnce(respond(409, JSON.stringify({ detail: 'claude is not in the foreground', reason: 'not_foreground' })));
    const error = await sendVoiceClip(conn, 'abc', {} as Blob).catch((e) => e);
    expect(error).toBeInstanceOf(VoiceUploadError);
    expect(error.message).toBe('claude is not in the foreground');
  });

  it('maps every lock refusal to a locked error, as the other gated calls do', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ no_password: true })));
    const noPassword = await sendVoiceClip(conn, 'abc', {} as Blob).catch((e) => e);
    expect(isApiError(noPassword, 'locked')).toBe(true);
    expect(noPassword.message).toBe('Set a terminal password on the computer first: eyeball terminal-password');
    fetchMock.mockResolvedValueOnce(respond(423, JSON.stringify({ locked_out: true })));
    const lockedOut = await sendVoiceClip(conn, 'abc', {} as Blob).catch((e) => e);
    expect(isApiError(lockedOut, 'locked')).toBe(true);
    expect(lockedOut.message).toBe('Too many wrong passwords: try again later');
  });
});

describe('push tokens', () => {
  const TOKEN = 'ExponentPushToken[abc]';
  it('registers the token with the owner cookie', async () => {
    fetchMock.mockResolvedValue({ status: 204, ok: true, url: 'http://10.0.0.2:7317/api/push/tokens' });
    await registerPush(conn, TOKEN);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/push/tokens');
    expect(init.method).toBe('POST');
    expect(init.headers.cookie).toBe('eyeball_remote=tok');
    expect(init.headers['x-eyeball-dashboard']).toBe('1');
    expect(JSON.parse(init.body)).toEqual({ token: TOKEN });
  });
  it('unregisters with DELETE', async () => {
    fetchMock.mockResolvedValue({ status: 204, ok: true, url: 'http://10.0.0.2:7317/api/push/tokens' });
    await unregisterPush(conn, TOKEN);
    const [, init] = fetchMock.mock.calls[0];
    expect(init.method).toBe('DELETE');
    expect(JSON.parse(init.body)).toEqual({ token: TOKEN });
  });
  it('fails on a refused token', async () => {
    fetchMock.mockResolvedValue(respond(401, '{}'));
    expect(await kindOf(registerPush(conn, TOKEN))).toBe('unauthorized');
    fetchMock.mockResolvedValue(respond(403, '{"detail":"owner only"}'));
    expect(await kindOf(unregisterPush(conn, TOKEN))).toBe('server');
  });
});

describe('inbox', () => {
  const ITEM = { id: 'r_1', kind: 'reply', session_id: 's', created_at: '', first_line: 'hi', message: null };
  it('lists the undismissed items', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ items: [ITEM] })));
    await expect(listInbox(conn)).resolves.toEqual([ITEM]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/inbox');
    expect(init.headers).toMatchObject({ cookie: 'eyeball_remote=tok', 'x-eyeball-dashboard': '1' });
  });
  it('fetches one item with its segments', async () => {
    const body = { ...ITEM, markdown: 'hi', segments: [{ kind: 'speak', text: 'hi' }] };
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(body)));
    await expect(getInboxItem(conn, 'r 1')).resolves.toEqual(body);
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/inbox/r%201');
  });
  it('dismisses with a POST and refuses like the others', async () => {
    fetchMock.mockResolvedValueOnce({ status: 204, ok: true, url: 'http://10.0.0.2:7317/api/inbox/r_1/dismiss' });
    await dismissInboxItem(conn, 'r_1');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/inbox/r_1/dismiss');
    expect(init.method).toBe('POST');
    fetchMock.mockResolvedValueOnce(respond(403, '{"detail":"owner only"}'));
    expect(await kindOf(dismissInboxItem(conn, 'r_1'))).toBe('server');
  });
});

describe('device key', () => {
  afterEach(() => setDeviceListener(null));

  it('sends the device next to the token, and the phone name', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    await listTasks({ ...conn, device: 'sekret' });
    const headers = fetchMock.mock.calls[0][1].headers;
    expect(headers.cookie).toBe('eyeball_remote=tok; eyeball_device=sekret');
    expect(typeof headers['x-eyeball-device-name']).toBe('string');
  });

  it('sends only the token before a device is known', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    await listTasks(conn);
    expect(fetchMock.mock.calls[0][1].headers.cookie).toBe('eyeball_remote=tok');
  });

  it('reports a minted device from any response, even a refusal', async () => {
    const seen: [unknown, string][] = [];
    setDeviceListener((c, d) => seen.push([c, d]));
    fetchMock.mockResolvedValueOnce(
      respond(403, JSON.stringify({ detail: 'device_pending' }), undefined, { 'x-eyeball-device': 'new1' }),
    );
    await listTasks(conn).catch(() => {});
    expect(seen).toEqual([[conn, 'new1']]);
  });

  it('stays quiet when the device is the one already held', async () => {
    const seen: string[] = [];
    setDeviceListener((_c, d) => seen.push(d));
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(LIST), undefined, { 'x-eyeball-device': 'same' }));
    await listTasks({ ...conn, device: 'same' });
    expect(seen).toEqual([]);
  });

  it('maps device_pending and device_denied to their own kinds', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'device_pending' })));
    expect(await kindOf(listTasks(conn))).toBe('pending');
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'device_denied' })));
    expect(await kindOf(listTasks(conn))).toBe('denied');
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'nope' })));
    expect(await kindOf(listTasks(conn))).toBe('server');
  });

  it('sends the pairing code when the connection carries one', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({})));
    await getConfig({ ...conn, pair: 'code1' });
    expect(fetchMock.mock.calls[0][1].headers['x-eyeball-pair']).toBe('code1');
  });

  it('connect keeps the minted device for the requests after /login', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(303, '', 'http://10.0.0.2:7317/login'))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST), undefined, { 'x-eyeball-device': 'mint' }));
    const out = await connect({ ...conn, pair: 'c' });
    expect(fetchMock.mock.calls[1][1].headers['x-eyeball-pair']).toBe('c');
    expect(out.conn).toEqual({ ...conn, pair: 'c', device: 'mint' });
  });

  it('connect to a server that has not approved the phone fails as pending, carrying the connection to save', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(303, '', 'http://10.0.0.2:7317/login'))
      .mockResolvedValueOnce(
        respond(403, JSON.stringify({ detail: 'device_pending' }), undefined, { 'x-eyeball-device': 'mint' }),
      );
    const err = await connect(conn).catch((e) => e);
    expect(isApiError(err, 'pending')).toBe(true);
    expect(err.conn).toEqual({ ...conn, device: 'mint' });
  });

  it('parallel device-less requests mint one device: the second waits and carries the first secret', async () => {
    let release!: (r: Response) => void;
    fetchMock
      .mockReturnValueOnce(new Promise((r) => { release = r; }))
      .mockResolvedValueOnce(respond(200, JSON.stringify({})));
    const first = listTasks(conn);
    const second = getConfig(conn);
    await Promise.resolve();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    release(respond(200, JSON.stringify(LIST), undefined, { 'x-eyeball-device': 'one' }));
    await Promise.all([first, second]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][1].headers.cookie).toBe('eyeball_remote=tok');
    expect(fetchMock.mock.calls[1][1].headers.cookie).toBe('eyeball_remote=tok; eyeball_device=one');
  });

  it('a stale connection saved before the secret still sends it', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST), undefined, { 'x-eyeball-device': 'one' }))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    await listTasks(conn);
    await listTasks(conn);
    expect(fetchMock.mock.calls[1][1].headers.cookie).toBe('eyeball_remote=tok; eyeball_device=one');
  });

  it('after Deny then Forget, parallel requests with the stale secret mint one device', async () => {
    const stale = { ...conn, device: 'old' };
    // Denied: the secret is known but refused, so the address is unsettled.
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'device_denied' })));
    expect(await kindOf(listTasks(stale))).toBe('denied');
    // The owner forgets the phone; the next tick fires three requests at once.
    let release!: (r: Response) => void;
    fetchMock
      .mockReturnValueOnce(new Promise((r) => { release = r; }))
      .mockResolvedValue(respond(403, JSON.stringify({ detail: 'device_pending' })));
    const tick = [listTasks(stale), getConfig(stale), listInbox(stale)].map(kindOf);
    await Promise.resolve();
    await Promise.resolve();
    expect(fetchMock).toHaveBeenCalledTimes(2); // only one of the three went out
    release(respond(403, JSON.stringify({ detail: 'device_pending' }), undefined, { 'x-eyeball-device': 'new1' }));
    expect(await Promise.all(tick)).toEqual(['pending', 'pending', 'pending']);
    const cookies = fetchMock.mock.calls.slice(1).map((c) => c[1].headers.cookie);
    expect(cookies).toEqual([
      'eyeball_remote=tok; eyeball_device=old',
      'eyeball_remote=tok; eyeball_device=new1',
      'eyeball_remote=tok; eyeball_device=new1',
    ]);
  });

  it('a replaced secret is not sent again: later requests carry the new one, one at a time', async () => {
    const stale = { ...conn, device: 'old' };
    fetchMock.mockResolvedValueOnce(
      respond(403, JSON.stringify({ detail: 'device_pending' }), undefined, { 'x-eyeball-device': 'new1' }),
    );
    expect(await kindOf(listTasks(stale))).toBe('pending');
    let release!: (r: Response) => void;
    fetchMock
      .mockReturnValueOnce(new Promise((r) => { release = r; }))
      .mockResolvedValue(respond(200, JSON.stringify(LIST)));
    const both = [listTasks(stale), listTasks(stale)];
    await Promise.resolve();
    await Promise.resolve();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    release(respond(200, JSON.stringify(LIST)));
    await Promise.all(both);
    expect(fetchMock.mock.calls.slice(1).map((c) => c[1].headers.cookie)).toEqual([
      'eyeball_remote=tok; eyeball_device=new1',
      'eyeball_remote=tok; eyeball_device=new1',
    ]);
  });

  it('a settled secret goes back to parallel requests', async () => {
    const dev = { ...conn, device: 'good' };
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'device_pending' })));
    await kindOf(listTasks(dev));
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    await listTasks(dev); // allowed now: settled
    fetchMock.mockReturnValue(new Promise(() => {}));
    void listTasks(dev);
    void listTasks(dev);
    await Promise.resolve();
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it('a failed first request clears the gate so the next one mints for itself', async () => {
    let fail!: (e: Error) => void;
    fetchMock
      .mockReturnValueOnce(new Promise((_r, rej) => { fail = rej; }))
      .mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    const tls = { ...conn, secure: true };
    const first = listTasks(tls).catch(() => 'failed');
    const second = listTasks(tls);
    await Promise.resolve();
    fail(new Error('down'));
    expect(await first).toBe('failed');
    await second;
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][1].headers.cookie).toBe('eyeball_remote=tok');
  });
});

describe('device management', () => {
  it('lists devices, and gives null when the server has no remote access', async () => {
    const body = { devices: [], returns: [], tokens: { owner: true, tester: false, probe: false } };
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(body)));
    await expect(listDevices(conn)).resolves.toEqual(body);
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/devices');
    fetchMock.mockResolvedValueOnce(respond(404, JSON.stringify({ detail: 'Not Found' })));
    await expect(listDevices(conn)).resolves.toBeNull();
  });
});

describe('room', () => {
  it('reads a page after an id, and the unread count', async () => {
    const page = { messages: [], unread: 2, cleared_through: 0 };
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(page)));
    await expect(getRoom(conn, 7)).resolves.toEqual(page);
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/room?after=7');
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ unread: 3 })));
    await expect(roomUnread(conn)).resolves.toBe(3);
    expect(fetchMock.mock.calls[1][0]).toBe('http://10.0.0.2:7317/api/room/unread');
  });

  it('posts text with the secret flag', async () => {
    fetchMock.mockResolvedValue(respond(200, '{}'));
    await sendRoomMessage(conn, 'hi', true);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/room/messages');
    expect(JSON.parse(init.body)).toEqual({ body: 'hi', secret: true });
    expect(init.headers['x-eyeball-dashboard']).toBe('1');
  });

  it('uploads a voice note as raw audio/mp4 with its duration and secret flag', async () => {
    fetchMock.mockResolvedValue(respond(200, '{}'));
    const clip = { size: 3 } as unknown as Blob;
    await sendRoomVoice(conn, clip, 4321, true);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/room/voice?duration_ms=4321&secret=1');
    expect(init.method).toBe('POST');
    expect(init.headers['content-type']).toBe('audio/mp4');
    expect(init.headers.cookie).toBe('eyeball_remote=tok');
    expect(init.body).toBe(clip);
    await sendRoomVoice(conn, clip, 1000, false);
    expect(fetchMock.mock.calls[1][0]).toContain('secret=0');
  });

  it('a refused upload is a server error carrying its detail', async () => {
    fetchMock.mockResolvedValueOnce(respond(400, JSON.stringify({ detail: 'a voice note is at most 4 MiB' })));
    await expect(sendRoomVoice(conn, {} as Blob, 1, false)).rejects.toThrow('a voice note is at most 4 MiB');
  });

  it('plays with the same cookie and dashboard header the requests send', () => {
    expect(roomAudioSource({ ...conn, device: 'dev1' }, 5)).toEqual({
      uri: 'http://10.0.0.2:7317/api/room/messages/5/audio',
      headers: { cookie: 'eyeball_remote=tok; eyeball_device=dev1', 'x-eyeball-dashboard': '1' },
    });
  });

  it('deletes, marks read and clears', async () => {
    fetchMock.mockResolvedValue(respond(204, 'null'));
    await deleteRoomMessage(conn, 5);
    await markRoomRead(conn, 9);
    await clearRoom(conn);
    const calls = fetchMock.mock.calls;
    expect([calls[0][0], calls[0][1].method]).toEqual(['http://10.0.0.2:7317/api/room/messages/5', 'DELETE']);
    expect([calls[1][0], calls[1][1].method, JSON.parse(calls[1][1].body)]).toEqual(['http://10.0.0.2:7317/api/room/read', 'POST', { last_id: 9 }]);
    expect([calls[2][0], calls[2][1].method]).toEqual(['http://10.0.0.2:7317/api/room', 'DELETE']);
  });
});

describe('scheme upgrade', () => {
  afterEach(() => setSchemeListener(null));
  const refused = () => Promise.reject(new TypeError('Network request failed'));

  it('retries an unreachable http server over https and reports the upgrade', async () => {
    const seen: unknown[] = [];
    setSchemeListener((c) => seen.push(c));
    fetchMock.mockImplementationOnce(refused).mockResolvedValueOnce(respond(200, JSON.stringify(LIST)));
    await expect(listTasks(conn)).resolves.toEqual(LIST);
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([
      'http://10.0.0.2:7317/api/tasks?status=pending,screened',
      'https://10.0.0.2:7317/api/tasks?status=pending,screened',
    ]);
    expect(seen).toEqual([conn]);
  });

  it('keeps using https for that address once it worked', async () => {
    fetchMock.mockImplementationOnce(refused).mockResolvedValue(respond(200, JSON.stringify(LIST)));
    await listTasks(conn);
    await listTasks(conn);
    expect(fetchMock.mock.calls[2][0]).toBe('https://10.0.0.2:7317/api/tasks?status=pending,screened');
  });

  it('does not retry after a timeout: the host is down, not on another scheme', async () => {
    jest.useFakeTimers();
    fetchMock.mockImplementation(
      (_url: string, init: RequestInit) =>
        new Promise((_res, rej) => init.signal?.addEventListener('abort', () => rej(new Error('aborted')))),
    );
    const p = kindOf(listTasks(conn));
    await jest.advanceTimersByTimeAsync(TIMEOUT_MS);
    expect(await p).toBe('unreachable');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('never falls back from https to http', async () => {
    fetchMock.mockImplementation(refused);
    expect(await kindOf(listTasks({ ...conn, secure: true }))).toBe('unreachable');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('does not retry when http answered, even with a refusal', async () => {
    fetchMock.mockResolvedValueOnce(respond(401, 'no'));
    expect(await kindOf(listTasks(conn))).toBe('unauthorized');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('reports the http failure and waits a minute before trying https again', async () => {
    jest.useFakeTimers({ now: 1_000_000, doNotFake: ['setTimeout', 'clearTimeout'] });
    const seen: unknown[] = [];
    setSchemeListener((c) => seen.push(c));
    fetchMock.mockImplementation(refused);
    expect(await kindOf(listTasks(conn))).toBe('unreachable');
    expect(await kindOf(listTasks(conn))).toBe('unreachable');
    expect(fetchMock).toHaveBeenCalledTimes(3);
    jest.setSystemTime(1_000_000 + 60_000);
    expect(await kindOf(listTasks(conn))).toBe('unreachable');
    expect(fetchMock).toHaveBeenCalledTimes(5);
    expect(seen).toEqual([]);
  });
});

describe('terminal lock', () => {
  it('sendVoiceClip sends the unlock header', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ text: 'hi', injected: true })));
    await sendVoiceClip(conn, 'abc', {} as Blob, 'utok');
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'utok' });
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ text: 'hi', injected: true })));
    await sendVoiceClip(conn, 'abc', {} as Blob);
    expect(fetchMock.mock.calls[1][1].headers).not.toHaveProperty('x-eyeball-terminal-unlock');
  });

  it('locked 403 becomes ApiError locked', async () => {
    const locked = JSON.stringify({ detail: 'the terminal is locked', locked: true });
    fetchMock.mockResolvedValueOnce(respond(403, locked));
    expect(await kindOf(sendVoiceClip(conn, 'abc', {} as Blob))).toBe('locked');
    fetchMock.mockResolvedValueOnce(respond(403, locked));
    expect(await kindOf(openTerminalSession(conn))).toBe('locked');
    fetchMock.mockResolvedValueOnce(respond(403, locked));
    expect(await kindOf(closeTerminalSession(conn, 'abc'))).toBe('locked');
  });

  it('unlockTerminal returns the token and maps each refusal', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ token: 'u1', expires_in: 60 })));
    await expect(unlockTerminal(conn, 'pw')).resolves.toEqual({ token: 'u1', backgroundMs: 0 });
    for (const [said, backgroundMs] of [[1800, 1_800_000], [0, 0], [-1, 0], ['1800', 0], [null, 0]]) {
      fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ token: 'u1', background_seconds: said })));
      await expect(unlockTerminal(conn, 'pw')).resolves.toEqual({ token: 'u1', backgroundMs });
    }
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/unlock');
    expect(JSON.parse(init.body)).toEqual({ password: 'pw' });
    const reason = async (status: number, body: object) => {
      fetchMock.mockResolvedValueOnce(respond(status, JSON.stringify(body)));
      const e = await unlockTerminal(conn, 'pw').catch((x) => x);
      return e instanceof UnlockRefused ? [e.reason, e.remaining] : e;
    };
    expect(await reason(403, { detail: 'wrong password', remaining: 3 })).toEqual(['wrong', 3]);
    expect(await reason(423, { locked_out: true })).toEqual(['locked_out', null]);
    expect(await reason(429, { detail: 'slow down' })).toEqual(['too_many', null]);
    expect(await reason(403, { no_password: true })).toEqual(['no_password', null]);
    // Any other 403 says nothing about the password.
    expect(await reason(403, { detail: 'device_pending' })).toMatchObject({ kind: 'pending' });
    expect(await reason(403, { detail: 'device_denied' })).toMatchObject({ kind: 'denied' });
    expect(await reason(403, { detail: 'the terminal is for the owner only' })).toMatchObject({ kind: 'server', message: 'the terminal is for the owner only' });
  });

  it('lockTerminal posts the token', async () => {
    fetchMock.mockResolvedValueOnce(respond(204, 'null'));
    await lockTerminal(conn, 'u1');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/lock');
    expect(init.headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'u1' });
  });
});

describe('shells, services and the lock state', () => {
  const tls = { host: 'box.tail.ts.net', port: 7317, token: 'T', secure: true };

  it('builds the terminal socket URL for https, http and IPv6', () => {
    expect(terminalSocketUrl(tls, 'a b')).toBe('wss://box.tail.ts.net:7317/api/terminal/ws?ticket=a%20b');
    expect(terminalSocketUrl(tls, 'a', true)).toBe('wss://box.tail.ts.net:7317/api/terminal/ws?ticket=a&passive=1');
    expect(terminalSocketUrl({ ...tls, secure: false }, 't')).toBe('ws://box.tail.ts.net:7317/api/terminal/ws?ticket=t');
    expect(terminalSocketUrl({ ...tls, host: 'fd7a::1', secure: false }, 't')).toBe('ws://[fd7a::1]:7317/api/terminal/ws?ticket=t');
  });

  it('sends the API cookie and the origin on the socket', () => {
    expect(terminalSocketHeaders({ ...tls, device: 'D' })).toEqual({
      cookie: 'eyeball_remote=T; eyeball_device=D',
      origin: 'https://box.tail.ts.net:7317',
    });
  });

  it('leaves the default port out of the socket origin, as the socket stacks leave it out of Host', () => {
    const origin = (c: typeof tls) => terminalSocketHeaders(c).origin;
    expect(origin({ ...tls, port: 443 })).toBe('https://box.tail.ts.net');
    expect(origin({ ...tls, port: 80, secure: false })).toBe('http://box.tail.ts.net');
    expect(origin(tls)).toBe('https://box.tail.ts.net:7317');
    expect(origin({ ...tls, secure: false })).toBe('http://box.tail.ts.net:7317');
    // A default port only for its own scheme.
    expect(origin({ ...tls, port: 80 })).toBe('https://box.tail.ts.net:80');
    expect(origin({ ...tls, port: 443, secure: false })).toBe('http://box.tail.ts.net:443');
    expect(origin({ ...tls, host: 'fd7a::1', port: 443 })).toBe('https://[fd7a::1]');
    expect(origin({ ...tls, host: 'fd7a::1' })).toBe('https://[fd7a::1]:7317');
  });

  it('opens a session and fills the fields the create route omits', async () => {
    fetchMock.mockResolvedValueOnce(respond(201, JSON.stringify({ id: 'n', exited: false, foreground_agent: null, at_prompt: true, label: 'x', kept: false })));
    const s = await openTerminalSession(conn, 'U');
    expect(s).toMatchObject({ id: 'n', agent: null, at_prompt: true, label: 'x', handoff: null });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U' });
  });

  it('closes a session with DELETE', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, '{"ok":true}'));
    await closeTerminalSession(conn, 'a/b', 'U');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions/a%2Fb');
    expect(init.method).toBe('DELETE');
    expect(init.headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U' });
  });

  it('terminalTicket posts with the unlock header and returns the ticket', async () => {
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify({ ticket: 'tk', expires_in: 30 })));
    await expect(terminalTicket(conn, 'abc', 'U')).resolves.toBe('tk');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('http://10.0.0.2:7317/api/terminal/sessions/abc/ticket');
    expect(init.method).toBe('POST');
    expect(init.headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U' });
  });

  it('terminalTicket maps a locked 403 to kind locked', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'the terminal is locked', locked: true })));
    expect(await kindOf(terminalTicket(conn, 'abc'))).toBe('locked');
  });

  it('startService maps no_password and lock-out refusals to locked with their messages', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'x', no_password: true })));
    const a = await startService(conn, 'web').catch((e) => e);
    expect(a.kind).toBe('locked');
    expect(a.message).toBe('Set a terminal password on the computer first: eyeball terminal-password');
    fetchMock.mockResolvedValueOnce(respond(423, JSON.stringify({ detail: 'x', locked_out: true })));
    const b = await startService(conn, 'web').catch((e) => e);
    expect(b.kind).toBe('locked');
    expect(b.message).toBe('Too many wrong passwords: try again later');
  });

  it('tells the lock refusals apart by lockReason', async () => {
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'x', locked: true })));
    expect((await startService(conn, 'web').catch((e) => e)).lockReason).toBe('locked');
    fetchMock.mockResolvedValueOnce(respond(403, JSON.stringify({ detail: 'x', no_password: true })));
    expect((await startService(conn, 'web').catch((e) => e)).lockReason).toBe('no_password');
    fetchMock.mockResolvedValueOnce(respond(423, JSON.stringify({ detail: 'x', locked_out: true })));
    expect((await startService(conn, 'web').catch((e) => e)).lockReason).toBe('locked_out');
  });

  it('start and stop post to the service route with the unlock header', async () => {
    fetchMock.mockResolvedValueOnce(respond(202, '{}'));
    await startService(conn, 'my web', 'U');
    fetchMock.mockResolvedValueOnce(respond(200, '{}'));
    await stopService(conn, 'my web', 'U');
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/services/my%20web/start');
    expect(fetchMock.mock.calls[1][0]).toBe('http://10.0.0.2:7317/api/services/my%20web/stop');
    expect(fetchMock.mock.calls[1][1].headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U' });
  });

  it('lists services', async () => {
    const body = { services: [{ name: 'web', state: 'up', url: null, exit_code: null }], error: null };
    fetchMock.mockResolvedValueOnce(respond(200, JSON.stringify(body)));
    await expect(listServices(conn)).resolves.toEqual(body);
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/services');
  });

  it('serviceLogs returns the text and asks for 200 lines', async () => {
    const res = respond(200, '');
    (res as unknown as { text: () => Promise<string> }).text = async () => 'line1\nline2';
    fetchMock.mockResolvedValueOnce(res);
    await expect(serviceLogs(conn, 'web')).resolves.toBe('line1\nline2');
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/services/web/logs?lines=200');
  });

  it('reads the lock state from the config', () => {
    expect(terminalLockOf({ terminal_lock: 'required' })).toBe('required');
    expect(terminalLockOf({ terminal_lock: 'no_password' })).toBe('no_password');
    expect(terminalLockOf({})).toBe('none');
    expect(terminalLockOf({ terminal_lock: 'bogus' })).toBe('none');
    expect(terminalLockOf(null)).toBe('none');
  });
});

describe('the chat with Claude', () => {
  const page = { chat: 'A', messages: [], state: 'idle', complete: true, questions: [] };
  it('asks for what is new, with the unlock only where there is one', async () => {
    fetchMock.mockResolvedValue(respond(200, JSON.stringify(page)));
    await expect(getChat(conn, 'a b', 7)).resolves.toEqual(page);
    expect(fetchMock.mock.calls[0][0]).toBe('http://10.0.0.2:7317/api/terminal/sessions/a%20b/chat?after=7');
    expect(fetchMock.mock.calls[0][1].headers).not.toHaveProperty('x-eyeball-terminal-unlock');
    await getChat(conn, 'a', 0, 'U');
    expect(fetchMock.mock.calls[1][1].headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U' });
  });
  it('tells a terminal that has gone from an Eyeball without the chat', async () => {
    fetchMock.mockResolvedValueOnce(respond(404, JSON.stringify({ detail: "no terminal session 'a'" })));
    expect(await getChat(conn, 'a', 0)).toBe('gone');
    fetchMock.mockResolvedValueOnce(respond(404, JSON.stringify({ detail: 'Not Found' })));
    expect(await getChat(conn, 'a', 0)).toBe('old');
  });
  it('a question that does not say it can be answered here can not', async () => {
    fetchMock.mockResolvedValue(respond(200, JSON.stringify({ ...page, questions: [{ id: 'q', tool: 'Bash', input: { command: 'x' } }, { id: 'r', tool: 'Bash', input: 'x', cut: false, answerable: true }] })));
    expect(await getChat(conn, 'a', 0)).toMatchObject({ questions: [{ cut: true, answerable: false, hidden: false }, { input: null, cut: false, answerable: true }] });
  });
  it('an answer names its question, and nothing of it stands in the address', async () => {
    fetchMock.mockResolvedValue(respond(200, '{}'));
    await answerQuestion(conn, 'a', 'q_1', { allow: true }, 'U');
    await answerQuestion(conn, 'a', 'q_2', { answers: { 'Which?': 'Blue' } }, 'U');
    await hideQuestion(conn, 'a', 'q_3', 'U');
    await sendText(conn, 'a', 'hello', 'U');
    expect(fetchMock.mock.calls.map(([url, init]) => [url.slice(33), init.method, init.body])).toEqual([
      ['/sessions/a/questions/q_1/answer', 'POST', '{"allow":true}'],
      ['/sessions/a/questions/q_2/answer', 'POST', '{"answers":{"Which?":"Blue"}}'],
      ['/sessions/a/questions/q_3/hide', 'POST', '{}'],
      ['/sessions/a/message', 'POST', '{"text":"hello"}'],
    ]);
    for (const [, init] of fetchMock.mock.calls) expect(init.headers).toMatchObject({ 'x-eyeball-terminal-unlock': 'U' });
  });
  it('goes out once: not over https as well when nobody answers', async () => {
    fetchMock.mockRejectedValue(new TypeError('network'));
    expect(await kindOf(answerQuestion(conn, 'a', 'q', { allow: true }, 'U'))).toBe('unreachable');
    expect(await kindOf(sendText(conn, 'a', 'x', 'U'))).toBe('unreachable');
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
  it('a refusal says which one it is, for a clip too', async () => {
    fetchMock.mockResolvedValue(respond(409, JSON.stringify({ detail: 'answer it first', reason: 'question_open' })));
    await expect(sendText(conn, 'a', 'x')).rejects.toMatchObject({ kind: 'server', reason: 'question_open', message: 'answer it first' });
    await expect(sendVoiceClip(conn, 'a', {} as Blob)).rejects.toMatchObject({ reason: 'question_open' });
  });
});
