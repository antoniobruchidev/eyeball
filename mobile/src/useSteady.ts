import { useEffect, useRef, useState } from 'react';

/** The tap counts as it lifts, so what is under the finger must stay a moment longer. */
const AFTER_MS = 150;
/** A touch whose end never arrives does not hold the list for ever. */
const AT_MOST_MS = 5000;

/** `value` as it is, but unchanged while a finger is on it: a line that arrives then would push away the one being
 * pressed. Spread `touch` on the view around it. */
export function useSteady<T>(value: T): { shown: T; touch: { onTouchStart(): void; onTouchEnd(): void; onTouchCancel(): void } } {
  const [held, setHeld] = useState<{ value: T } | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const letGo = (ms: number) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setHeld(null), ms);
  };
  const shown = held ? held.value : value;
  return {
    shown,
    touch: {
      onTouchStart: () => { setHeld({ value: shown }); letGo(AT_MOST_MS); },
      onTouchEnd: () => letGo(AFTER_MS),
      onTouchCancel: () => letGo(AFTER_MS),
    },
  };
}
