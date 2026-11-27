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
from dataclasses import dataclass, field

import networkx as nx

from .entities import Device
from .model import NetworkPlan

logger = logging.getLogger(__name__)

CANVAS_SCALE = 400.0  # without card sizes: spread normalized coords this far
CARD_GAP = 40.0  # the least space left between two cards, in scene units
SITE_PAD = 20.0  # space inside a site's box around its devices
SITE_HEADER = 26.0  # a site's title band, as the canvas draws it
# Room under the title for a site's notes: the canvas draws up to 4
# lines of 12 from 4 below the band, whatever the site's width.
SITE_NOTES_H = 4 + 4 * 12.0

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
            pos = _by_component(plan.graph, nx.kamada_kawai_layout)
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


def _by_component(graph: nx.Graph, layout) -> dict:
    """Lay out each connected component on its own, side by side.

    Kamada-Kawai spaces nodes by their distance in the graph, which is
    infinite between components: given a whole plan with some unlinked
    devices it squeezes every linked device onto one point (#111). Each
    component is laid out alone, largest first, in a box whose side grows
    with the square root of its size, and the row is rescaled into
    [-1, 1] like the other algorithms' output.
    """
    components = sorted(nx.connected_components(graph), key=lambda c: (-len(c), sorted(c)))
    pos: dict = {}
    left = 0.0
    for nodes in components:
        side = math.sqrt(len(nodes))
        if len(nodes) == 1:
            local = {next(iter(nodes)): (0.0, 0.0)}
        else:
            local = layout(graph.subgraph(nodes))
        for node, (x, y) in local.items():
            pos[node] = (left + side / 2 + float(x) * side / 2, float(y) * side / 2)
        left += side + 0.5
    xs = [x for x, _ in pos.values()]
    ys = [y for _, y in pos.values()]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    span = max(max(xs) - min(xs), max(ys) - min(ys)) / 2 or 1.0
    return {node: ((x - cx) / span, (y - cy) / span) for node, (x, y) in pos.items()}


SEATS_PER_ROW = 4  # blade nodes seated under an enclosure, per row


def seat_offset(
    index: int, enclosure_height: float, node_width: float, node_height: float = 0.0
) -> tuple[float, float]:
    """Where the node in bay `index` sits, relative to its enclosure's centre.

    Rows of SEATS_PER_ROW under the enclosure, in bay order, so a full
    frame reads left to right. The first row's centres sit 160 below the
    enclosure's edge, or half the node's height plus CARD_GAP if that is
    more; rows are 260 apart, or the node's height plus CARD_GAP. So
    seated nodes never overlap each other or their enclosure.
    Shared by add_node and auto layout, which re-seats nodes this way.
    """
    column, row = index % SEATS_PER_ROW, index // SEATS_PER_ROW
    return (
        (column - (SEATS_PER_ROW - 1) / 2) * (node_width + 20),
        enclosure_height / 2 + max(160.0, node_height / 2 + CARD_GAP)
        + row * max(260.0, node_height + CARD_GAP),
    )


@dataclass
class _Unit:
    """Something placed as one piece: a card, an enclosure with its seated
    nodes, or a site with everything in it. `members` gives each device's
    centre relative to the unit's centre, and `sites` each site's (nested
    sites move with the one holding them); `want` is where the unit wants
    to be, in the algorithm's [-1, 1] coordinates."""

    key: str
    width: float
    height: float
    members: dict[str, tuple[float, float]]
    want: tuple[float, float]
    sites: dict[str, tuple[float, float]] = field(default_factory=dict)
    # A site holding no devices: its `want` is where it is now, relative to
    # whatever holds it, not a place from the algorithm. Placed last.
    anchored: bool = False


