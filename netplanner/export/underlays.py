"""Underlay pictures prepared for the exporters.

Both exporters draw an underlay the same way: decode the stored PNG,
fade it toward the page color by its opacity, and place the result.
Fading is done here, once, with Pillow rather than with each backend's
own alpha support, because reportlab's fill alpha does not apply to
drawImage — a PDF would otherwise show every underlay at full strength
while the PNG and the canvas show it faded.
"""

from __future__ import annotations

import base64
import io
import warnings

from PIL import Image

from netplanner.domain.entities import UNDERLAY_MAX_SIDE_PX
from netplanner.persistence.checks import CheckError, shown

from .renderer import UnderlayShape
from .styles import DIAGRAM_BG

# The importer never stores anything larger than this, so a picture past
# it was put there by hand or by a damaged file. Checked against the
# header before the pixels are decoded, which is what keeps a small,
# highly compressed PNG from expanding into gigabytes here.
MAX_UNDERLAY_PIXELS = UNDERLAY_MAX_SIDE_PX * UNDERLAY_MAX_SIDE_PX


class UnderlayUnreadable(CheckError):
    """A stored underlay picture the exporters can't draw.

    A CheckError, so reason() quotes its message whole: NetPlanner
    writes it, so the limit it names is never cut off. The exporters
    report it as an unreadable underlay, not as a failure to write the
    destination, though Pillow's own errors for it are OSErrors.
    """


def faded_underlay(shape: UnderlayShape, size: tuple[int, int] | None = None) -> Image.Image:
    """The underlay as an opaque RGB image, faded toward the page color.

    Transparent regions of the source become page color, as they look on
    the canvas. `size` resizes the result; None keeps the stored pixels
    (the PDF exporter lets reportlab do the scaling).

    Raises:
        UnderlayUnreadable: the stored data is not valid base64 or not a
            picture Pillow can decode, or the picture is larger than an
            import could have produced.
    """
    try:
        raw = base64.b64decode(shape.image_png_b64, validate=True)
        # Pillow warns at its own, much larger, bomb threshold. The check
        # below is the one that decides; the warning would only be noise —
        # or, under a warnings-as-errors test run, a different exception
        # than the one this function documents.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            source = Image.open(io.BytesIO(raw))
            if (source.width * source.height > MAX_UNDERLAY_PIXELS
                    or max(source.width, source.height) > UNDERLAY_MAX_SIDE_PX):
                problem = (
                    f"it is {source.width}x{source.height} pixels, over the "
                    f"{UNDERLAY_MAX_SIDE_PX}x{UNDERLAY_MAX_SIDE_PX} limit"
                )
            else:
                picture = source.convert("RGBA")  # decodes the pixels
                problem = ""
    except (ValueError, OSError, SyntaxError, EOFError, Image.DecompressionBombError) as exc:
        # Not base64 (binascii.Error is a ValueError), not a picture
        # (UnidentifiedImageError is an OSError), cut short or damaged:
        # Pillow's decoders also raise SyntaxError for a corrupt file and
        # EOFError for one that ends early. Named by its class only: the
        # decoder's text is no help to the user.
        problem = f"it could not be decoded ({type(exc).__name__})"
    if problem:
        # Raised outside the handler: nothing of the picture's data
        # travels with the error.
        # Which picture, and what to do: one damaged underlay stops the
        # whole export, so the user needs to find it (#202).
        which = f"the underlay {shown(shape.name, 60)}" if shape.name else "an underlay picture"
        raise UnderlayUnreadable(
            f"{which} could not be drawn: {problem}. Delete it from the canvas (and "
            "import the picture again if you still need it), then export"
        )
    page = Image.new("RGBA", picture.size, DIAGRAM_BG)
    flattened = Image.alpha_composite(page, picture)
    faded = Image.blend(page, flattened, max(0.0, min(1.0, shape.opacity))).convert("RGB")
    if size is not None and size != faded.size:
        faded = faded.resize(size, Image.Resampling.LANCZOS)
    return faded
