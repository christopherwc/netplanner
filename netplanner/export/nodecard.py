"""Shared node "card" layout for device rendering.

Devices are drawn as multi-section cards, identically in the GUI and
in PDF/PNG exports:

    +-----------------------------+
    | name                (glyph) |   header
    | Cisco ISR 4331               |   device model (optional, under name)
    |==============================|
    |         device type          |   type band (filled with type color)
    |==============================|
    | Native VLAN: 1                |   native VLAN (omitted when only field-wired)
    | Loopback: 10.255.0.1/32      |   loopback section (optional)
    | 2 config files attached      |   config indicator (optional)
    |------------------------------|
    | eth0  10.0.1.1/24            |   one block per interface:
    |   00:00:00:00:00:00          |     MAC line
    |   VLAN 10                    |     VLAN line: "VLAN 10" or "Trunk: 10,20,30"
    | in1                          |   a field-wiring terminal: name line only
    | ...                          |
    | +N more...                   |   overflow past MAX_IFACE_BLOCKS
    |------------------------------|
    | Notes: uplink to core...     |   notes section (optional, wrapped)
    +-----------------------------+

Card sizing lives here so the canvas and the renderer always agree on
node geometry. All sections beyond the header and type band are optional
and only take up space when the underlying field is non-empty; the
native-VLAN line is shown for every device on the network, and left off
one wired only through field terminals (a card reader, a door contact).

Every device also carries a DeviceStatus tag that changes how the whole
card is painted, independent of its layout:
    - ACTIVE:  normal type colors, no overlay (the default).
    - PLANNED: normal type colors, plus a diagonal gray stripe overlay
               drawn across the card by each renderer.
    - BROKEN:  normal type colors, plus a diagonal stripe overlay
               alternating red and black (hazard-tape style) so failed
               equipment stands out at a glance.
This module only computes *what* to draw (fill/stroke/stripe_colors);
the actual stripe painting happens per-renderer since Qt, reportlab,
and Pillow each clip shapes differently.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from netplanner.domain.catalog import find_template
from netplanner.domain.entities import Device, DeviceStatus, DeviceType, hardware_summary

from .labels import one_line

if TYPE_CHECKING:
    from netplanner.domain.model import NetworkPlan

# Geometry constants (canvas pixels == export points).
NODE_W = 190.0
HEADER_H = 22.0
MODEL_H = 14.0          # device-model line, shown under the name when set
ENCLOSURE_H = 13.0      # blade line: "Nodes: 3/12 bays", or "Bay 3 of enc1"
HARDWARE_H = 13.0       # one server hardware line (CPUs, RAM, drives), when fitted
HARDWARE_MAX_LINES = 3  # the hardware summary wraps, then is cut with an ellipsis
HARDWARE_CHARS_PER_LINE = 34  # rough wrap width at the hardware line's 7pt font
TYPE_BAND_H = 16.0
NATIVE_VLAN_H = 16.0    # single line, shown unless the device is only field-wired
LOOPBACK_H = 16.0       # single line, shown when a loopback IP is set
CONFIG_H = 14.0         # single line, shown when configs are attached
IFACE_BLOCK_H = 34.0    # name+IP line, MAC line, VLAN line
TERMINAL_BLOCK_H = 14.0  # field-wiring terminal: the name line alone
FOOTER_H = 14.0         # "+N more..." row
NOTES_LINE_H = 12.0
NOTES_MAX_LINES = 3     # notes are capped and truncated with an ellipsis
PAD = 6.0
MAX_IFACE_BLOCKS = 6    # cap so many-port switches stay readable
NOTES_CHARS_PER_LINE = 30  # rough wrap width for the notes section
MAX_VLAN_CHIPS = 6      # color chips drawn per interface before truncating
VLAN_CHIP_W = 5.0       # width of one VLAN color chip
VLAN_CHIP_H = 5.0
VLAN_CHIP_GAP = 1.5

# Status tag styling — shared by canvas + both exporters so a device
# looks identical everywhere regardless of its deployment status.
# Renderers draw diagonal stripes by cycling through a card's
# stripe_colors list, one color per line, so a single-color list gives
# a uniform hatch and a two-color list alternates (hazard-tape style).
STRIPE_PLANNED = "#b0b0b0"          # gray hatch for planned devices
STRIPE_BROKEN = ("#c5221f", "#111111")  # alternating red/black for broken devices
STRIPE_SPACING = 10.0               # px between parallel stripe lines
STRIPE_WIDTH = 2.0
STRIPE_ALPHA = 0.45                 # stripe opacity, so card text stays readable


@dataclass
class IfaceBlock:
    """One interface's three display lines, plus its VLAN coloring.

    A field-wiring terminal has only the first: its mac and vlan are
    empty and renderers draw the name line alone, TERMINAL_BLOCK_H tall.
    """

    top: str    # "eth0  10.0.1.1/24" (IP omitted when unset)
    mac: str    # "00:00:00:00:00:00"
    vlan: str   # "VLAN 10" or "Trunk: 10,20,30"
    vlan_colors: list[str] = field(default_factory=list)  # chip per VLAN carried
    matches_filter: bool = True  # False = dim; only meaningful with a filter on
    terminal: bool = False

    @property
    def height(self) -> float:
        return TERMINAL_BLOCK_H if self.terminal else IFACE_BLOCK_H


@dataclass
class NodeCard:
    """Everything needed to draw one device node."""

    width: float
    height: float
    name: str
    type_label: str
    glyph: str
    fill: str
    stroke: str
    status: DeviceStatus = DeviceStatus.ACTIVE
    matches_filter: bool = True   # False when a VLAN filter excludes this device
    # Diagonal-stripe overlay colors, cycled per line by the renderers.
    # Empty = no stripes (ACTIVE). One color = uniform hatch (PLANNED,
    # gray). Two colors = alternating hazard-tape pattern (BROKEN,
    # red/black).
    stripe_colors: list[str] = field(default_factory=list)

    @property
    def striped(self) -> bool:
        """Whether any stripe overlay should be drawn at all."""
        return bool(self.stripe_colors)

    device_model: str = ""
    enclosure_line: str = ""      # "Nodes: 3/12 bays" / "Bay 3 of enc1", or ""
    # "2x Xeon 6737P · 512 GB RAM", "8x 3.84 TB NVMe SSD": wrapped, pre-truncated
    hardware_lines: list[str] = field(default_factory=list)
    native_vlan_line: str = ""    # "Native VLAN: 1", or "" for a field-wired device
    loopback_line: str = ""       # "Loopback: 10.255.0.1/32", or "" if unset
    config_line: str = ""         # "2 config file(s)", or "" when none attached
    iface_blocks: list[IfaceBlock] = field(default_factory=list)
    more_count: int = 0           # interfaces hidden past the cap
    notes_lines: list[str] = field(default_factory=list)  # wrapped, pre-truncated


def _wrap_notes(notes: str) -> list[str]:
    """Word-wrap notes to NOTES_CHARS_PER_LINE, capped at NOTES_MAX_LINES.

    The last visible line gets an ellipsis appended when the text was
    truncated, so it's clear there's more in the full notes field.
    """
    words = notes.split()
    if not words:
        return []

    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) > NOTES_CHARS_PER_LINE and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    # Unconditional: an empty `words` returned above, so the loop ran at
    # least once and every branch of it leaves `current` holding a word.
    lines.append(current)

    if len(lines) > NOTES_MAX_LINES:
        visible = lines[:NOTES_MAX_LINES]
        visible[-1] = visible[-1].rstrip() + "…"
        return visible
    return lines


def _elide(text: str, width: int) -> str:
    """`text` cut to `width` characters, the last one an ellipsis."""
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def _wrap_hardware(summary: str) -> list[str]:
    """Wrap the hardware summary between its " · " items, so a long one
    ("2x Xeon 6 6737P · 1 TB RAM · 6x 3.84 TB NVMe SSD") stays inside the
    card instead of running off its edge.

    An item too long for a line on its own is elided; past
    HARDWARE_MAX_LINES the last visible line ends in an ellipsis, so it
    is clear the Hardware tab holds more.
    """
    lines: list[str] = []
    current = ""
    for item in summary.split(" · ") if summary else []:
        item = _elide(item, HARDWARE_CHARS_PER_LINE)
        candidate = f"{current} · {item}" if current else item
        if len(candidate) > HARDWARE_CHARS_PER_LINE and current:
            lines.append(current)
            current = item
        else:
            current = candidate
    if current:
        lines.append(current)
    if len(lines) > HARDWARE_MAX_LINES:
        lines = lines[:HARDWARE_MAX_LINES]
        lines[-1] = _elide(lines[-1] + " · …", HARDWARE_CHARS_PER_LINE)
    return lines


def _enclosure_line(
    device: Device, plan: NetworkPlan | None, seated: Mapping[str, int] | None = None
) -> str:
    """Where a blade sits, or how full an enclosure is.

    Needs the plan for the other end of the relation; without one (a
    card built for a lone device) a node still says which bay it is in.
    `seated` is the plan's seated_counts(), when the caller has it.
    """
    if device.device_type is DeviceType.ENCLOSURE:
        if seated is not None:
            nodes = seated.get(device.id, 0)
        else:
            nodes = len(plan.nodes_in(device.id)) if plan is not None else 0
        host = find_template(f"{device.manufacturer}/{device.device_model}")
        if host is not None and host.node_bays:
            return f"Nodes: {nodes}/{len(host.node_bays)} bays"
        return f"Nodes: {nodes}" if nodes else ""
    if device.enclosure_id is None:
        return ""
    bay = device.enclosure_bay or "a bay"
    enclosure = plan.get_device(device.enclosure_id) if plan is not None else None
    return f"{bay} of {enclosure.name}" if enclosure is not None else f"In {bay}"


def build_card(
    device: Device,
    vlan_filter: set[int] | None = None,
    plan: NetworkPlan | None = None,
    seated: Mapping[str, int] | None = None,
) -> NodeCard:
    """Compute the card contents and size for a device.

    `seated` is `plan.seated_counts()`, for a caller building many cards
    from one plan as it stands: an enclosure's card then reads its node
    count from it rather than scanning the plan for its nodes (#228).
    Without it, each enclosure's card does that scan.

    `vlan_filter` drives VLAN highlighting: when it is non-empty, every
    interface and the card itself are marked as matching or not, and the
    renderers dim the non-matching ones. Sizing is unaffected, so
    toggling a filter never re-flows the diagram — only its coloring
    changes, which keeps positions stable while a user explores VLANs.
    """
    from .styles import style_for  # local import avoids a cycle at module load
    from .vlans import device_matches_filter, interface_matches_filter, interface_vlans, vlan_color

    style = style_for(device.device_type)

    blocks = []
    for iface in device.interfaces[:MAX_IFACE_BLOCKS]:
        if iface.terminal:
            blocks.append(
                IfaceBlock(
                    top=one_line(iface.name), mac="", vlan="",
                    matches_filter=interface_matches_filter(iface, vlan_filter),
                    terminal=True,
                )
            )
            continue
        ip = f"  {iface.ip_address}" if iface.ip_address else ""
        carried = sorted(interface_vlans(iface))
        blocks.append(
            IfaceBlock(
                top=one_line(f"{iface.name}{ip}"),
                mac=one_line(iface.mac_address),
                vlan=one_line(iface.vlan_summary()),
                # Cap the chips: a trunk allowing 30 VLANs would otherwise
                # draw a stripe wider than the card.
                vlan_colors=[vlan_color(v) for v in carried[:MAX_VLAN_CHIPS]],
                matches_filter=interface_matches_filter(iface, vlan_filter),
            )
        )
    more = max(0, len(device.interfaces) - MAX_IFACE_BLOCKS)

    loopback_line = f"Loopback: {device.loopback_ip}" if device.loopback_ip else ""
    # Surface attachments on the diagram itself; a card that silently hid
    # its configs would make them easy to forget about.
    if device.configs:
        count = len(device.configs)
        config_line = f"{count} config file{'s' if count != 1 else ''} attached"
    else:
        config_line = ""
    native_vlan_line = f"Native VLAN: {device.native_vlan}" if device.on_network else ""
    notes_lines = _wrap_notes(device.notes)

    height = HEADER_H + TYPE_BAND_H + sum(b.height for b in blocks) + PAD
    if native_vlan_line:
        height += NATIVE_VLAN_H
    model_line = f"{device.manufacturer} {device.device_model}".strip()
    if model_line:
        height += MODEL_H
    enclosure_line = _enclosure_line(device, plan, seated)
    if enclosure_line:
        height += ENCLOSURE_H
    hardware_lines = _wrap_hardware(hardware_summary(device.components))
    height += len(hardware_lines) * HARDWARE_H
    if more:
        height += FOOTER_H
    if loopback_line:
        height += LOOPBACK_H
    if config_line:
        height += CONFIG_H
    if notes_lines:
        height += len(notes_lines) * NOTES_LINE_H + PAD

    # Every status keeps the device-type color scheme; PLANNED and
    # BROKEN differ only in the stripe overlay the renderer draws on
    # top: a uniform gray hatch for planned, alternating red/black
    # (hazard-tape style) for broken.
    if device.status is DeviceStatus.PLANNED:
        stripe_colors = [STRIPE_PLANNED]
    elif device.status is DeviceStatus.BROKEN:
        stripe_colors = list(STRIPE_BROKEN)
    else:
        stripe_colors = []

    return NodeCard(
        width=NODE_W,
        height=height,
        name=one_line(device.name),
        type_label=device.device_type.value.replace("_", " "),
        glyph=style.glyph,
        fill=style.fill,
        stroke=style.stroke,
        status=device.status,
        matches_filter=device_matches_filter(device, vlan_filter),
        stripe_colors=stripe_colors,
        device_model=one_line(model_line),
        enclosure_line=one_line(enclosure_line),
        hardware_lines=[one_line(line) for line in hardware_lines],
        native_vlan_line=native_vlan_line,
        loopback_line=one_line(loopback_line),
        config_line=config_line,
        iface_blocks=blocks,
        more_count=more,
        notes_lines=notes_lines,
    )