def _arrange(plan: NetworkPlan, pos: dict, sizes: dict[str, tuple[float, float]]) -> None:
    """Lay the plan out on a grid, keeping sites and enclosures whole.

    The grid's cells are as big as the largest card plus CARD_GAP. A unit
    bigger than that takes a rectangle of cells, and no two units share a
    cell, so nothing overlaps. Units are built from the inside out:

    - An enclosure and its seated nodes are one unit, the nodes re-seated
      in their bays under it (see seat_offset). The group goes with the
      enclosure's site, so a node always sits with its frame.
    - Each site's devices, and any sites inside it, are laid out inside
      it, below its title band. The site grows to fit if it must (it never
      shrinks) and is then one unit, so every device stays in its site and
      a nested site stays inside the one holding it. A device belongs to
      the smallest site holding its centre; a site, to the smallest site
      holding its whole box.
    - A site with nothing in it keeps its place relative to the rest of
      the plan.

    Text boxes and underlays don't move.
    """
    cell_w = max((w for w, _ in sizes.values()), default=0.0) + CARD_GAP
    cell_h = max((h for _, h in sizes.values()), default=0.0) + CARD_GAP
    # Where things are now, for wants of things the algorithm didn't place.
    xs = [d.x for d in plan.devices] or [0.0]
    ys = [d.y for d in plan.devices] or [0.0]
    mid = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    half = (max((max(xs) - min(xs)) / 2, 1.0), max((max(ys) - min(ys)) / 2, 1.0))

    def size(device_id: str) -> tuple[float, float]:
        return sizes.get(device_id, (0.0, 0.0))

    def want(device_id: str) -> tuple[float, float]:
        x, y = pos[device_id]
        return float(x), float(y)

    # Seated nodes by enclosure, in one pass rather than one scan each.
    # Only a frame that isn't itself seated holds nodes: a chain or a
    # device seated in itself (possible only in a hand-edited file) would
    # otherwise place one device twice.
    def seated_in(device: Device) -> str | None:
        frame = plan.get_device(device.enclosure_id) if device.enclosure_id else None
        if frame is None or frame.id == device.id:
            return None
        outer = plan.get_device(frame.enclosure_id) if frame.enclosure_id else None
        return frame.id if outer is None or outer.id == frame.id else None

    seated: dict[str, list[Device]] = {}
    for device in plan.devices:
        frame_id = seated_in(device)
        if frame_id is not None:
            seated.setdefault(frame_id, []).append(device)

    units: list[_Unit] = []
    for device in plan.devices:
        if seated_in(device) is not None:
            continue  # a node: placed with its enclosure
        nodes = seated.get(device.id)
        if not nodes:
            units.append(_Unit(device.id, *size(device.id), {device.id: (0.0, 0.0)},
                               want(device.id)))
            continue
        offsets = {device.id: (0.0, 0.0)}
        offsets.update(seat_offsets(device, nodes, size))
        boxes = [_box(*offsets[d.id], *size(d.id)) for d in (device, *nodes)]
        left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
        right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
        mx, my = (left + right) / 2, (top + bottom) / 2
        units.append(_Unit(device.id, right - left, bottom - top,
                           {k: (ox - mx, oy - my) for k, (ox, oy) in offsets.items()},
                           want(device.id)))

    # Which site holds each unit, and each site; smallest sites first, so
    # a nested site is done before the one holding it.
    holder: dict[str, list[_Unit]] = {}
    free: list[_Unit] = []
    for u in units:
        lead = plan.graph.nodes[u.key]["device"]
        site = _site_of(plan, lead.x, lead.y)
        (holder.setdefault(site.id, []) if site is not None else free).append(u)
    sites = sorted(plan.sites.values(), key=lambda s: (s.width * s.height, s.id))
    parent = {s.id: _parent_site(plan, s) for s in sites}

    for site in sites:
        inside = holder.get(site.id, [])
        up = parent[site.id]
        # Where it is now, relative to whatever holds it, for a site with
        # no devices in it: those keep their place rather than the middle.
        cx, cy = site.x + site.width / 2, site.y + site.height / 2
        if up is not None:
            here = ((cx - up.x - up.width / 2) / (up.width / 2),
                    (cy - up.y - up.height / 2) / (up.height / 2))
        else:
            here = ((cx - mid[0]) / half[0], (cy - mid[1]) / half[1])
        if inside:
            block = _site_block(site, inside, cell_w, cell_h)
        else:
            block = _Unit(site.id, site.width, site.height, {}, here,
                          {site.id: (0.0, 0.0)})
        if not block.members:
            block.want, block.anchored = here, True
        (holder.setdefault(up.id, []) if up is not None else free).append(block)

    centres = _place(free, cell_w, cell_h)
    for u in free:
        _apply(plan, u, *centres[u.key])


