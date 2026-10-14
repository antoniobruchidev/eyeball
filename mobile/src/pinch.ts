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
