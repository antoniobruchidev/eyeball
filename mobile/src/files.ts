/** Mirrors web/src/lib/files.ts — keep the two in step. */
import type { FileCategory, Role, TreeFile } from './types'
import type { FILE_COLORS } from './theme'
import { serverHref } from './serverRoutes'

export const CATEGORY_LABEL: Record<FileCategory, string> = {
  python: 'Python',
  ts: 'TypeScript',
  js: 'JavaScript',
  css: 'CSS',
  html: 'HTML',
  markdown: 'Markdown',
  config: 'Config',
  image: 'Image',
  audio: 'Audio',
  video: 'Video',
  lock: 'Lockfile',
  other: 'Other',
}

export type TreeNode =
  | { name: string; path: string; dir: true; children: TreeNode[] }
  | { name: string; path: string; dir: false; file: TreeFile }

/** Directories first, then files, each alphabetical. */
function order(a: TreeNode, b: TreeNode): number {
  if (a.dir !== b.dir) return a.dir ? -1 : 1
  return a.name.localeCompare(b.name)
}

export function buildTree(files: TreeFile[]): TreeNode[] {
  const root: TreeNode[] = []
  for (const file of files) {
    const parts = file.path.split('/')
    let level = root
    parts.forEach((name, i) => {
      const path = parts.slice(0, i + 1).join('/')
      if (i === parts.length - 1) {
        level.push({ name, path, dir: false, file })
        return
      }
      let dir = level.find((n) => n.dir && n.name === name)
      if (!dir) {
        dir = { name, path, dir: true, children: [] }
        level.push(dir)
      }
      if (dir.dir) level = dir.children
    })
  }
  const sort = (nodes: TreeNode[]) => {
    nodes.sort(order)
    for (const n of nodes) if (n.dir) sort(n.children)
  }
  sort(root)
  return root
}

/** Keeps the files whose name or summary contains every word of the query
 * (case-insensitive), with the directories above them. */
export function filterTree(nodes: TreeNode[], query: string): TreeNode[] {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (!terms.length) return nodes
  const keep = (list: TreeNode[]): TreeNode[] => {
    const out: TreeNode[] = []
    for (const n of list) {
      if (n.dir) {
        const children = keep(n.children)
        if (children.length) out.push({ ...n, children })
      } else {
        const hay = `${n.name} ${n.file.summary ?? ''}`.toLowerCase()
        if (terms.every((t) => hay.includes(t))) out.push(n)
      }
    }
    return out
  }
  return keep(nodes)
}

const LANGUAGES: Record<string, string> = {
  py: 'python',
  ts: 'typescript', tsx: 'typescript',
  js: 'javascript', jsx: 'javascript', mjs: 'javascript', cjs: 'javascript',
  css: 'css',
  html: 'xml', htm: 'xml', xml: 'xml', svg: 'xml',
  json: 'json',
  yaml: 'yaml', yml: 'yaml',
  toml: 'ini', ini: 'ini', cfg: 'ini',
  sh: 'bash', bash: 'bash',
}

/** The highlighter language for a file path, or null for plain text. */
export function languageOf(path: string): string | null {
  const name = path.split('/').pop() ?? ''
  const dot = name.lastIndexOf('.')
  if (dot < 0) return null
  return LANGUAGES[name.slice(dot + 1).toLowerCase()] ?? null
}

/** The file-type colour that marks each category (the web FileDot's TOKEN map). */
const DOT: Record<FileCategory, keyof typeof FILE_COLORS> = {
  python: 'python', ts: 'ts', js: 'js', css: 'css', html: 'html', markdown: 'markdown',
  config: 'config', image: 'media', audio: 'media', video: 'media', lock: 'other', other: 'other',
}

export function dotKey(category: FileCategory): keyof typeof FILE_COLORS {
  return DOT[category]
}

/** The directories above a path, outermost first. */
export function ancestorsOf(path: string): string[] {
  const parts = path.split('/')
  return parts.slice(0, -1).map((_, i) => parts.slice(0, i + 1).join('/'))
}

/** The tree and a check's files are the owner's: the server refuses the other roles, so the app does not ask. */
export function canSeeFiles(role: Role): boolean {
  return role === 'owner'
}

/** "branch @ abc1234" for a viewer's header. A detached HEAD has no branch;
 * without a commit there is nothing after the branch. */
export function headLabel(branch: string | null, commit: string | null): string {
  const at = commit ? ` @ ${commit.slice(0, 7)}` : '';
  return `${branch ?? 'detached'}${at}`;
}

/** The tree screen for a server (its `serverKey`), narrowed to `prefix`, opened down to `focus`, listing `checkout` (the main checkout when absent). */
export function filesRoute(serverId: string, opts: { prefix?: string; focus?: string; checkout?: string | null } = {}): string {
  const query: string[] = [];
  if (opts.prefix) query.push(`prefix=${encodeURIComponent(opts.prefix)}`);
  if (opts.focus) query.push(`focus=${encodeURIComponent(opts.focus)}`);
  if (opts.checkout) query.push(`checkout=${encodeURIComponent(opts.checkout)}`);
  const url = serverHref(serverId, 'files');
  return query.length ? `${url}?${query.join('&')}` : url;
}

/** One file's screen, read from `checkout` (the main checkout when absent). */
export function fileRoute(serverId: string, path: string, checkout?: string | null): string {
  let url = `/file?server=${encodeURIComponent(serverId)}&path=${encodeURIComponent(path)}`;
  if (checkout) url += `&checkout=${encodeURIComponent(checkout)}`;
  return url;
}
