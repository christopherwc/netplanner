"""Labels as both exporters draw them: one line each.

Every label on a diagram is drawn on one line: plan title, device and
port names, link labels, site names, and text boxes (drawn line by line).
A name can still hold a line break, from an imported plan or a synced
config. Pillow can't measure such text (`textlength` raises, failing the
whole PNG export), a PDF draws the break as a stray glyph, and the canvas
stacks the label over the line below it. So the card builder, the canvas
and both exporters pass every label through one_line, and draw the same
label everywhere; a new label drawn anywhere should too. site_title()
gives a site's name, or its placeholder when it has none.
"""

from __future__ import annotations

from netplanner.domain.entities import LINE_BREAK


def one_line(text: str) -> str:
    """`text` with each line break as a space ("\\r\\n" as one); unchanged
    if it has none. A line break is entities.LINE_BREAK, the same set text
    boxes and site notes break lines at."""
    return LINE_BREAK.sub(" ", text)


def site_title(name: str) -> str:
    """A site's name as drawn: one line, or "(unnamed site)" when it is
    empty or only whitespace and line breaks."""
    return one_line(name).strip() or "(unnamed site)"
