"""Export a NetworkPlan to PNG using Pillow.

Drawn at 2x resolution then downsampled for antialiasing, or at a
smaller scale for a plan too large for that (see MAX_CANVAS_PIXELS),
with the text sized to match. Nodes are the
same three-section cards the GUI shows (header / type band / interface
IP+MAC blocks); Pillow has no native dashed lines, so dashes are drawn
segment-by-segment.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from netplanner.domain.model import NetworkPlan
from netplanner.errors import ExportError
from netplanner.persistence.checks import (
    failure_frames,
    failure_summary,
    os_reason,
    path_text,
    reason,
    shown,
)

from .atomic import atomic_path
from .geometry import label_anchor, lift_above_line
from .labels import one_line, site_title
from .nodecard import (
    CONFIG_H,
    ENCLOSURE_H,
    FOOTER_H,
    HARDWARE_H,
    HEADER_H,
    IFACE_BLOCK_H,
    LOOPBACK_H,
    MODEL_H,
    NATIVE_VLAN_H,
    NOTES_LINE_H,
    PAD,
    STRIPE_ALPHA,
    STRIPE_SPACING,
    STRIPE_WIDTH,
    TYPE_BAND_H,
    VLAN_CHIP_GAP,
    VLAN_CHIP_H,
    VLAN_CHIP_W,
)
from .renderer import build_scene
from .styles import DIAGRAM_BG, link_style_for_value
from .underlays import UnderlayUnreadable, faded_underlay
from .vlans import MUTED_COLOR, MUTED_TEXT

SCALE = 2  # supersample factor for crisper output
# The most pixels the supersampled drawing may have: 96 MB as RGB. With
# sites, the tint overlay and its composite hold up to four canvas-sized
# images at once, so an export at the cap peaks around 500 MB. A typical
# plan draws about 7 million, well under it. The scene is sized from
# where the plan's objects sit, so two devices millions of units apart
# would otherwise ask Pillow for billions of pixels. Past this the plan
# is drawn at a smaller scale, and the PNG comes out smaller to match.
MAX_CANVAS_PIXELS = 32_000_000
MAX_DASHES = 10_000  # per edge; see _dashed_line
TEXT_COLOR = "#111111"
MAC_COLOR = "#777777"
# Sourced from styles so the page and annotation fills can't drift.
BG_COLOR = DIAGRAM_BG
TITLE_OFFSET = 40  # room reserved above the diagram for the plan title


logger = logging.getLogger(__name__)


def export_png(plan: NetworkPlan, path: Path, vlan_filter: set[int] | None = None) -> None:
    """Render the plan to PNG; drawn at 2x then downsampled for antialiasing.

    A plan too large for that is drawn at a smaller scale, so the PNG
    comes out smaller, with a warning in the log file.

    Failures are logged (a rendering failure short, with its frames) and
    re-raised as ExportError
    naming the plan, the destination, and the scene size — enough to
    tell an unwritable path from a rendering bug from the message alone.
    """
    scene = build_scene(plan, vlan_filter)
    logger.info(
        "Exporting plan %s (%d devices, %d links) to PNG %s (%.0fx%.0f px)",
        shown(plan.name), len(plan.devices), len(plan.links), path_text(path),
        scene.width, scene.height,
    )
    try:
        _export_png_impl(scene, path)
    except UnderlayUnreadable as exc:  # the plan's picture, as for a PDF
        logger.error("PNG export of plan %s stopped: %s\n%s",
                     shown(plan.name), failure_summary(exc), failure_frames(exc))
        message = f"Could not export plan {shown(plan.name)} as a PNG: {exc}"  # as for a PDF
    except OSError as exc:
        logger.exception("PNG export failed writing %s", path_text(path))
        raise ExportError(
            f"Could not write PNG for plan {shown(plan.name)} to {path_text(path)}: "
            f"{os_reason(exc)}"
        ) from exc
    except Exception as exc:  # a rendering bug
        # Logged short, as for a PDF (see export_pdf).
        logger.error("PNG rendering failed for plan %s: %s\n%s",
                     shown(plan.name), failure_summary(exc), failure_frames(exc))
        message = (
            f"PNG rendering failed for plan {shown(plan.name)} "
            f"({len(plan.devices)} devices, scene {scene.width:.0f}x{scene.height:.0f}): "
            f"{reason(exc)}"
        )
    else:
        logger.debug("PNG export complete: %s", path_text(path))
        return
    raise ExportError(message)  # outside the handler, as for a PDF


def _render_scale(scene) -> float:
    """SCALE, or less if the supersampled drawing would pass MAX_CANVAS_PIXELS.

    The canvas is at least one pixel high, so for an extremely thin scene
    the square-root guess is corrected to keep within the budget.
    """
    width = max(1, int(scene.width))
    height = max(1, int(scene.height) + TITLE_OFFSET)
    if width * height * SCALE * SCALE <= MAX_CANVAS_PIXELS:
        return SCALE
    scale = math.sqrt(MAX_CANVAS_PIXELS / (width * height))
    rows = max(1, int(height * scale))
    scale = min(scale, MAX_CANVAS_PIXELS / (rows * width))
    logger.warning(
        "Scene %.0fx%.0f is too large to draw at %dx; drawing at %.3fx, so the PNG is "
        "%.0f%% of full size",
        scene.width, scene.height, SCALE, scale, 100 * scale / SCALE,
    )
    return scale


class _OneLineDraw(ImageDraw.ImageDraw):
    """Draws and measures each label on one line (see labels.one_line):
    Pillow's textlength raises on a line break, failing the whole export.
    Covers the two text methods this exporter calls, text and textlength;
    a new one (textbbox, multiline_text) needs adding here."""

    def text(self, xy, text, *args, **kwargs):
        if isinstance(text, str):
            text = one_line(text)
        return super().text(xy, text, *args, **kwargs)

    def textlength(self, text, *args, **kwargs):
        if isinstance(text, str):
            text = one_line(text)
        return super().textlength(text, *args, **kwargs)


def _text_draw(img: Image.Image, font) -> ImageDraw.ImageDraw:
    """A Draw for `img` whose text, measured or drawn, uses `font` if given."""
    draw = _OneLineDraw(img)
    if font is not None:
        draw.font = font
    return draw


def _export_png_impl(scene, path: Path) -> None:
    """The actual Pillow drawing behind export_png()."""
    scale = _render_scale(scene)
    w = max(1, int(int(scene.width) * scale))
    h = max(1, int((int(scene.height) + TITLE_OFFSET) * scale))
    img = Image.new("RGB", (w, h), BG_COLOR)
    # Pillow's default font is 10 px whatever the scale, so a drawing
    # shrunk to fit gets a font shrunk with it; otherwise its text would
    # overrun the cards. At the usual 2x it is left exactly as it was.
    font = None if scale == SCALE else ImageFont.load_default(size=max(1.0, 10 * scale / SCALE))
    draw = _text_draw(img, font)

    draw.text((20 * scale, 12 * scale), scene.title, fill=TEXT_COLOR)
    off = TITLE_OFFSET * scale  # vertical shift below the title area

    # Underlays at the very back: the floor plan everything sits on.
    for u in scene.underlays:
        size = (max(1, round(u.width * scale)), max(1, round(u.height * scale)))
        img.paste(faded_underlay(u, size), (round(u.x * scale), round(u.y * scale + off)))

    # Sites next: they are backdrops for everything else. Their tints
    # are composited rather than drawn as solid color blended toward
    # the page, so an underlay beneath a site still shows through it.
    if scene.sites:
        tints = Image.new("RGBA", img.size, (0, 0, 0, 0))
        tint_draw = ImageDraw.Draw(tints)
        for s in scene.sites:
            left, top = s.x * scale, s.y * scale + off
            right, bottom = left + s.width * scale, top + s.height * scale
            tint_draw.rounded_rectangle(
                (left, top, right, bottom), radius=8 * scale, fill=_with_alpha(s.color, 0.08)
            )
            tint_draw.rectangle(
                (left, top, right, top + 26 * scale), fill=_with_alpha(s.color, 0.20)
            )
        img = Image.alpha_composite(img.convert("RGBA"), tints).convert("RGB")
        draw = _text_draw(img, font)
    for s in scene.sites:
        left, top = s.x * scale, s.y * scale + off
        right, bottom = left + s.width * scale, top + s.height * scale
        draw.rounded_rectangle(
            (left, top, right, bottom), radius=8 * scale,
            outline=s.color, width=max(1, int(1.5 * scale)),
        )
        draw.text(
            (left + 10 * scale, top + 13 * scale),
            site_title(s.name), fill=s.color, anchor="lm",
        )
        ny = top + 26 * scale + 7 * scale
        for line in s.notes_lines:
            draw.text((left + 10 * scale, ny), line, fill=s.color, anchor="lm")
            ny += 10 * scale

    # Edges first so they render under the node cards
    for e in scene.edges:
        lstyle = link_style_for_value(e.link_type)
        p1 = (e.x1 * scale, e.y1 * scale + off)
        p2 = (e.x2 * scale, e.y2 * scale + off)
        width = max(1, int(lstyle.width * scale))
        if lstyle.dash:
            _dashed_line(draw, p1, p2, lstyle.color, width, [v * scale for v in lstyle.dash])
        else:
            draw.line((*p1, *p2), fill=lstyle.color, width=width)
        if e.label:
            mid = lift_above_line(
                (p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2,
                p1[0], p1[1], p2[0], p2[1], 8 * scale,
            )
            draw.text(mid, e.label, fill=lstyle.color, anchor="mm")

    # Node cards
    for n in scene.nodes:
        card = n.card
        left = n.x * scale
        top = n.y * scale + off
        right = left + card.width * scale
        bottom = top + card.height * scale

        # Background + border
        # Dim devices excluded by an active VLAN filter. Pillow has no
        # alpha on a plain fill here, so blend the card color toward the
        # page background instead — visually equivalent at this opacity.
        if card.matches_filter:
            card_fill, card_stroke = card.fill, card.stroke
        else:
            card_fill, card_stroke = _blend(card.fill, DIAGRAM_BG, 0.25), MUTED_COLOR
        draw.rounded_rectangle(
            (left, top, right, bottom),
            radius=6 * scale,
            fill=card_fill,
            outline=card_stroke,
            width=max(1, round(scale)),
        )

        if card.striped:
            _draw_status_stripes(
                img, left, top, card.width * scale, card.height * scale,
                card.stripe_colors, scale,
            )

        # Header: bold-ish name (default font; Pillow has no true bold here)
        draw.text(
            (left + 8 * scale, top + HEADER_H * scale / 2),
            card.name,
            fill=TEXT_COLOR,
            anchor="lm",
        )

        y = top + HEADER_H * scale

        # Device model: small italic-ish line under the name, only when set
        if card.device_model:
            draw.text(
                (left + 8 * scale, y + MODEL_H * scale / 2),
                card.device_model,
                fill="#555555",
                anchor="lm",
            )
            y += MODEL_H * scale

        # Blade systems: the bay a node sits in, or an enclosure's fill
        if card.enclosure_line:
            draw.text(
                (left + 8 * scale, y + ENCLOSURE_H * scale / 2),
                card.enclosure_line,
                fill=card.stroke,
                anchor="lm",
            )
            y += ENCLOSURE_H * scale

        # Server hardware: what is fitted, under the model
        for line in card.hardware_lines:
            draw.text(
                (left + 8 * scale, y + HARDWARE_H * scale / 2),
                line,
                fill="#555555",
                anchor="lm",
            )
            y += HARDWARE_H * scale

        # Type band
        draw.rectangle(
            (left, y, right, y + TYPE_BAND_H * scale),
            fill=card.stroke,
        )
        draw.text(
            ((left + right) / 2, y + TYPE_BAND_H * scale / 2),
            card.type_label.upper(),
            fill="#ffffff",
            anchor="mm",
        )
        y += TYPE_BAND_H * scale

        # Native VLAN: shown for every device on the network (default VLAN 1)
        if card.native_vlan_line:
            draw.text(
                (left + 8 * scale, y + NATIVE_VLAN_H * scale / 2),
                card.native_vlan_line,
                fill="#333333",
                anchor="lm",
            )
            y += NATIVE_VLAN_H * scale

        # Loopback IP: single line, only when set
        if card.loopback_line:
            draw.text(
                (left + 8 * scale, y + LOOPBACK_H * scale / 2),
                card.loopback_line,
                fill="#333333",
                anchor="lm",
            )
            y += LOOPBACK_H * scale

        # Config attachment indicator
        if card.config_line:
            draw.text(
                (left + 8 * scale, y + CONFIG_H * scale / 2),
                card.config_line,
                fill="#7627bb",
                anchor="lm",
            )
            y += CONFIG_H * scale

        # Interface blocks: name+IP, MAC beneath in gray, VLAN beneath that in blue
        for block in card.iface_blocks:
            if block.terminal:
                # Field wiring: the terminal's name is all there is to show.
                draw.text(
                    (left + 8 * scale, y + block.height * scale / 2),
                    block.top,
                    fill=TEXT_COLOR,
                    anchor="lm",
                )
                y += block.height * scale
                continue
            draw.text(
                (left + 8 * scale, y + IFACE_BLOCK_H * scale * 0.18),
                block.top,
                fill=TEXT_COLOR,
                anchor="lm",
            )
            draw.text(
                (left + 16 * scale, y + IFACE_BLOCK_H * scale * 0.5),
                block.mac,
                fill=MAC_COLOR,
                anchor="lm",
            )
            chip_x = left + 16 * scale
            chip_cy = y + IFACE_BLOCK_H * scale * 0.82
            for chip_color in block.vlan_colors:
                fill = MUTED_COLOR if not block.matches_filter else chip_color
                draw.rectangle(
                    (
                        chip_x, chip_cy - VLAN_CHIP_H * scale / 2,
                        chip_x + VLAN_CHIP_W * scale, chip_cy + VLAN_CHIP_H * scale / 2,
                    ),
                    fill=fill,
                )
                chip_x += (VLAN_CHIP_W + VLAN_CHIP_GAP) * scale
            text_x = chip_x + 3 * scale if block.vlan_colors else left + 16 * scale
            draw.text(
                (text_x, chip_cy),
                block.vlan,
                fill=MUTED_TEXT if not block.matches_filter else "#1a56db",
                anchor="lm",
            )
            y += block.height * scale

        if card.more_count:
            draw.text(
                (left + 8 * scale, y + FOOTER_H * scale / 2),
                f"+{card.more_count} more…",
                fill=MAC_COLOR,
                anchor="lm",
            )
            y += FOOTER_H * scale

        # Notes: wrapped lines below a separator, only when set
        if card.notes_lines:
            y += PAD * scale / 2
            draw.line(
                (left + 4 * scale, y, right - 4 * scale, y),
                fill=card.stroke, width=max(1, round(scale)),
            )
            y += 2 * scale
            for line in card.notes_lines:
                draw.text(
                    (left + 8 * scale, y + NOTES_LINE_H * scale / 2),
                    line,
                    fill="#444444",
                    anchor="lm",
                )
                y += NOTES_LINE_H * scale

    # Port labels after the cards: anchored beside the card edge, but a
    # neighbouring card can still overlap that spot, and last drawn wins.
    for e in scene.edges:
        ax, ay = e.x1 * scale, e.y1 * scale + off
        bx, by = e.x2 * scale, e.y2 * scale + off
        for port, (cx, cy), (tx, ty), (half_w, half_h) in (
            (e.a_port, (ax, ay), (bx, by), e.a_half),
            (e.b_port, (bx, by), (ax, ay), e.b_half),
        ):
            if not port:
                continue
            text_w = draw.textlength(port)
            px, py = label_anchor(
                cx, cy, tx, ty, half_w * scale, half_h * scale,
                text_w, 7 * scale, gap=6 * scale, lift=7 * scale,
            )
            draw.text((px, py), port, fill=MAC_COLOR, anchor="mm")

    # Text annotations last so they sit above cards if they overlap.
    for text_shape in scene.texts:
        # Light panel behind the text, matching the canvas.
        line_h = text_shape.font_size * 1.35 * scale
        panel_h = len(text_shape.lines) * line_h + 8 * scale
        draw.rounded_rectangle(
            (
                text_shape.x * scale - 4 * scale,
                text_shape.y * scale + off - 4 * scale,
                text_shape.x * scale + text_shape.width * scale + 4 * scale,
                text_shape.y * scale + off + panel_h,
            ),
            radius=3 * scale,
            fill=DIAGRAM_BG,
        )
        ty = text_shape.y * scale + off
        line_height = text_shape.font_size * 1.35 * scale
        for line in text_shape.lines:
            draw.text(
                (text_shape.x * scale, ty),
                line,
                fill=text_shape.color,
                anchor="la",
            )
            ty += line_height

    # Downsample for antialiasing
    # Image.Resampling.LANCZOS, not the Image.LANCZOS alias: the alias
    # still resolves at runtime but is absent from Pillow's type stubs,
    # and the enum is where the constant has actually lived since 9.1.
    out = (max(1, round(w / SCALE)), max(1, round(h / SCALE)))
    img = img.resize(out, Image.Resampling.LANCZOS)
    # Atomically, as for a PDF: a failed write leaves the old file.
    with atomic_path(path) as target:
        img.save(target, "PNG")


def _draw_status_stripes(
    img: Image.Image, left: float, top: float, w: float, h: float, colors: list[str],
    scale: float = SCALE,
) -> None:
    """Overlay diagonal stripes across a card for its status tag.

    Pillow has no native path clipping, so this composites with masks:
    for each color in `colors`, a mask marks only that color's diagonal
    lines (every len(colors)-th line, offset by the color's position,
    so multiple colors interleave — e.g. red/black alternating for
    BROKEN). Each per-color mask is multiplied by a rounded-rect shape
    mask so stripes stay inside the card, then pasted onto the main
    image — leaving everything else untouched.
    """
    w_i, h_i = int(w), int(h)
    if w_i <= 0 or h_i <= 0 or not colors:
        return

    shape_mask = Image.new("L", (w_i, h_i), 0)
    ImageDraw.Draw(shape_mask).rounded_rectangle((0, 0, w_i, h_i), radius=6 * scale, fill=255)

    span = w_i + h_i
    step = STRIPE_SPACING * scale
    width = max(1, int(STRIPE_WIDTH * scale))

    for color_index, color in enumerate(colors):
        stripe_mask = Image.new("L", (w_i, h_i), 0)
        stripe_draw = ImageDraw.Draw(stripe_mask)
        # Start at this color's slot and jump len(colors) slots per
        # line so the colors interleave rather than overpaint.
        offset = -span + color_index * step
        while offset < span:
            stripe_draw.line((offset, 0, offset + h_i, h_i), fill=255, width=width)
            offset += step * len(colors)

        combined_mask = ImageChops.multiply(stripe_mask, shape_mask)
        # Scale the mask by the stripe alpha so paste() blends the
        # stripes semi-transparently, keeping card text readable.
        combined_mask = combined_mask.point(lambda v: int(v * STRIPE_ALPHA))
        stripe_fill = Image.new("RGB", (w_i, h_i), color)
        img.paste(stripe_fill, (int(left), int(top)), mask=combined_mask)


def _rgb(value: str) -> tuple[int, int, int]:
    """Parse a #rrggbb hex color."""
    value = value.lstrip("#")
    # Spelled out rather than built by a generator: a comprehension
    # produces tuple[int, ...], which is the wrong shape for a
    # color and would let a four-channel value through unnoticed.
    return (
        int(value[0:2], 16),
        int(value[2:4], 16),
        int(value[4:6], 16),
    )


