/** Window width from which the queue and the check sit side by side. */
export const SPLIT_MIN_WIDTH = 768;
/** Screen short side under which the device is a phone, locked to portrait. */
export const PHONE_MAX_SHORT_SIDE = 600;

/** By the live window, so iPad Split View at phone width gets the phone layout. */
export function isSplit(width: number): boolean {
  return width >= SPLIT_MIN_WIDTH;
}

/** By the physical screen, never the window: a narrow iPad window is not a phone. */
export function isPhone(width: number, height: number): boolean {
  return Math.min(width, height) < PHONE_MAX_SHORT_SIDE;
}
