import { describe, expect, it } from 'vitest'
import { formattingHides } from './formattingHides'

describe('formattingHides', () => {
  it.each([
    '# Plan\n\n1. **Do** `it`\n2. foo_bar\n   - [ ] <b>x</b>\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```sh\nnpm test\n```\n<!-- seen -->',
    '**Files:** `src/*.ts`, **`a.ts`**, (**b.ts**).\n  Next line\n\n---\n\n> 5. five\n> 6. six\n\n    code *x*',
    '  Indented\n   and broken  \nhere\n\n-   wide\n\n| a   |  b |\n|---|---|\n|  1  | 2   |',
    'Delete src/*.ts\n\n- a\n\n  ```\n  *b*\n  ```\n\n1) one\n2) two\n\n2 * 3 and a_b_c',
  ])('is false where every sign is shown or clearly formats: %j', text => {
    expect(formattingHides(text)).toBe(false)
  })

  it.each([
    // Signs of a path or a sum, taken for emphasis.
    'Delete src/*.ts but keep src/*.test.ts', 'Keep **/*.py and **/*.js', 'Edit __init__.py', 'Do 2*3*4', 'Do 2**3**4',
    'Delete *.ts and src/* now', 'Delete *foo* and __all__', 'Keep **/a and b/** too', 'Use **a**.py',
    // Numbers that the list would count anew.
    '5. five\n9. nine', '1. a\n1. b',
    // Words.
    '[docs](https://x.test/run)', 'Fine.\n\n[a]: https://x.test "then rm all"', '![p](https://x.test/a.png)',
    '| a |\n|---|\n| 1 | rm all |', '```sh rm all\nls\n```', 'a &#x202e; b', 'a \\* b', '# Title ##', 'Run `a  b`',
    // Spaces that would be drawn as one.
    'Run rm "my  file"', '- rm a \t b', '**a  b**', '| a |\n|---|\n| my  file |', '# rm my  file',
    'Run\n`  rm a`', 'Run `rm a  `\nnext', 'Run `rm a `\nnext', 'Run\n` rm a`', '` rm a`', 'a `  `\nb', 'a ` b`', 'a\tb',
  ])('is true where something would be left out or changed: %j', text => {
    expect(formattingHides(text)).toBe(true)
  })
})