def _with_alpha(color: str, alpha: float) -> tuple[int, int, int, int]:
    """A #rrggbb color as RGBA with the given 0..1 opacity."""
    return (*_rgb(color), int(alpha * 255))


def _blend(color: str, toward: str, amount: float) -> tuple[int, int, int]:
    """Mix `color` toward `toward`; used to fake alpha for dimmed cards."""
    a, b = _rgb(color), _rgb(toward)
    return (
        int(a[0] * amount + b[0] * (1 - amount)),
        int(a[1] * amount + b[1] * (1 - amount)),
        int(a[2] * amount + b[2] * (1 - amount)),
    )


def _dashed_line(draw, p1, p2, color, width, pattern) -> None:
    """Draw a dashed line segment-by-segment (Pillow has no native dashes).

    Even-indexed pattern entries are drawn, odd-indexed are gaps, matching
    the (on, off, on, off, ...) convention used by Qt and reportlab.
    """
    x1, y1 = p1
    x2, y2 = p2
    total = math.hypot(x2 - x1, y2 - y1)
    if total == 0:
        return
    # Dashes under 2 px read as solid anyway, and a very long edge would
    # cost a Python call per dash (millions, across a huge plan), so both
    # are drawn as one solid line instead.
    if min(pattern) < 2 or total / sum(pattern) > MAX_DASHES:
        draw.line((x1, y1, x2, y2), fill=color, width=width)
        return
    ux, uy = (x2 - x1) / total, (y2 - y1) / total
    dist = 0.0
    i = 0
    while dist < total:
        seg = min(pattern[i % len(pattern)], total - dist)
        if i % 2 == 0:
            sx, sy = x1 + ux * dist, y1 + uy * dist
            ex, ey = x1 + ux * (dist + seg), y1 + uy * (dist + seg)
            draw.line((sx, sy, ex, ey), fill=color, width=width)
        dist += seg
        i += 1
