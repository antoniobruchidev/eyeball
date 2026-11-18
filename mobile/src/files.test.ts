import { ancestorsOf, buildTree, canSeeFiles, dotKey, fileRoute, filesRoute, filterTree, headLabel, languageOf } from './files'
import type { TreeNode } from './files'
import type { TreeFile } from './types'

const file = (path: string, summary: string | null = null): TreeFile => ({
  path, size: 1, category: 'other', test: false, summary, stale: false,
})

describe('buildTree', () => {
  it('nests a path under its directories and lists directories before files', () => {
    const tree = buildTree([file('web/src/a.ts'), file('README.md'), file('web/b.ts'), file('Makefile')])
    expect(tree.map((n) => n.name)).toEqual(['web', 'Makefile', 'README.md'])
    const web = tree[0] as Extract<TreeNode, { dir: true }>
    expect(web.children.map((n) => n.name)).toEqual(['src', 'b.ts'])
    const src = web.children[0] as Extract<TreeNode, { dir: true }>
    expect(src.path).toBe('web/src')
    expect(src.children.map((n) => n.path)).toEqual(['web/src/a.ts'])
  })
})

describe('filterTree', () => {
  const tree = buildTree([
    file('src/eyeball/voice.py', 'Voice input through Whisper'),
    file('src/eyeball/store.py', 'The database'),
    file('docs/notes.md'),
  ])

  it('matches every term against name or summary and keeps only the ancestors', () => {
    const out = filterTree(tree, 'whisper voice')
    expect(out).toHaveLength(1)
    const src = out[0] as Extract<TreeNode, { dir: true }>
    expect(src.path).toBe('src')
    const eyeball = src.children[0] as Extract<TreeNode, { dir: true }>
    expect(eyeball.children.map((n) => n.path)).toEqual(['src/eyeball/voice.py'])
  })

  it('returns nothing when one term misses, and everything for a blank query', () => {
    expect(filterTree(tree, 'whisper store')).toEqual([])
    expect(filterTree(tree, '  ')).toBe(tree)
  })
})

describe('languageOf', () => {
  it('maps extensions to highlighter languages', () => {
    expect(languageOf('a.tsx')).toBe('typescript')
    expect(languageOf('a.md')).toBeNull()
    expect(languageOf('a.svg')).toBe('xml')
    expect(languageOf('dir.d/Makefile')).toBeNull()
  })
})

describe('dotKey', () => {
  it('shares one hue across media and across lockfiles and the rest', () => {
    expect(dotKey('image')).toBe('media');
    expect(dotKey('video')).toBe('media');
    expect(dotKey('lock')).toBe('other');
    expect(dotKey('python')).toBe('python');
  });
});

describe('ancestorsOf', () => {
  it('lists every directory above a path', () => {
    expect(ancestorsOf('a/b/c.py')).toEqual(['a', 'a/b']);
    expect(ancestorsOf('c.py')).toEqual([]);
  });
});

describe('canSeeFiles', () => {
  it('is for the owner only', () => {
    expect(canSeeFiles('owner')).toBe(true);
    expect(canSeeFiles('tester')).toBe(false);
    expect(canSeeFiles('probe')).toBe(false);
  });
});

describe('headLabel', () => {
  it('names the branch and short commit, and survives a detached HEAD', () => {
    expect(headLabel('main', 'abc1234def')).toBe('main @ abc1234');
    expect(headLabel(null, 'abc1234def')).toBe('detached @ abc1234');
    expect(headLabel(null, null)).toBe('detached');
  });
});

describe('filesRoute and fileRoute', () => {
  it('carries the checkout a directory or file was sent from', () => {
    expect(filesRoute('s1', { prefix: 'src', checkout: '/r/.claude/worktrees/x' }))
      .toBe('/server/s1/files?prefix=src&checkout=%2Fr%2F.claude%2Fworktrees%2Fx');
    expect(filesRoute('s1', { focus: 'a.py', checkout: null })).toBe('/server/s1/files?focus=a.py');
    expect(filesRoute('box.tail.ts.net:7317')).toBe('/server/box.tail.ts.net%3A7317/files');
    expect(fileRoute('s1', 'web/a b.ts', '/wt')).toBe('/file?server=s1&path=web%2Fa%20b.ts&checkout=%2Fwt');
    expect(fileRoute('s1', 'a.py')).toBe('/file?server=s1&path=a.py');
  });
});
