"""The code drawn on a terminal, read back module by module."""

import re

import segno

from eyeball import pairall
from eyeball.guide import qr

LINK = pairall.computer_link(
    "my-box.example.ts.net", 7307, True, "t" * 43, "p" * 32)
DARK, LIGHT = 16, 231  # black and white of the 256 colours, which themes leave alone
CELL = re.compile(r"\x1b\[38;5;(\d+);48;5;(\d+)m▀")


def modules(drawn):
    """The rows of modules, 1 for dark. Each cell is two: the upper half has the
    text's colour and the lower one the background's."""
    rows = []
    for line in drawn.split("\n"):
        assert line.endswith("\x1b[0m")
        cells = CELL.findall(line)
        assert CELL.sub("", line) == "\x1b[0m"  # nothing is left to the theme
        assert {int(c) for cell in cells for c in cell} <= {DARK, LIGHT}
        rows.append([int(int(upper) == DARK) for upper, _ in cells])
        rows.append([int(int(lower) == DARK) for _, lower in cells])
    return rows


def test_what_is_drawn_is_the_code_with_its_quiet_border():
    matrix = segno.make(LINK, error="l", micro=False).matrix
    size = len(matrix) + 8
    rows = modules(qr.draw(LINK, 200))
    assert size % 2 == 1 and len(rows) == size + 1  # a light row fills the last line
    assert all(len(row) == size for row in rows)
    inside = [row[4:-4] for row in rows[4:4 + len(matrix)]]
    assert inside == [list(row) for row in matrix]
    outside = rows[:4] + rows[4 + len(matrix):] + [
        row[:4] + row[-4:] for row in rows[4:4 + len(matrix)]]
    assert not any(any(row) for row in outside)


def test_only_a_code_that_fits_is_drawn():
    size = len(segno.make(LINK, error="l", micro=False).matrix) + 8
    assert size <= 80  # the link of a computer fits an ordinary window
    assert qr.draw(LINK, size) is not None
    assert qr.draw(LINK, size - 1) is None
