"""Phase 1: undo and redo invariants, over fuzzed command sequences.

Any sequence of commands, undone completely, returns the plan to its
starting state; redone completely, it returns to the state the sequence
left. Hypothesis drives the controller through every command it pushes
on the undo stack, with arguments drawn from the plan as it stands, and
compares every field of every entity, in order, plus the graph's node,
cable and neighbour order (the stacking and drawing order).
"""

from __future__ import annotations

import base64
import dataclasses
from unittest.mock import MagicMock

from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from netplanner.app.controller import AppController
from netplanner.domain.catalog import load_catalog, nodes_for
from netplanner.domain.entities import (
    ConfigFile,
    DeviceStatus,
    DeviceType,
    LinkType,
    Subnet,
)
from netplanner.domain.layout import ALGORITHMS
from tests.test_round_trip import _tiny_png, snapshot

NAMES = st.text(alphabet="abc-_ 1é&\t", min_size=1, max_size=6)
TEXT = st.text(alphabet="ab \n\r", max_size=8)
COORD = st.floats(min_value=-500, max_value=500, allow_nan=False, allow_infinity=False)
SIZE = st.floats(min_value=20, max_value=400, allow_nan=False, allow_infinity=False)
COLOR = st.sampled_from(["#112233", "#abcdef", "#ff0000"])
PLAIN_TYPES = [t for t in DeviceType if t is not DeviceType.ENCLOSURE]


def _templates():
    catalog = load_catalog()
    enclosure = next(t for t in catalog if t.device_type is DeviceType.ENCLOSURE and nodes_for(t))
    plain = [t for t in catalog if t.device_type is not DeviceType.ENCLOSURE][:3]
    return enclosure, nodes_for(enclosure)[0], plain


ENCLOSURE, NODE, PLAIN_TEMPLATES = _templates()


def state(c: AppController) -> dict:
    """The plan as snapshot() sees it, plus the graph's own orders."""
    g = c.plan.graph
    return {
        **snapshot(c.plan),
        "nodes": list(g.nodes),
        "edges": list(g.edges(keys=True)),
        "adjacency": {n: list(g.adj[n]) for n in g.nodes},
    }


