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
    Component,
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


def step(c: AppController, data) -> None:
    """Run one command chosen from what the plan allows."""
    p = c.plan
    devices, links = p.devices, p.links
    sites, boxes, underlays = list(p.sites.values()), list(p.textboxes.values()), list(
        p.underlays.values())
    enclosures = [d for d in devices if d.device_type is DeviceType.ENCLOSURE]
    ops = ["add_device", "add_template", "add_site", "add_textbox", "add_underlay",
           "rename_plan", "set_subnets"]
    if devices:
        ops += ["move", "rename", "properties", "interfaces", "configs", "delete_device"]
    if any(d.interfaces for d in devices) and p.subnets:
        ops += ["assign_subnet"]
    if len(devices) >= 2:
        ops += ["add_link"] * 3  # cables make the rest interesting: drawn more
    if links:
        ops += ["edit_link", "delete_link"] * 2 + ["stale_speed"]
    if any(link.bandwidth_auto for link in links):
        ops += ["properties"] * 3  # a port edit then moves auto speeds
    if enclosures:
        ops += ["add_node"] * 2 + ["delete_enclosure"]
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
    elif op == "delete_enclosure":
        c.delete_device(pick(enclosures).id)  # with whatever nodes it seats
    elif op == "assign_subnet":
        d = pick([d for d in devices if d.interfaces])
        ports = [dataclasses.replace(i) for i in d.interfaces]
        k = data.draw(st.integers(0, len(ports) - 1))
        ports[k] = dataclasses.replace(ports[k], subnet_id=pick(list(p.subnets)))
        c.edit_interfaces(d.id, ports)
    elif op == "stale_speed":
        # A stored speed its ports don't give, as an imported plan can have.
        link = pick(links)
        c.edit_link(link.id, link.label, link.link_type, 1234, True)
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
        ports = [dataclasses.replace(i) for i in d.interfaces]
        if ports and data.draw(st.booleans()):  # a port type change moves link speeds
            k = data.draw(st.integers(0, len(ports) - 1))
            ports[k] = dataclasses.replace(
                ports[k], max_speed_mbps=pick([None, 100, 1000, 10000]))
        c.edit_device_properties(
            d.id, data.draw(NAMES), data.draw(st.sampled_from([None, "10.0.0.1"])),
            data.draw(TEXT), data.draw(st.integers(1, 4094)), pick(list(DeviceStatus)),
            ports,
            manufacturer=data.draw(st.sampled_from([None, "Acme"])),
            components=data.draw(st.sampled_from([
                None, [], [Component(kind="cpu", model="X1", quantity=2)]])))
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
        ports = [None] if not (a.interfaces and b.interfaces) else [
            None, (pick(a.interfaces).id, pick(b.interfaces).id)]
        on = pick(ports)  # sometimes port to port, so speeds derive
        c.add_link(a.id, b.id, pick(list(LinkType)), data.draw(TEXT),
                   *(on if on else (None, None)))
    elif op == "edit_link":
        c.edit_link(pick(links).id, data.draw(TEXT), pick(list(LinkType)),
                    data.draw(st.sampled_from([None, 1000, 10000])), data.draw(st.booleans()),
                    cable=pick([None, "om4", "cat6a"]),
                    length_m=pick([None, 3.0, 90.0]))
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


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.data())
def test_undo_and_redo_restore_the_plan_exactly_at_every_step(data):
    """After each undo the plan is exactly as it was before that command
    ran, and after each redo exactly as it was after it: not only at the
    two ends, where a later undo could cover up an earlier one's slip."""
    c = AppController(repository=MagicMock())
    for _ in range(data.draw(st.integers(0, 4), label="setup")):
        step(c, data)  # a plan to start from, not always empty
    c.commands = type(c.commands)()  # history starts here
    states = [state(c)]
    for _ in range(data.draw(st.integers(1, 25), label="steps")):
        depth = len(c.commands._undo)
        step(c, data)
        if len(c.commands._undo) > depth:
            states.append(state(c))
        else:
            # Pushed nothing (#161): then the step changed nothing either.
            assert state(c) == states[-1], "a step that added no undo step changed the plan"
    for i in range(len(states) - 2, -1, -1):
        assert c.commands.can_undo
        c.undo()
        assert state(c) == states[i], f"undo back to step {i}"
    assert not c.commands.can_undo
    for i in range(1, len(states)):
        c.redo()
        assert state(c) == states[i], f"redo to step {i}"
    assert not c.commands.can_redo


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


def test_undoing_a_properties_edit_restores_link_speeds_exactly():
    """Found by the stepwise test: undo re-derived auto link speeds from
    the old ports instead of restoring them, so a speed its ports didn't
    give (an imported plan) came back as the derived one."""
    c = AppController(repository=MagicMock())
    a = c.add_device("a", DeviceType.SWITCH, 0, 0)
    b = c.add_device("b", DeviceType.SWITCH, 100, 0)
    link = c.add_link(a.id, b.id)
    c.edit_link(link.id, "", LinkType.ETHERNET, 1000, True)  # stored, not derived
    c.edit_device_properties(a.id, "", None, "", 1, DeviceStatus.ACTIVE,
                             [dataclasses.replace(i) for i in a.interfaces])
    assert link.bandwidth_mbps is None  # re-derived from the ports
    c.undo()
    assert link.bandwidth_mbps == 1000
    c.redo()
    assert link.bandwidth_mbps is None


def test_a_properties_edit_on_a_missing_device_moves_no_link_speed():
    """An edit with nothing to edit leaves every link as it was."""
    c = AppController(repository=MagicMock())
    a = c.add_device("a", DeviceType.SWITCH, 0, 0)
    b = c.add_device("b", DeviceType.SWITCH, 100, 0)
    link = c.add_link(a.id, b.id)
    c.edit_link(link.id, "", LinkType.ETHERNET, 1000, True)
    depth = len(c.commands._undo)
    c.edit_device_properties("no-such-device", "", None, "", 1, DeviceStatus.ACTIVE, [])
    assert link.bandwidth_mbps == 1000
    # Nothing to edit, so no undo step either (#161).
    assert len(c.commands._undo) == depth
