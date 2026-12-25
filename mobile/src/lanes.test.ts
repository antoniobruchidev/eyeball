import { lanes, lanesTo } from './lanes';

const flush = () => new Promise((r) => setImmediate(r));

test('runs so many at a time, in order, and one that fails makes room too', async () => {
  const run = lanes(2);
  const begun: number[] = [];
  const end: ((fail?: boolean) => void)[] = [];
  const all = [0, 1, 2, 3].map((i) => run(() => new Promise<number>((resolve, reject) => {
    begun.push(i);
    end[i] = (fail) => (fail ? reject(new Error('no')) : resolve(i));
  })).catch(() => -1));
  await flush();
  expect(begun).toEqual([0, 1]);
  end[1](true);
  await flush();
  expect(begun).toEqual([0, 1, 2]);
  end[0](); end[2]();
  await flush();
  end[3]();
  expect(await Promise.all(all)).toEqual([0, -1, 2, 3]);
});

test('a computer has its own lanes, whatever the port', () => {
  expect(lanesTo('Box')).toBe(lanesTo('box'));
  expect(lanesTo('box')).not.toBe(lanesTo('other'));
});
