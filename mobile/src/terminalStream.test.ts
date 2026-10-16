import { decodeBase64 } from './base64';
import { afterClose, MAX_PENDING_BYTES, TerminalStream } from './terminalStream';

const bytes = (s: string) => new TextEncoder().encode(s).buffer as ArrayBuffer;
const text = (b64: string) => new TextDecoder().decode(decodeBase64(b64));

describe('TerminalStream', () => {
  it('delivers every chunk pushed between pulls, in order, then clears', () => {
    const s = new TerminalStream();
    s.pushBytes(bytes('one '));
    s.pushBytes(bytes('two '));
    s.pushBytes(bytes('three'));
    expect(text(s.take().data)).toBe('one two three');
    expect(s.take().data).toBe('');
  });

  it('reports a size frame once', () => {
    const s = new TerminalStream();
    s.pushText(JSON.stringify({ size: { cols: 120, rows: 40 } }));
    expect(s.take().size).toEqual({ cols: 120, rows: 40 });
    expect(s.take().size).toBeNull();
  });

  it('marks the end on an exit frame', () => {
    const s = new TerminalStream();
    s.pushText(JSON.stringify({ exit: { status: 0 } }));
    expect(s.ended).toBe(true);
    expect(s.take().ended).toBe(true);
  });

  it('ignores control frames it cannot read', () => {
    const s = new TerminalStream();
    s.pushText('not json');
    s.pushText(JSON.stringify({ something: 1 }));
    expect(s.take()).toEqual({ data: '', size: null, reset: false, ended: false });
  });

  it('drops the backlog past the cap and flags an overflow for resync', () => {
    const s = new TerminalStream();
    s.pushBytes(new Uint8Array(MAX_PENDING_BYTES).buffer as ArrayBuffer);
    expect(s.overflowed).toBe(false);
    s.pushBytes(bytes('x'));
    expect(s.overflowed).toBe(true);
    expect(s.take().data).toBe('');
  });

  it('asks the view to reset after a restart (a reattach replays the screen)', () => {
    const s = new TerminalStream();
    s.pushBytes(bytes('old'));
    s.restart();
    s.pushBytes(bytes('replay'));
    s.pushText(JSON.stringify({ size: { cols: 80, rows: 24 } }));
    const first = s.take();
    expect(first.reset).toBe(true);
    expect(text(first.data)).toBe('replay');
    expect(s.take().reset).toBe(false);
    expect(s.overflowed).toBe(false);
  });
});

describe('TerminalStream after a restart', () => {
  it('holds the replay back until the first size frame, then delivers both', () => {
    const s = new TerminalStream();
    s.pushText(JSON.stringify({ size: { cols: 10, rows: 5 } })); // stale, from before
    s.restart();
    s.pushBytes(bytes('replay'));
    expect(s.take()).toEqual({ data: '', size: null, reset: false, ended: false });
    s.pushText(JSON.stringify({ size: { cols: 120, rows: 40 } }));
    const got = s.take();
    expect(got.size).toEqual({ cols: 120, rows: 40 });
    expect(got.reset).toBe(true);
    expect(text(got.data)).toBe('replay');
    s.pushBytes(bytes('more'));
    expect(text(s.take().data)).toBe('more');
  });

  it('counts held bytes toward the cap', () => {
    const s = new TerminalStream();
    s.restart();
    s.pushBytes(new Uint8Array(MAX_PENDING_BYTES).buffer as ArrayBuffer);
    s.pushBytes(bytes('x'));
    expect(s.overflowed).toBe(true);
  });

  it('lets the end through even if no size ever came', () => {
    const s = new TerminalStream();
    s.restart();
    s.pushText(JSON.stringify({ exit: { status: 0 } }));
    expect(s.take().ended).toBe(true);
  });
});

describe('afterClose', () => {
  it('stops for good after the session ended', () => {
    expect(afterClose(1000, true)).toBe('stop');
  });
  it('reconnects after an eviction or a network drop', () => {
    expect(afterClose(1013, false)).toBe('reconnect');
    expect(afterClose(1006, false)).toBe('reconnect');
    expect(afterClose(1000, false)).toBe('reconnect');
  });
  it('gives up when the server refused the socket', () => {
    expect(afterClose(1008, false)).toBe('refused');
  });
});

describe('reply notices', () => {
  it('hands reply ids to the listener and keeps them out of the view data', () => {
    const s = new TerminalStream();
    const seen: string[] = [];
    s.setReplyListener((id) => seen.push(id));
    s.pushText(JSON.stringify({ reply: { id: 'r_12345678' } }));
    s.pushText(JSON.stringify({ reply: { id: 5 } }));
    expect(seen).toEqual(['r_12345678']);
    expect(s.take().data).toBe('');
  });
  it('drops notices when no one listens', () => {
    const s = new TerminalStream();
    expect(() => s.pushText(JSON.stringify({ reply: { id: 'r_1' } }))).not.toThrow();
  });
});

describe('TerminalStream.lastOutputAt', () => {
  it('is null until bytes arrive, then the time of the latest bytes', () => {
    const s = new TerminalStream(() => 42);
    expect(s.lastOutputAt).toBeNull();
    s.pushBytes(new Uint8Array([65]).buffer);
    expect(s.lastOutputAt).toBe(42);
  });

  it('is not moved by text frames', () => {
    const s = new TerminalStream(() => 7);
    s.pushText(JSON.stringify({ size: { cols: 80, rows: 24 } }));
    expect(s.lastOutputAt).toBeNull();
  });
});
