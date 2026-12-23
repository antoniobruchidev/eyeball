import { ApiError } from './api';
import { give, givenTo } from './answers';

const refused = (reason: string) => Object.assign(new ApiError('server', 'words of the computer'), { reason });
let n = 0;
const fresh = () => `q${(n += 1)}`;

beforeEach(() => jest.useFakeTimers({ now: 5000 }));
afterEach(() => jest.useRealTimers());

it('an answer goes out once, however often and from wherever it is tapped', async () => {
  const q = fresh();
  let ok!: () => void;
  const send = jest.fn(() => new Promise<void>((y) => { ok = y; }));
  const first = give('r', q, send);
  await expect(give('r', q, send)).resolves.toBeNull();
  expect(givenTo('r', q)).toEqual({ kind: 'sending' });
  ok();
  await expect(first).resolves.toEqual({ kind: 'answered', at: 5000 });
  await expect(give('r', q, send)).resolves.toBeNull();
  expect(send).toHaveBeenCalledTimes(1);
  // The same id in another repo is another question.
  expect(givenTo('other', q)).toBeUndefined();
});

it.each([
  [new ApiError('unreachable', 'x'), { kind: 'unknown', at: 5000 }],
  [refused('already_answered'), { kind: 'refused', at: 5000, reason: 'already_answered', text: 'Already answered.' }],
  [refused('terminal_only'), { kind: 'refused', at: 5000, reason: 'terminal_only', text: 'Only in the terminal now.' }],
  [refused('cut'), { kind: 'refused', at: 5000, reason: 'cut', text: 'Too long to show here: this is only a part of it. Allow it in the terminal.' }],
  [new ApiError('locked', 'x', 'locked'), { kind: 'refused', at: 5000, reason: 'locked', text: 'The terminal was locked again, so nothing was answered.' }],
  [new ApiError('locked', 'Set a password', 'no_password'), { kind: 'refused', at: 5000, reason: 'no_password', text: 'Not answered: Set a password' }],
  [new ApiError('server', 'no'), { kind: 'refused', at: 5000, reason: null, text: 'Not answered: no' }],
])('what a failure means: %s', async (e, given) => {
  const q = fresh();
  const send = jest.fn().mockRejectedValue(e);
  await expect(give('r', q, send)).resolves.toEqual(given);
  await jest.advanceTimersByTimeAsync(600_000);
  // Nothing is tried again by itself.
  expect(send).toHaveBeenCalledTimes(1);
  expect(givenTo('r', q)).toEqual(given);
});
