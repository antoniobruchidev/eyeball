import { visible } from './visible'

/** With a scheme, or with a dot between a name and an ending: also where it is no address, as in README.md. */
const LIKE_ADDRESS = /[a-z][a-z0-9+.-]*:\/\/|https?:|www\.|[\p{L}\p{N}-][.\u3002]\p{L}{2,}/iu

/** What the reader has to be told of a link: nothing if its text is the address, else the address, and that first
 * where the text could be taken for another one. */
export function linkShows(text: string, href: string): 'text' | 'text, then address' | 'address' {
  if (isAddress(text, href)) return 'text'
  // As a reader sees it: without what hides, and with signs that only look like a dot as one.
  const seen = text.replace(/\p{Default_Ignorable_Code_Point}/gu, '').normalize('NFKC')
  return !seen.trim() || LIKE_ADDRESS.test(seen) ? 'address' : 'text, then address'
}

/** `href` without a name and password before the host, which can look like the host itself. */
export function addressShown(href: string): string {
  try {
    const url = new URL(href)
    if (!url.username && !url.password) return href
    url.username = url.password = ''
    return url.href
  } catch {
    return href
  }
}

/** Whether `text` is `href` written out, with or without the scheme. A host with letters of other scripts is not:
 * they can look like those of another host. Nor is one with a name before it, for the same reason. */
function isAddress(text: string, href: string): boolean {
  if (visible(text, true) !== text) return false
  const whole = /^https?:\/\//i.test(text) ? text : `${href.slice(0, href.indexOf('/'))}//${text}`
  const host = /^[^/]*\/\/([^/?#]*)/.exec(whole)?.[1] ?? ''
  try {
    // eslint-disable-next-line no-control-regex
    return /^[\x21-\x3f\x41-\x7e]+$/.test(host) && new URL(whole).href === new URL(href).href
  } catch {
    return false
  }
}
