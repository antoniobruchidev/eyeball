import { useNavigation } from 'expo-router';
import { usePreventRemove } from 'expo-router/react-navigation';
import { useEffect, useRef } from 'react';
import { askPerson } from './askPerson';

const QUESTION = { title: 'Throw away your recording?', body: 'It has not been sent.', button: 'Throw away' };

/** The recordings that end with their page. `free`: the person has let it go. */
const held = new Set<{ free: boolean }>();
let asking = false;

export const holdsRecording = (): boolean => [...held].some((h) => !h.free);

/** Goes where all pages close, but asks first if a recording would be lost. */
export function leaveThen(go: () => void): void {
  if (!holdsRecording()) { go(); return; }
  if (asking) return;
  asking = true;
  void askPerson(QUESTION).then((yes) => {
    asking = false;
    if (!yes) return;
    for (const h of held) h.free = true;
    go();
  });
}

/** While `active`, this page has a recording that was not sent, and does not close without a yes. */
export function useUnsent(active: boolean): void {
  const navigation = useNavigation();
  const mine = useRef({ free: false });
  useEffect(() => {
    if (!active) return;
    const h = { free: false };
    mine.current = h;
    held.add(h);
    return () => { held.delete(h); };
  }, [active]);
  usePreventRemove(active, ({ data }) => {
    const close = () => navigation.dispatch(data.action);
    if (mine.current.free) close();
    else void askPerson(QUESTION).then((yes) => { if (yes) close(); });
  });
}
