import { createHash } from 'crypto';
import { readFileSync } from 'fs';
import { join } from 'path';
import { TERMINAL_HTML, TERMINAL_SOURCE_HASH } from './terminalHtml.generated';

const ROOT = join(__dirname, '..');

describe('terminal page', () => {
  it('is generated from the current sources', () => {
    const hash = createHash('sha256');
    for (const f of ['terminal-web/index.ts', 'src/shellBridge.ts', 'src/shellKeys.ts']) {
      hash.update(readFileSync(join(ROOT, f)));
    }
    const actual = hash.digest('hex');
    if (actual !== TERMINAL_SOURCE_HASH) {
      throw new Error('terminal sources changed; regenerate with npm run build:terminal');
    }
  });

  it('is fully offline', () => {
    expect(TERMINAL_HTML).not.toMatch(/<script[^>]+src=/i);
    expect(TERMINAL_HTML).not.toMatch(/<link[^>]+href=["']?https?:/i);
  });
});
