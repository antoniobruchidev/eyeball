/** What can change what a person reads without being read itself: the format characters of Unicode (as `handoff.visible`
 * on the computer has them), blank ones that pass for a space or for nothing, and halves of characters. As ranges,
 * since not every JavaScript engine of a phone knows \p{Cf}. */
const HIDDEN: [number, number][] = [
  [0x7f, 0xa0], [0xad, 0xad], [0x34f, 0x34f], [0x600, 0x605], [0x61c, 0x61c], [0x6dd, 0x6dd], [0x70f, 0x70f], [0x890, 0x891], [0x8e2, 0x8e2],
  [0x115f, 0x1160], [0x1680, 0x1680], [0x17b4, 0x17b5], [0x180b, 0x180f], [0x2000, 0x200f], [0x2028, 0x202f], [0x205f, 0x206f], [0x2800, 0x2800],
  [0x3000, 0x3000], [0x3164, 0x3164], [0xd800, 0xdfff], [0xfe00, 0xfe0f], [0xfeff, 0xfeff], [0xffa0, 0xffa0], [0xfff0, 0xfffb],
  [0x110bd, 0x110bd], [0x110cd, 0x110cd], [0x13430, 0x1343f], [0x1bca0, 0x1bca3], [0x1d173, 0x1d17a], [0xe0000, 0xe0fff],
];
/** The mark that makes a picture of the sign before it. */
const PICTURE = 0xfe0f;

function hidden(code: number, before: number): boolean {
  if (code < 0x20) return true;
  if (code < 0x7f) return false;
  if (code === PICTURE) return !((before >= 0x2100 && before < 0x2800) || (before > 0x2800 && before < 0x3000) || before >= 0x1f000);
  return HIDDEN.some(([from, to]) => code >= from && code <= to);
}

function spelled(code: number): string {
  if (code === 0x1b) return '\\e';
  if (code === 0x0d) return '\\r';
  const hex = code.toString(16);
  return code <= 0x9f ? `\\x${hex.padStart(2, '0')}` : `\\u{${hex.toUpperCase().padStart(4, '0')}}`;
}

/** Blank enough to push something out of sight. */
const MANY_SPACES = 40;
const MANY_LINES = 4;

/** `mark`: spelled out by the app, not written by Claude. */
export interface Part { text: string; mark: boolean }

/** `text` with nothing in it that hides or disguises: what cannot be seen is spelled out, and a long blank is named. */
export function visibleParts(text: string): Part[] {
  const out: Part[] = [];
  const add = (t: string, mark: boolean) => {
    if (t === '') return;
    const last = out[out.length - 1];
    if (last && last.mark === mark) last.text += t;
    else out.push({ text: t, mark });
  };
  const spaces = (t: string) => { if (t.length < MANY_SPACES) add(t, false); else add(`[${t.length} spaces]`, true); };
  let before = 0;
  for (let i = 0; i < text.length;) {
    if (' \t\n'.includes(text[i])) {
      let end = i;
      while (end < text.length && ' \t\n'.includes(text[end])) end += 1;
      const lines = text.slice(i, end).split('\n');
      if (lines.length - 2 > MANY_LINES) {
        add('\n', false);
        add(`[${lines.length - 2} empty lines]`, true);
        add('\n', false);
        spaces(lines[lines.length - 1]);
      } else {
        lines.forEach((l, n) => { if (n > 0) add('\n', false); spaces(l); });
      }
      i = end;
      before = 0x20;
      continue;
    }
    const code = text.codePointAt(i)!;
    if (hidden(code, before)) add(spelled(code), true);
    else add(String.fromCodePoint(code), false);
    before = code;
    i += code > 0xffff ? 2 : 1;
  }
  return out;
}

export function visible(text: string): string {
  return visibleParts(text).map((p) => p.text).join('');
}
