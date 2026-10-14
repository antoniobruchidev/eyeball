export const MIN_FONT = 4;
export const MAX_FONT = 24;
/** Width of one xterm monospace cell, as a fraction of the font size. */
const CELL_WIDTH_EM = 0.6;

const clamp = (n: number) => Math.min(MAX_FONT, Math.max(MIN_FONT, n));

/** The font size at which `cols` columns fill the viewport width. */
export function fitFontSize(viewportWidth: number, cols: number): number {
  return clamp(Math.floor(viewportWidth / (cols * CELL_WIDTH_EM)));
}

/** Two-finger zoom: the font follows the change in finger distance. */
export function pinchFontSize(start: number, startDistance: number, distance: number): number {
  if (startDistance <= 0) return start;
  return clamp(Math.round((start * distance) / startDistance));
}

/** The font after a size frame: always fit, except that a repeated size
 * keeps the user's pinch (a different column count resets it). */
export function fontOnSize(a: {
  cols: number; lastCols: number | null; viewportWidth: number; current: number; pinched: boolean;
}): number {
  if (a.pinched && a.cols === a.lastCols) return a.current;
  return fitFontSize(a.viewportWidth, a.cols);
}

/** The font after the window width changes: refit, unless the size is not
 * known yet or the user has pinched (their zoom is kept). */
export function fontOnWidth(a: {
  cols: number | null; viewportWidth: number; current: number; pinched: boolean;
}): number {
  if (a.cols === null || a.pinched) return a.current;
  return fitFontSize(a.viewportWidth, a.cols);
}
