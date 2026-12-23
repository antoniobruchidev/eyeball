"""A QR code for a terminal, drawn with half blocks: two rows of the code in
one line of text."""

from __future__ import annotations

import segno

_BORDER = 4  # light modules on every side, without which a camera finds nothing
# Black and white of the 256 colours. A theme may change the first sixteen, and
# its "white" and "black" may be two greys.
_DARK, _LIGHT = 16, 231
_UPPER_HALF = "\u2580"  # in the text's colour; the lower half has the background's
_RESET = "\x1b[0m"


def draw(text: str, width: int) -> str | None:
    """The code of `text` for a terminal `width` columns wide, or None if it
    does not fit. Both colours are set everywhere, so it is dark on light on a
    dark terminal too."""
    rows = list(segno.make(text, error="l", micro=False).matrix_iter(border=_BORDER))
    if len(rows[0]) > width:
        return None
    if len(rows) % 2:
        rows.append(bytearray(len(rows[0])))  # light, more of the border
    return "\n".join(
        "".join(
            f"\x1b[38;5;{_DARK if upper else _LIGHT};48;5;{_DARK if lower else _LIGHT}m"
            f"{_UPPER_HALF}"
            for upper, lower in zip(top, bottom)
        ) + _RESET
        for top, bottom in zip(rows[::2], rows[1::2])
    )
