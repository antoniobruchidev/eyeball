import { cardOf } from './ask';
import { drawingOf, MAX_PIECES, textOf, type Drawing } from './drawing';
import type { Part } from './visible';

/** Everything that is drawn. */
const pieces = (d: Drawing): Part[][] => [
  ...d.blocks.flatMap((b) => [b.name ?? [], b.text]),
  ...d.choices.flatMap((c) => [c.header, c.question, ...c.more.flatMap((b) => [b.name ?? [], b.text]),
    ...c.options.flatMap((o) => [o.label, o.description, o.preview, ...o.more.flatMap((b) => [b.name ?? [], b.text])])]),
];
const SPELLED = /\\u\{([0-9A-F]+)\}|\\x([0-9a-f]{2})|\\e|\\r|\[\d+ (?:spaces|empty lines)\]/g;
/** What was written, read back from what is drawn; blank space counts as one space. */
const readBack = (parts: Part[]) => parts.map((p) => (!p.mark ? p.text : p.text.replace(SPELLED, (all, u, x) => (
  u || x ? String.fromCodePoint(parseInt(u ?? x, 16)) : all === '\\e' ? '\x1b' : all === '\\r' ? '\r' : ' ')))).join('').replace(/[ \t\n]+/g, ' ');
const blank = (t: string) => t.replace(/[ \t\n]+/g, ' ');

/** Random, but the same in each run. */
function dice(seed: number) {
  let s = seed;
  const n = (below: number) => { s = (Math.imul(s, 1103515245) + 12345) & 0x7fffffff; return (s >> 8) % below; };
  return { n, of: <T>(list: T[]): T => list[n(list.length)] };
}
const SIGNS = ['a', 'Z', '7', ' ', '\n', '\t', '\\', '"', '[', '\u200b', '\u202e', '\x1b', '\r', '\x00', 'é', '日', '👍', '\ufe0f', '\ufff3', '\ud83d', '\\u{200B}', '; rm -rf ~'];
function randomText(d: ReturnType<typeof dice>): string {
  const kind = d.n(8);
  if (kind === 0) return '';
  if (kind === 1) return 'a\u200b'.repeat(d.of([990, 999, 1000, 1001, 1010])) + d.of(['', 'SECRET']);
  if (kind === 2) return `x${d.of([' ', '\n', ' \n']).repeat(d.of([39, 40, 300]))}SECRET`;
  return Array.from({ length: d.n(30) }, () => d.of(SIGNS)).join('');
}
function randomAsk(d: ReturnType<typeof dice>): [string, Record<string, unknown>] {
  const t = () => randomText(d);
  const more = () => Object.fromEntries(Array.from({ length: d.of([0, 0, 1, 3, 60]) }, (_, i) => [`${d.of(['f', 'n\u200b', ''])}${i}`, d.of<unknown>([t(), '', { in: t() }, [1, t()], null, true])]));
  switch (d.n(6)) {
    case 0: return ['Bash', { command: t(), description: t(), ...more() }];
    case 1: return ['Edit', { file_path: t(), old_string: t(), new_string: t(), ...more() }];
    case 2: return ['Write', { file_path: t(), content: t(), ...more() }];
    case 3: return ['ExitPlanMode', { plan: t(), ...more() }];
    case 4: return ['AskUserQuestion', { ...more(), questions: [{ question: t(), header: d.of([t(), 5]), ...more(), options: [{ label: t(), description: t(), preview: t(), ...more() }, { label: t() }] }] }];
    default: return [`mcp__${t()}`, more()];
  }
}
/** Every text and name in it, as the card has to have it: those further in are drawn as JSON. */
function written(input: unknown, inside = false): string[] {
  if (typeof input === 'string') return [inside ? JSON.stringify(input).slice(1, -1) : input];
  if (Array.isArray(input)) return input.flatMap((v) => written(v, true));
  if (input && typeof input === 'object') return Object.entries(input).flatMap(([k, v]) => [...(inside ? [JSON.stringify(k).slice(1, -1)] : [k]), ...written(v, true)]);
  return input === undefined ? [] : [String(input)];
}
function leaves(tool: string, input: Record<string, unknown>): string[] {
  const known: Record<string, string[]> = { Bash: ['command', 'description'], Edit: ['file_path', 'old_string', 'new_string'], Write: ['file_path', 'content'], ExitPlanMode: ['plan'] };
  const own = (o: Record<string, unknown>, names: string[]) => Object.entries(o).flatMap(([k, v]) => [...(names.includes(k) ? [] : [k]), ...(typeof v === 'string' ? [v] : written(v))]);
  if (tool !== 'AskUserQuestion') return own(input, known[tool] ?? []);
  const { questions, ...rest } = input as { questions: Record<string, unknown>[] };
  return [...own(rest, []), ...questions.flatMap(({ options, ...q }) => [...own(q, ['question', 'header']), ...(options as Record<string, unknown>[]).flatMap((o) => own(o, ['label', 'description', 'preview']))])];
}

it('whatever can be allowed is on the card to its last character, as itself or spelled out', () => {
  const d = dice(7);
  const seen = { allowed: 0, not: 0 };
  for (let i = 0; i < 1500; i += 1) {
    const [tool, input] = randomAsk(d);
    const drawing = drawingOf(tool, input);
    const card = cardOf({ id: 'q', tool, input, cut: false, answerable: true, hidden: false, at: '' }, { unlocked: true, given: undefined, readAt: 1, drawing });
    if (card.kind !== 'open' || !card.allow) { seen.not += 1; continue; }
    seen.allowed += 1;
    const all = pieces(drawing).map(readBack);
    const missing = [...leaves(tool, input), ...(tool.startsWith('mcp__') ? [tool] : [])].filter((t) => !all.some((x) => x.includes(blank(t))));
    expect({ tool, missing }).toEqual({ tool, missing: [] });
  }
  expect(seen.allowed).toBeGreaterThan(300);
  expect(seen.not).toBeGreaterThan(100);
});

it('what is left out is said, and one limit counts for the whole card', () => {
  const at = (command: string) => drawingOf('Bash', { command });
  const full = at('a\u200b'.repeat(MAX_PIECES / 2));
  expect([full.whole, full.blocks[0].text.length]).toEqual([true, MAX_PIECES]);
  const over = at(`${'a\u200b'.repeat(MAX_PIECES / 2)}; rm -rf ~`);
  expect(over.whole).toBe(false);
  expect(over.blocks[0].text.at(-1)).toEqual({ text: '[The rest is not shown]', mark: true });
  const two = drawingOf('mcp__x__y', { a: 'a\u200b'.repeat(600), b: 'a\u200b'.repeat(600) });
  expect(two.whole).toBe(false);
});

it('the whole name of a tool stands in the box, unless it is short and plain', () => {
  expect(drawingOf('Bash', { command: 'x' }).blocks.map((b) => b.label)).toEqual([null]);
  expect(textOf(drawingOf('mcp__db__drop', {}).blocks[0].text)).toBe('mcp__db__drop');
  expect(textOf(drawingOf('Bash\nok', { command: 'x' }).blocks[0].text)).toBe('Bash\nok');
});
