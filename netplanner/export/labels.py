"""Labels as both exporters draw them: one line each.

Every label on a diagram is drawn on one line: plan title, device and
port names, link labels, site names, and text boxes (drawn line by line).
A name can still hold a line break, from an imported plan or a synced
config. Pillow can't measure such text (`textlength` raises, failing the
whole PNG export), and a PDF draws the break as a stray glyph. So both
exporters turn line breaks into spaces, and draw the same label either way.
"""

from __future__ import annotations

# Every character str.splitlines() treats as a line boundary.
_LINE_BREAKS = str.maketrans({
    "\r": " ", "\n": " ", "\x0b": " ", "\x0c": " ", "\x1c": " ", "\x1d": " ",
    "\x1e": " ", "\x85": " ", "\u2028": " ", "\u2029": " ",
})


def one_line(text: str) -> str:
    """`text` with each line break as a space; unchanged if it has none."""
    return text.translate(_LINE_BREAKS)
