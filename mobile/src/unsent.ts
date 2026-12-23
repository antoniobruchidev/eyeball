import { useNavigation } from 'expo-router';
import { usePreventRemove } from 'expo-router/react-navigation';
import { useCallback, useEffect, useRef } from 'react';
import { askPerson } from './askPerson';

const QUESTION = { title: 'Throw away your recording?', body: 'It has not been sent.', button: 'Throw away' };

/** The recordings that end with their page. `free`: the person has let it go. */
interface Held { free: boolean; drop(): void }
const held = new Set<Held>();
/** While the question is open: where a yes leads, which is where the person wanted to go last. */
let next: (() => void) | null = null;

export const holdsRecording = (): boolean => [...held].some((h) => !h.free);

/** Goes where pages close, but asks first if a recording would be lost. */
export function leaveThen(go: () => void): void {
  if (!holdsRecording()) { go(); return; }
  const open = next !== null;
  next = go;
  if (open) return;
  // It may end by itself while the app is away: then there is nothing left to ask.
  let gone = false;
  void askPerson(QUESTION, () => { gone = !holdsRecording(); return !gone; }).then((yes) => {
    const to = next;
    next = null;
    if (!yes && !gone) return;
    for (const h of [...held]) { h.free = true; h.drop(); }
    to?.();
  });
}

/** While `active`, this page has a recording that was not sent, and does not close without a yes, after which `drop`
 * throws it away. The function returned says whether it may be sent now: not while the person is being asked. */
export function useUnsent(active: boolean, drop: () => void): () => boolean {
  const navigation = useNavigation();
  const mine = useRef<Held>({ free: false, drop });
  const dropNow = useRef(drop);
  dropNow.current = drop;
  useEffect(() => {
    if (!active) return;
    const h = { free: false, drop: () => dropNow.current() };
    mine.current = h;
    held.add(h);
    return () => { held.delete(h); };
  }, [active]);
  usePreventRemove(active, ({ data }) => {
    const close = () => navigation.dispatch(data.action);
    if (mine.current.free) close();
    else leaveThen(close);
  });
  return useCallback(() => next === null && !(held.has(mine.current) && mine.current.free), []);
}
