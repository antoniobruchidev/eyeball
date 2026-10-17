import type { RoomMessage, RoomPage } from '../types'

/** Fold `incoming` into the cache: by id, ascending, and without anything the
 * owner has cleared. Ids are never reused, so "id <= cleared_through" is
 * exactly "was in the room when it was cleared". */
export function merge(prev: RoomMessage[], incoming: RoomMessage[], clearedThrough = 0): RoomMessage[] {
  const byId = new Map<number, RoomMessage>()
  for (const m of prev) byId.set(m.id, m)
  for (const m of incoming) byId.set(m.id, m)
  return [...byId.values()].filter(m => m.id > clearedThrough).sort((a, b) => a.id - b.id)
}

/** Refetch the newest page (which also carries deletions in it), then page
 * forward from the cache if a burst of messages left a gap before it. */
export async function syncRoom(
  prev: RoomMessage[],
  fetchPage: (after: number) => Promise<RoomPage>,
): Promise<RoomMessage[]> {
  const first = await fetchPage(0)
  let cleared = first.cleared_through
  let out = merge(prev, first.messages, cleared)
  const lastCached = prev.length ? prev[prev.length - 1].id : 0
  const oldestNew = first.messages.length ? first.messages[0].id : Infinity
  if (lastCached > 0 && oldestNew > lastCached + 1) {
    let after = lastCached
    for (;;) {
      const next = await fetchPage(after)
      cleared = Math.max(cleared, next.cleared_through)
      out = merge(out, next.messages, cleared)
      if (next.messages.length < 200) break
      after = next.messages[next.messages.length - 1].id
    }
  }
  return out
}

/** "You" for your own, "Owner" for the owner as a tester sees them. */
export function senderLabel(m: RoomMessage, isTester: boolean): string {
  if (m.mine) return 'You'
  if (isTester && m.sender.kind === 'owner') return 'Owner'
  return m.sender.name
}

export interface TextPart { text: string; href?: string }

/** Split text into plain runs and http(s) links. Anything else that looks
 * like a link (javascript:, data:) stays plain text. */
export function linkify(text: string): TextPart[] {
  const parts: TextPart[] = []
  const re = /https?:\/\/[^\s<>]+/g
  let last = 0
  for (const match of text.matchAll(re)) {
    const start = match.index
    // Sentence punctuation after a link is not part of it.
    const url = match[0].replace(/[.,;:!?)\]}'"]+$/, '')
    let ok = false
    try { ok = ['http:', 'https:'].includes(new URL(url).protocol) } catch { /* plain text */ }
    if (!ok) continue
    if (start > last) parts.push({ text: text.slice(last, start) })
    parts.push({ text: url, href: url })
    last = start + url.length
  }
  if (last < text.length) parts.push({ text: text.slice(last) })
  return parts
}