def step(c: AppController, data) -> bool:
    """Run one command chosen from what the plan allows; False if none."""
    p = c.plan
    devices, links = p.devices, p.links
    sites, boxes, underlays = list(p.sites.values()), list(p.textboxes.values()), list(
        p.underlays.values())
    enclosures = [d for d in devices if d.device_type is DeviceType.ENCLOSURE]
    ops = ["add_device", "add_template", "add_site", "add_textbox", "add_underlay",
           "rename_plan", "set_subnets"]
    if devices:
        ops += ["move", "rename", "properties", "interfaces", "configs", "delete_device"]
    if len(devices) >= 2:
        ops += ["add_link"]
    if links:
        ops += ["edit_link", "delete_link"]
    if enclosures:
        ops += ["add_node"]
    if sites:
        ops += ["site_geometry", "edit_site", "delete_site"]
    if boxes:
        ops += ["move_textbox", "edit_textbox", "delete_textbox"]
    if underlays:
        ops += ["underlay_geometry", "edit_underlay", "lock_underlays", "delete_underlay"]
    if devices and links:
        ops += ["auto_layout"]
    op = data.draw(st.sampled_from(ops), label="op")
    event(op)  # --hypothesis-show-statistics lists how often each ran
    pick = lambda items: data.draw(st.sampled_from(items))  # noqa: E731

    if op == "add_device":
        c.add_device(data.draw(NAMES), pick(PLAIN_TYPES), data.draw(COORD), data.draw(COORD))
    elif op == "add_template":
        c.add_device_from_template(pick([ENCLOSURE, *PLAIN_TEMPLATES]),
                                   data.draw(COORD), data.draw(COORD))
    elif op == "add_node":
        c.add_node(pick(enclosures).id, NODE, f"Bay {data.draw(st.integers(1, 4))}")
    elif op == "add_site":
        c.add_site(data.draw(NAMES), data.draw(COORD), data.draw(COORD))
    elif op == "add_textbox":
        c.add_textbox(data.draw(TEXT), data.draw(COORD), data.draw(COORD))
    elif op == "add_underlay":
        c.add_underlay(data.draw(NAMES), base64.b64decode(_tiny_png((1, 2, 3))),
                       data.draw(COORD), data.draw(COORD), data.draw(SIZE), data.draw(SIZE))
    elif op == "rename_plan":
        c.rename_plan(data.draw(NAMES))
    elif op == "set_subnets":
        n = data.draw(st.integers(0, 2))
        c.set_subnets([Subnet(cidr=f"10.{i}.0.0/24", name=data.draw(NAMES)) for i in range(n)])
    elif op == "move":
        c.move_device(pick(devices).id, data.draw(COORD), data.draw(COORD))
    elif op == "rename":
        c.rename_device(pick(devices).id, data.draw(NAMES))
    elif op == "properties":
        d = pick(devices)
        c.edit_device_properties(
            d.id, data.draw(NAMES), data.draw(st.sampled_from([None, "10.0.0.1"])),
            data.draw(TEXT), data.draw(st.integers(1, 4094)), pick(list(DeviceStatus)),
            [dataclasses.replace(i) for i in d.interfaces])
    elif op == "interfaces":
        d = pick(devices)
        keep = [dataclasses.replace(i) for i in d.interfaces]
        if keep and data.draw(st.booleans()):
            keep.pop(data.draw(st.integers(0, len(keep) - 1)))
        elif keep:
            keep[0] = dataclasses.replace(keep[0], access_vlan=data.draw(st.integers(1, 4094)))
        c.edit_interfaces(d.id, keep)
    elif op == "configs":
        d = pick(devices)
        n = data.draw(st.integers(0, 2))
        c.edit_configs(d.id, [ConfigFile(filename=f"c{i}.cfg", content=data.draw(TEXT))
                              for i in range(n)])
    elif op == "delete_device":
        c.delete_device(pick(devices).id)
    elif op == "add_link":
        a, b = data.draw(st.lists(st.sampled_from(devices), min_size=2, max_size=2))
        c.add_link(a.id, b.id, pick(list(LinkType)), data.draw(TEXT))
    elif op == "edit_link":
        c.edit_link(pick(links).id, data.draw(TEXT), pick(list(LinkType)),
                    data.draw(st.sampled_from([None, 1000, 10000])), data.draw(st.booleans()))
    elif op == "delete_link":
        c.delete_link(pick(links))
    elif op == "site_geometry":
        c.set_site_geometry(pick(sites).id, data.draw(COORD), data.draw(COORD),
                            data.draw(SIZE), data.draw(SIZE))
    elif op == "edit_site":
        c.edit_site(pick(sites).id, data.draw(NAMES), data.draw(TEXT), data.draw(COLOR))
    elif op == "delete_site":
        c.delete_site(pick(sites).id)
    elif op == "move_textbox":
        c.move_textbox(pick(boxes).id, data.draw(COORD), data.draw(COORD))
    elif op == "edit_textbox":
        c.edit_textbox(pick(boxes).id, data.draw(TEXT), data.draw(st.sampled_from([9.0, 14.0])),
                       data.draw(st.booleans()), data.draw(COLOR), data.draw(SIZE))
    elif op == "delete_textbox":
        c.delete_textbox(pick(boxes).id)
    elif op == "underlay_geometry":
        c.set_underlay_geometry(pick(underlays).id, data.draw(COORD), data.draw(COORD),
                                data.draw(SIZE), data.draw(SIZE))
    elif op == "edit_underlay":
        c.edit_underlay(pick(underlays).id, data.draw(st.sampled_from([0.25, 1.0])),
                        data.draw(st.booleans()))
    elif op == "lock_underlays":
        c.set_underlays_locked(data.draw(st.booleans()))
    elif op == "delete_underlay":
        c.delete_underlay(pick(underlays).id)
    else:  # auto_layout
        c.run_auto_layout(pick(list(ALGORITHMS)))
    return True


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.data())
def test_undoing_every_command_restores_the_start_and_redoing_restores_the_end(data):
    c = AppController(repository=MagicMock())
    for _ in range(data.draw(st.integers(0, 4), label="setup")):
        step(c, data)  # a plan to start from, not always empty
    c.commands = type(c.commands)()  # history starts here
    start = state(c)
    for _ in range(data.draw(st.integers(1, 25), label="steps")):
        step(c, data)
    end = state(c)
    pushed = len(c.commands._undo)
    for _ in range(pushed):
        c.undo()
    assert not c.commands.can_undo
    assert state(c) == start
    for _ in range(pushed):
        c.redo()
    assert not c.commands.can_redo
    assert state(c) == end
    for _ in range(pushed):
        c.undo()
    assert state(c) == start  # and back again: redo left nothing behind


def test_undoing_a_delete_puts_a_text_box_site_or_underlay_back_in_its_place():
    """Found by the test above: undo re-added a deleted text box, site or
    underlay at the end, so it moved to the top of the drawing order."""
    c = AppController(repository=MagicMock())
    png = base64.b64decode(_tiny_png((1, 2, 3)))
    boxes = [c.add_textbox(t, 0, 0).id for t in "abc"]
    sites = [c.add_site(n, 0, 0).id for n in "abc"]
    underlays = [c.add_underlay(n, png, 0, 0, 10, 10).id for n in "abc"]
    c.delete_textbox(boxes[0])
    c.delete_site(sites[1])
    c.delete_underlay(underlays[0])
    for _ in range(3):
        c.undo()
    assert list(c.plan.textboxes) == boxes
    assert list(c.plan.sites) == sites
    assert list(c.plan.underlays) == underlays
