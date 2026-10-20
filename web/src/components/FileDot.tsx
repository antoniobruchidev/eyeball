import type { FileCategory } from '../types'

/** The CSS token that colours each category; image, audio and video share one
 * hue, as do lockfiles and everything else. */
const TOKEN: Record<FileCategory, string> = {
  python: 'python', ts: 'ts', js: 'js', css: 'css', html: 'html', markdown: 'markdown',
  config: 'config', image: 'media', audio: 'media', video: 'media', lock: 'other', other: 'other',
}

/** A file's type as a coloured dot, or a ring when it is a test. */
export function FileDot({ category, test }: { category: FileCategory; test?: boolean }) {
  return (
    <span
      className={'ft-dot' + (test ? ' ft-dot--test' : '')}
      style={{ ['--ft-c' as string]: `var(--ft-${TOKEN[category]})` }}
      aria-hidden="true"
    />
  )
}
