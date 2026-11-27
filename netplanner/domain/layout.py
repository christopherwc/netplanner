"""Auto-layout for network diagrams.

Uses networkx's built-in layouts by default; those require numpy
(spring/circular) and scipy (kamada_kawai), which are declared project
dependencies. If they are somehow unavailable — e.g. an environment
installed from an old requirements file — auto_layout degrades to a
dependency-free circle layout instead of raising, so the GUI feature
keeps working rather than crashing the app.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import networkx as nx

from .model import NetworkPlan

logger = logging.getLogger(__name__)

CANVAS_SCALE = 400.0  # without card sizes: spread normalized coords this far
CARD_GAP = 40.0  # the least space left between two cards, in scene units
SITE_PAD = 20.0  # space inside a site's box around its devices
SITE_HEADER = 26.0  # a site's title band, as the canvas draws it

#: Algorithms accepted by auto_layout, for callers building menus.
ALGORITHMS = ("spring", "circular", "kamada_kawai")


def auto_layout(
    plan: NetworkPlan,
    algorithm: str = "spring",
    sizes: dict[str, tuple[float, float]] | None = None,
) -> None:
    """Assign x/y positions to every device in-place.

    The algorithms place devices in roughly [-1, 1]. Given `sizes` (each
    device's card width and height, by id), the plan is laid out on a grid
    of cells as big as the largest card plus CARD_GAP (see _arrange): no
    two cards overlap at any plan size, the layout keeps its shape, each
    site's devices stay inside it and the site moves with them, and an
    enclosure's seated nodes stay around it. Without sizes, positions are
    scaled by CANVAS_SCALE, which squeezes every plan into about 800
    units, and sites are left alone. Positions are card centres.

    Falls back to a pure-Python circle layout if the chosen networkx
    algorithm's numeric dependencies (numpy/scipy) are missing, so this
    function only raises for a programming error (unknown algorithm
    name), never for an environment problem.

    Raises:
        ValueError: if `algorithm` is not one of ALGORITHMS.
    """
    if plan.graph.number_of_nodes() == 0:
        return

    if algorithm not in ALGORITHMS:
        logger.error("Unknown layout algorithm requested: %r", algorithm)
        raise ValueError(f"Unknown layout algorithm: {algorithm}")

    try:
        if algorithm == "spring":
            pos = nx.spring_layout(plan.graph, seed=42)
        elif algorithm == "circular":
            pos = nx.circular_layout(plan.graph)
        else:  # kamada_kawai
            pos = nx.kamada_kawai_layout(plan.graph)
    except ImportError as exc:
        # numpy/scipy are declared dependencies, so reaching this means a
        # broken environment; degrade visibly rather than crash silently.
        logger.warning(
            "Layout algorithm '%s' unavailable (%s); using circle fallback",
            algorithm, exc,
        )
        pos = _fallback_circle_layout(plan)

    if sizes:
        _arrange(plan, pos, sizes)
        return
    for node_id, (x, y) in pos.items():
        device = plan.graph.nodes[node_id]["device"]
        device.x, device.y = float(x) * CANVAS_SCALE, float(y) * CANVAS_SCALE


@dataclass
class _Unit:
    """Something placed as one piece: a card, an enclosure with its seated
    nodes, or a site with everything in it. `members` gives each device's
    centre relative to the unit's centre; `want` is where the algorithm
    put it, in its [-1, 1] coordinates."""

    key: str
    width: float
    height: float
    members: dict[str, tuple[float, float]]
    want: tuple[float, float]


def _arrange(plan: NetworkPlan, pos: dict, sizes: dict[str, tuple[float, float]]) -> None:
    """Lay the plan out on a grid, keeping sites and enclosures whole.

    The grid's cells are as big as the largest card plus CARD_GAP. A unit
    bigger than that takes a rectangle of cells, and no two units share a
    cell, so nothing overlaps. Each site's devices are laid out inside
    it, the site growing to fit them if it must (never shrinking), and
    the site is then placed as one block, so every device stays in the
    site it was in. An enclosure's seated nodes keep their places around
    it, as add_node arranged them. A device belongs to the smallest site
    holding its centre (an enclosure's nodes go with the enclosure).
    Text boxes and underlays don't move. Sites with no devices are placed
    last, near the middle.
    """
    cell_w = max((w for w, _ in sizes.values()), default=0.0) + CARD_GAP
    cell_h = max((h for _, h in sizes.values()), default=0.0) + CARD_GAP

    def want(device_id: str) -> tuple[float, float]:
        x, y = pos[device_id]
        return float(x), float(y)

    # Units of devices: an enclosure with its nodes, or a single card.
    units: list[_Unit] = []
    grouped: set[str] = set()
    for device in plan.devices:
        nodes = plan.nodes_in(device.id)
        if not nodes:
            continue
        group = [device, *nodes]
        boxes = [_box(d.x, d.y, *sizes.get(d.id, (0.0, 0.0))) for d in group]
        left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
        right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
        mx, my = (left + right) / 2, (top + bottom) / 2
        units.append(_Unit(device.id, right - left, bottom - top,
                           {d.id: (d.x - mx, d.y - my) for d in group}, want(device.id)))
        grouped.update(d.id for d in group)
    for device in plan.devices:
        if device.id not in grouped:
            w, h = sizes.get(device.id, (0.0, 0.0))
            units.append(_Unit(device.id, w, h, {device.id: (0.0, 0.0)}, want(device.id)))

    # Which site each unit is in, by its lead device's centre.
    by_site: dict[str, list[_Unit]] = {}
    free: list[_Unit] = []
    for u in units:
        lead = plan.graph.nodes[u.key]["device"]
        site = _site_of(plan, lead.x, lead.y)
        (by_site.setdefault(site.id, []) if site is not None else free).append(u)

    # Each site's devices laid out inside it; the site becomes one unit.
    blocks: list[_Unit] = []
    for site in plan.sites.values():
        inside = by_site.get(site.id, [])
        if not inside:
            blocks.append(_Unit(site.id, site.width, site.height, {}, (0.0, 0.0)))
            continue
        mean = (sum(u.want[0] for u in inside) / len(inside),
                sum(u.want[1] for u in inside) / len(inside))
        local = _place([_Unit(u.key, u.width, u.height, u.members,
                              (u.want[0] - mean[0], u.want[1] - mean[1])) for u in inside],
                       cell_w, cell_h)
        boxes = [_box(*local[u.key], u.width, u.height) for u in inside]
        left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
        right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
        site.width = max(site.width, right - left + 2 * SITE_PAD)
        site.height = max(site.height, bottom - top + 2 * SITE_PAD + SITE_HEADER)
        # The devices sit centred in the part of the box below the title.
        mx, my = (left + right) / 2, (top + bottom) / 2 - SITE_HEADER / 2
        members = {
            device_id: (local[u.key][0] - mx + ox, local[u.key][1] - my + oy)
            for u in inside for device_id, (ox, oy) in u.members.items()
        }
        blocks.append(_Unit(site.id, site.width, site.height, members, mean))

    centres = _place(blocks + free, cell_w, cell_h)
    for u in blocks + free:
        cx, cy = centres[u.key]
        site = plan.sites.get(u.key)
        if site is not None:
            site.x, site.y = cx - site.width / 2, cy - site.height / 2
        for device_id, (ox, oy) in u.members.items():
            moved = plan.graph.nodes[device_id]["device"]
            moved.x, moved.y = cx + ox, cy + oy


def _box(cx: float, cy: float, w: float, h: float) -> tuple[float, float, float, float]:
    """The (left, top, right, bottom) of a w x h box centred on (cx, cy)."""
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def _site_of(plan: NetworkPlan, x: float, y: float):
    """The smallest site holding the point, or None."""
    holding = [s for s in plan.sites.values() if s.contains_point(x, y)]
    return min(holding, key=lambda s: (s.width * s.height, s.id), default=None)


def _place(units: list[_Unit], cell_w: float, cell_h: float) -> dict[str, tuple[float, float]]:
    """Unit centres on the grid, each in the free cells nearest its spot.

    A unit takes k x m cells, enough for its size plus CARD_GAP, so units
    in different cells can't touch. The [-1, 1] layout is mapped onto a
    grid about twice the square root of the cells needed across, room
    enough that most units get the spot they want. Big units go first,
    then from the centre out, so the hubs a force layout puts in the
    middle keep their place; a unit whose spot is taken (or that shares
    a spot with another) takes the nearest free one. Sites with no
    devices go last. Deterministic: ties go by distance, then by key.
    """
    def footprint(u: _Unit) -> tuple[int, int]:
        return (max(1, math.ceil((u.width + CARD_GAP) / cell_w)),
                max(1, math.ceil((u.height + CARD_GAP) / cell_h)))

    cells = sum(k * m for k, m in map(footprint, units))
    reach = max(1, math.ceil(math.sqrt(cells)))
    # Cells aren't square, so each axis gets its own factor: that keeps
    # the layout's proportions, where one factor would stretch it along
    # the longer side. Distances are weighed the same way.
    unit = min(cell_w, cell_h)
    weight = (cell_w / unit, cell_h / unit)
    taken: set[tuple[int, int]] = set()
    placed: dict[str, tuple[float, float]] = {}
    order = sorted(units, key=lambda u: (
        not u.members, -footprint(u)[0] * footprint(u)[1], math.hypot(*u.want), u.key))
    for u in order:
        k, m = footprint(u)
        # Where the unit's top-left cell wants to be, in cells of each axis.
        fx = u.want[0] * reach * unit / cell_w - (k - 1) / 2
        fy = u.want[1] * reach * unit / cell_h - (m - 1) / 2
        ax, ay = _nearest_free(fx, fy, taken, weight, (k, m))
        taken.update((ax + i, ay + j) for i in range(k) for j in range(m))
        placed[u.key] = ((ax + (k - 1) / 2) * cell_w, (ay + (m - 1) / 2) * cell_h)
    return placed


def _snap_to_grid(
    pos: dict, sizes: dict[str, tuple[float, float]]
) -> dict[str, tuple[float, float]]:
    """Card centres on the grid for loose devices, by id: _place for cards."""
    cell_w = max((w for w, _ in sizes.values()), default=0.0) + CARD_GAP
    cell_h = max((h for _, h in sizes.values()), default=0.0) + CARD_GAP
    units = [_Unit(str(n), *sizes.get(n, (0.0, 0.0)), {str(n): (0.0, 0.0)}, (float(x), float(y)))
             for n, (x, y) in pos.items()]
    return _place(units, cell_w, cell_h)


def _nearest_free(
    fx: float,
    fy: float,
    taken: set[tuple[int, int]],
    weight: tuple[float, float] = (1.0, 1.0),
    span: tuple[int, int] = (1, 1),
) -> tuple[int, int]:
    """The top-left of the free `span` of cells nearest the point (fx, fy).

    Searched ring by ring. Distance counts a cell step as `weight` (its
    width and height over the smaller of the two, so at least 1). Rings
    are squares of cells around the cell holding the point, which is
    within half a cell of its centre, so every cell in ring r + 1 is at
    least r + 0.5 away: once the best spot found is nearer than that, no
    later ring can beat or tie it. Only a ring's edge cells are visited,
    so a search out to ring R costs about R² spots, not R³.
    """
    k, m = span
    cx, cy = round(fx), round(fy)
    best: tuple[float, tuple[int, int]] | None = None
    ring = 0
    while best is None or best[0] >= ring - 0.5:
        for gx, gy in _ring(cx, cy, ring):
            if any((gx + i, gy + j) in taken for i in range(k) for j in range(m)):
                continue
            score = (math.hypot((gx - fx) * weight[0], (gy - fy) * weight[1]), (gx, gy))
            if best is None or score < best:
                best = score
        ring += 1
    return best[1]


def _ring(cx: int, cy: int, r: int) -> list[tuple[int, int]]:
    """The cells exactly r steps (Chebyshev) from (cx, cy): a square's edge."""
    if r == 0:
        return [(cx, cy)]
    top_bottom = [(gx, gy) for gx in range(cx - r, cx + r + 1) for gy in (cy - r, cy + r)]
    sides = [(gx, gy) for gy in range(cy - r + 1, cy + r) for gx in (cx - r, cx + r)]
    return top_bottom + sides


def _fallback_circle_layout(plan: NetworkPlan) -> dict[str, tuple[float, float]]:
    """Evenly space all devices on a unit circle, no numpy required.

    Matches networkx's convention of normalized coordinates in roughly
    [-1, 1], so the grid snapping (or the CANVAS_SCALE multiplication,
    without card sizes) treats it like the real algorithms. A single
    device sits at the origin.
    """
    node_ids = list(plan.graph.nodes)
    count = len(node_ids)
    if count == 1:
        return {node_ids[0]: (0.0, 0.0)}
    return {
        node_id: (
            math.cos(2 * math.pi * index / count),
            math.sin(2 * math.pi * index / count),
        )
        for index, node_id in enumerate(node_ids)
    }
