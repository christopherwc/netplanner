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

CANVAS_SCALE = 400.0  # spread normalized coords across the canvas
CARD_GAP = 40.0  # the least space left between two cards, in scene units
# The most a layout is spread: enough for hundreds of cards, and it keeps
# one nearly coincident pair from flinging the plan across the canvas.
MAX_LAYOUT_SCALE = 20_000.0

#: Algorithms accepted by auto_layout, for callers building menus.
ALGORITHMS = ("spring", "circular", "kamada_kawai")


def auto_layout(
    plan: NetworkPlan,
    algorithm: str = "spring",
    sizes: dict[str, tuple[float, float]] | None = None,
) -> None:
    """Assign x/y positions to every device in-place.

    The algorithms place devices in roughly [-1, 1]. Given `sizes` (each
    device's card width and height, by id), that is spread just far
    enough that no two cards overlap, with CARD_GAP between them; a fixed
    CANVAS_SCALE squeezed every plan into about 800 units whatever its
    size, piling the cards on top of each other. Without sizes it keeps
    to CANVAS_SCALE. Positions are card centres.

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

    scale = _spread(pos, sizes) if sizes else CANVAS_SCALE
    for node_id, (x, y) in pos.items():
        device = plan.graph.nodes[node_id]["device"]
        device.x = float(x) * scale
        device.y = float(y) * scale


def _spread(pos: dict, sizes: dict[str, tuple[float, float]]) -> float:
    """The least scale at which no two cards overlap.

    Two cards are clear of each other once they are apart on either
    axis by half their summed sizes plus CARD_GAP, so each pair needs the
    smaller of the scales that separate it horizontally or vertically;
    the layout needs the largest of those. Pairs at the same point can't
    be separated by scaling and are left alone.
    """
    scale = CANVAS_SCALE
    items = [(float(x), float(y), *sizes.get(node, (0.0, 0.0))) for node, (x, y) in pos.items()]
    for i, (xi, yi, wi, hi) in enumerate(items):
        for xj, yj, wj, hj in items[i + 1:]:
            dx, dy = abs(xi - xj), abs(yi - yj)
            options = [
                ((wi + wj) / 2 + CARD_GAP) / dx if dx else math.inf,
                ((hi + hj) / 2 + CARD_GAP) / dy if dy else math.inf,
            ]
            need = min(options)
            if need != math.inf:
                scale = max(scale, need)
    return min(scale, MAX_LAYOUT_SCALE)


def _fallback_circle_layout(plan: NetworkPlan) -> dict[str, tuple[float, float]]:
    """Evenly space all devices on a unit circle, no numpy required.

    Matches networkx's convention of normalized coordinates in roughly
    [-1, 1] so the CANVAS_SCALE multiplication behaves the same as for
    the real algorithms. A single device sits at the origin.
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
