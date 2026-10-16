/** Claude's spinner and token count repaint several times a second while it
 * works, so a terminal this long without output means Claude has stopped. */
export const AWAKE_AFTER_OUTPUT_MS = 15_000;

/** Whether the terminal screen should hold the phone awake. A sleeping
 * screen sends the app to the background, which drops the live view and
 * cuts a spoken reply short, so it is held while Claude is answering:
 * while output is still arriving, and for as long as a reply is read aloud.
 * Otherwise the phone sleeps as it normally would. */
export function staysAwake({ now, lastOutputAt, speaking }: {
  now: number; lastOutputAt: number | null; speaking: boolean;
}): boolean {
  if (speaking) return true;
  return lastOutputAt !== null && now - lastOutputAt < AWAKE_AFTER_OUTPUT_MS;
}
