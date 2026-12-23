import { useNavigation } from 'expo-router';
import { usePreventRemove } from 'expo-router/react-navigation';
import { useEffect, useRef } from 'react';
import { askPerson } from './askPerson';

const QUESTION = { title: 'Throw away your recording?', body: 'It has not been sent.', button: 'Throw away' };

/** `hold`: the person is asked about it, so from now on only they send it. `drop`: throw it away. */
interface Ways { drop(): void; hold?(): void }
/** The recordings that end with their page. `free`: the person has let it go. */
interface Held extends Ways { free: boolean }
const held = new Set<Held>();

/** The open question, and where a yes leads: where the person wanted to go last. */
let open: { at: number; to: () => void } | null = null;
/** An open question covers the pages, so a tap on one after this long shows that the phone lost it. A buzz can be
 * tapped above it, and gives it more time. */
const LOST_AFTER_MS = { page: 1000, buzz: 120_000 };

export const holdsRecording = (): boolean => [...held].some((h) => !h.free);

/** Goes where pages close, but asks first if a recording would be lost. */
export function leaveThen(to: () => void, from: 'page' | 'buzz'): void {
  if (!holdsRecording()) {
    // An old question has nothing to decide any more.
    open = null;
    to();
    return;
  }
  if (open && Date.now() - open.at < LOST_AFTER_MS[from]) { open.to = to; return; }
  const mine = { at: Date.now(), to };
  open = mine;
  const about = [...held];
  for (const h of about) h.hold?.();
  // It may end by itself while the app is away: then there is nothing left to ask.
  let gone = false;
  const still = () => { gone = !holdsRecording(); return !gone && open === mine; };
  void askPerson(QUESTION, { still, limit: false }).then((yes) => {
    if (open !== mine) return;
    open = null;
    if (!yes && !gone) return;
    for (const h of about) { h.free = true; h.drop(); }
    mine.to();
  });
}

/** While `active`, this page has a recording that was not sent, and does not close without a yes. */
export function useUnsent(active: boolean, ways: Ways): void {
  const navigation = useNavigation();
  const mine = useRef<Held | null>(null);
  const now = useRef(ways);
  now.current = ways;
  useEffect(() => {
    if (!active) return;
    const h: Held = { free: false, drop: () => now.current.drop(), hold: () => now.current.hold?.() };
    mine.current = h;
    held.add(h);
    return () => { held.delete(h); };
  }, [active]);
  usePreventRemove(active, ({ data }) => {
    const close = () => navigation.dispatch(data.action);
    if (mine.current?.free) close();
    else leaveThen(close, 'page');
  });
}