def seat_offsets(enclosure: Device, nodes: list[Device], size) -> dict[str, tuple[float, float]]:
    """Each node's offset from its enclosure, by its bay's place in the
    template. Each listed bay's seat goes to the first node in it (by id);
    a second node in a bay, or one in a bay the template doesn't list,
    takes the lowest free seat, so no node is pushed out of its own bay.
    Rows are spaced for the tallest node. `size(id)` gives a card's
    width and height. Shared by add_node and auto layout."""
    from .catalog import find_template

    host = find_template(f"{enclosure.manufacturer}/{enclosure.device_model}")
    bays = list(host.node_bays) if host else []
    index: dict[str, int] = {}
    for node in sorted(nodes, key=lambda n: n.id):
        if node.enclosure_bay in bays:
            seat = bays.index(node.enclosure_bay)
            if seat not in index.values():
                index[node.id] = seat
    seat = 0
    for node in sorted(nodes, key=lambda n: n.id):
        if node.id in index:
            continue
        while seat in index.values():
            seat += 1
        index[node.id] = seat
    node_w = max(size(n.id)[0] for n in nodes)
    node_h = max(size(n.id)[1] for n in nodes)
    return {n.id: seat_offset(index[n.id], size(enclosure.id)[1], node_w, node_h)
            for n in nodes}


def _site_block(site, inside: list[_Unit], cell_w: float, cell_h: float) -> _Unit:
    """`site` as one unit, its contents laid out inside it below the title
    (and its notes). Wants are taken relative to the contents' mean; an
    anchored unit's [-1, 1] spot is scaled to the contents' spread, so it
    keeps its place among them."""
    placed = [u for u in inside if not u.anchored]
    mean = (sum(u.want[0] for u in placed) / len(placed),
            sum(u.want[1] for u in placed) / len(placed)) if placed else (0.0, 0.0)
    spread = max((max(abs(u.want[0] - mean[0]), abs(u.want[1] - mean[1])) for u in placed),
                 default=0.0) or 1.0
    local = _place([_Unit(u.key, u.width, u.height, u.members,
                          (u.want[0] * spread, u.want[1] * spread) if u.anchored
                          else (u.want[0] - mean[0], u.want[1] - mean[1]),
                          u.sites, u.anchored)
                    for u in inside], cell_w, cell_h)
    boxes = [_box(*local[u.key], u.width, u.height) for u in inside]
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
    header = SITE_HEADER + (SITE_NOTES_H if site.notes else 0.0)
    site.width = width = max(site.width, right - left + 2 * SITE_PAD)
    site.height = height = max(site.height, bottom - top + 2 * SITE_PAD + header)
    # The contents sit centred in the part of the box below the title.
    mx, my = (left + right) / 2, (top + bottom) / 2 - header / 2
    members, nested = {}, {site.id: (0.0, 0.0)}
    for u in inside:
        ux, uy = local[u.key][0] - mx, local[u.key][1] - my
        members.update({k: (ux + ox, uy + oy) for k, (ox, oy) in u.members.items()})
        nested.update({k: (ux + ox, uy + oy) for k, (ox, oy) in u.sites.items()})
    return _Unit(site.id, width, height, members, mean, nested)


def _apply(plan: NetworkPlan, u: _Unit, cx: float, cy: float) -> None:
    """Move a placed unit's devices and sites to where it landed."""
    for device_id, (ox, oy) in u.members.items():
        moved = plan.graph.nodes[device_id]["device"]
        moved.x, moved.y = cx + ox, cy + oy
    for site_id, (ox, oy) in u.sites.items():
        site = plan.sites[site_id]
        site.x, site.y = cx + ox - site.width / 2, cy + oy - site.height / 2


def _parent_site(plan: NetworkPlan, site):
    """The smallest other site holding all of `site`'s box, or None.

    Ties in area go by id, so two identical boxes don't hold each other.
    """
    def holds(outer) -> bool:
        return (outer.x <= site.x and outer.y <= site.y
                and site.x + site.width <= outer.x + outer.width
                and site.y + site.height <= outer.y + outer.height)

    rank = (site.width * site.height, site.id)
    holding = [s for s in plan.sites.values()
               if s.id != site.id and (s.width * s.height, s.id) > rank and holds(s)]
    return min(holding, key=lambda s: (s.width * s.height, s.id), default=None)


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
        u.anchored, -footprint(u)[0] * footprint(u)[1], math.hypot(*u.want), u.key))
    for u in order:
        k, m = footprint(u)
        # Where the unit's top-left cell wants to be, in cells of each axis.
        fx = u.want[0] * reach * unit / cell_w - (k - 1) / 2
        fy = u.want[1] * reach * unit / cell_h - (m - 1) / 2
        ax, ay = _nearest_free(fx, fy, taken, weight, (k, m))
        taken.update((ax + i, ay + j) for i in range(k) for j in range(m))
        placed[u.key] = ((ax + (k - 1) / 2) * cell_w, (ay + (m - 1) / 2) * cell_h)
    return placed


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
