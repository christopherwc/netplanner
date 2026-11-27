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

import networkx as nx

from .model import NetworkPlan

logger = logging.getLogger(__name__)

CANVAS_SCALE = 400.0  # without card sizes: spread normalized coords this far
CARD_GAP = 40.0  # the least space left between two cards, in scene units

#: Algorithms accepted by auto_layout, for callers building menus.
ALGORITHMS = ("spring", "circular", "kamada_kawai")


def auto_layout(
    plan: NetworkPlan,
    algorithm: str = "spring",
    sizes: dict[str, tuple[float, float]] | None = None,
) -> None:
    """Assign x/y positions to every device in-place.

    The algorithms place devices in roughly [-1, 1]. Given `sizes` (each
    device's card width and height, by id), each device is snapped to a
    grid cell as big as the largest card plus CARD_GAP, the free cell
    nearest where the algorithm put it (see _snap_to_grid), so no two
    cards overlap at any plan size and the layout keeps its shape.
    Without sizes, positions are scaled by CANVAS_SCALE, which squeezes
    every plan into about 800 units. Positions are card centres.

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

    placed = (
        _snap_to_grid(pos, sizes) if sizes
        else {n: (float(x) * CANVAS_SCALE, float(y) * CANVAS_SCALE) for n, (x, y) in pos.items()}
    )
    for node_id, (x, y) in placed.items():
        device = plan.graph.nodes[node_id]["device"]
        device.x, device.y = x, y


def _snap_to_grid(
    pos: dict, sizes: dict[str, tuple[float, float]]
) -> dict[str, tuple[float, float]]:
    """Card centres on a grid, each device in the free cell nearest its spot.

    A cell is as wide and tall as the largest card plus CARD_GAP, so cards
    in different cells can't touch. The [-1, 1] layout is mapped onto a
    grid about 2*sqrt(n) cells across, room enough that most devices get
    the cell they want. Devices are placed from the centre out, so the
    hubs a force layout puts in the middle keep their place, and a device
    whose cell is taken (or that shares a spot with another) takes the
    nearest free one. Deterministic: ties go by distance, then by id.
    """
    cell_w = max((w for w, _ in sizes.values()), default=0.0) + CARD_GAP
    cell_h = max((h for _, h in sizes.values()), default=0.0) + CARD_GAP
    reach = max(1, math.ceil(math.sqrt(len(pos))))
    # Cells aren't square, so each axis gets its own factor: that keeps
    # the layout's proportions, where one factor would stretch it along
    # the longer side. Distances are weighed the same way.
    unit = min(cell_w, cell_h)
    weight = (cell_w / unit, cell_h / unit)
    taken: set[tuple[int, int]] = set()
    placed: dict[str, tuple[float, float]] = {}
    order = sorted(pos, key=lambda n: (math.hypot(*map(float, pos[n])), str(n)))
    for node in order:
        # Where the device wants to be, measured in cells of each axis.
        fx = float(pos[node][0]) * reach * unit / cell_w
        fy = float(pos[node][1]) * reach * unit / cell_h
        cell = _nearest_free(fx, fy, taken, weight)
        taken.add(cell)
        placed[node] = (cell[0] * cell_w, cell[1] * cell_h)
    return placed


def _nearest_free(
    fx: float, fy: float, taken: set[tuple[int, int]], weight: tuple[float, float] = (1.0, 1.0)
) -> tuple[int, int]:
    """The free cell nearest the point (fx, fy), searching ring by ring.

    Distance counts a cell step as `weight` (its width and height over
    the smaller of the two, so at least 1). Rings are squares of cells
    around the cell holding the point, which is within half a cell of
    its centre, so every cell in ring r + 1 is at least r + 0.5 away:
    once the best cell found is nearer than that, no later ring can
    beat or tie it. Only a ring's edge cells are visited, so a search
    out to ring R costs about R², not R³.
    """
    cx, cy = round(fx), round(fy)
    best: tuple[float, tuple[int, int]] | None = None
    ring = 0
    while best is None or best[0] >= ring - 0.5:
        for gx, gy in _ring(cx, cy, ring):
            if (gx, gy) in taken:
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
