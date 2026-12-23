/** Window width from which the list stays on the left and the page is on the right. */
export const WIDE_MIN_WIDTH = 700;
/** Width of that list. */
export const LIST_WIDTH = 320;
/** Page width from which the checks and the open check sit side by side. */
export const SPLIT_MIN_WIDTH = 768;
/** Screen short side under which the device is a phone, locked to portrait. */
export const PHONE_MAX_SHORT_SIDE = 600;

/** By the live window, so iPad Split View at phone width gets the phone layout. */
export function isWide(width: number): boolean {
  return width >= WIDE_MIN_WIDTH;
}

/** What a page has of a window of `width`. */
export function paneWidth(width: number): number {
  return isWide(width) ? width - LIST_WIDTH : width;
}

/** By the width of the page. */
export function isSplit(width: number): boolean {
  return width >= SPLIT_MIN_WIDTH;
}

/** By the physical screen, never the window: a narrow iPad window is not a phone. */
export function isPhone(width: number, height: number): boolean {
  return Math.min(width, height) < PHONE_MAX_SHORT_SIDE;
}
