import { visible, visibleParts } from './visible';

const ch = String.fromCodePoint;

describe('visible', () => {
  it('leaves what can be read alone: letters of every script, line breaks and tabs', () => {
    const text = 'ls -la "/tmp/a b"\n\tcafé 日本語 שלום 👍🏽 | grep x';
    expect(visible(text)).toBe(text);
    expect(visible('')).toBe('');
  });
  it('spells controls as the computer does', () => {
    expect(visible('a\x1b[2Kb\rc\x00\x07\x7f\x85')).toBe('a\\e[2Kb\\rc\\x00\\x07\\x7f\\x85');
  });
  it.each([
    [0x200b, 'zero width space'], [0x200d, 'joiner'], [0x2060, 'word joiner'], [0xfeff, 'byte order mark'], [0xad, 'soft hyphen'],
    [0x202e, 'right to left override'], [0x2066, 'isolate'], [0x200f, 'right to left mark'], [0x61c, 'arabic mark'], [0xe0041, 'tag letter'],
    [0xa0, 'no-break space'], [0x2003, 'em space'], [0x3000, 'wide space'], [0x2028, 'line separator'], [0x3164, 'hangul filler'],
    [0x2800, 'blank braille'], [0x34f, 'grapheme joiner'], [0xe0100, 'variation selector'], [0x180e, 'mongolian separator'],
    [0xfff0, 'unassigned, drawn as nothing'], [0xfff8, 'unassigned, drawn as nothing'],
  ])('spells %s, %s', (code) => {
    expect(visible(`rm${ch(code)}x`)).toBe(`rm\\u{${code.toString(16).toUpperCase().padStart(4, '0')}}x`);
  });
  it('spells half a character, and the picture mark only where there is no picture', () => {
    expect(visible('a\ud83d')).toBe('a\\u{D83D}');
    expect(visible('⚠\ufe0f ok')).toBe('⚠\ufe0f ok');
    expect(visible('rm\ufe0f')).toBe('rm\\u{FE0F}');
  });
  it('says how much blank there is, so that nothing hides below or beside it', () => {
    expect(visible(`ls${' '.repeat(500)}; rm -rf ~`)).toBe('ls[500 spaces]; rm -rf ~');
    expect(visible(`ls${'\n'.repeat(121)}rm -rf ~`)).toBe('ls\n[120 empty lines]\nrm -rf ~');
    expect(visible(`ls${'  \n'.repeat(30)}    rm`)).toBe('ls\n[29 empty lines]\n    rm');
    expect(visible(`a\n${' '.repeat(90)}b`)).toBe('a\n[90 spaces]b');
    expect(visible('a\n\n\n    b\n        c')).toBe('a\n\n\n    b\n        c');
  });
  it('is quick about 64 KB of it', () => {
    const from = Date.now();
    visible(' \t'.repeat(32_000)); visible(' \n'.repeat(32_000)); visible(ch(0x202e).repeat(64_000));
    expect(Date.now() - from).toBeLessThan(1000);
  });
  it('tells what the app spelled from the same letters written by Claude', () => {
    expect(visibleParts(`a\\u{202E}${ch(0x202e)}b`)).toEqual([
      { text: 'a\\u{202E}', mark: false }, { text: '\\u{202E}', mark: true }, { text: 'b', mark: false },
    ]);
  });
});
