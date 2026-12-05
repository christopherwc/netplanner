"""Targeted tests closing coverage gaps in the non-GUI layers.

Each test names the branch it exists to exercise; together with the
existing suites these bring the app/domain/export-geometry/persistence
layers to full line coverage.
"""

from __future__ import annotations

import itertools
import math
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from netplanner.app.commands import (
    DeleteDeviceCommand,
    MoveDeviceCommand,
)
from netplanner.app.controller import AppController
from netplanner.app.validation import Severity, validate
from netplanner.domain.entities import (
    ConfigFormat,
    Device,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Subnet,
    Vlan,
    VlanMode,
    detect_config_format,
)
from netplanner.domain.model import NetworkPlan
from netplanner.errors import PersistenceError
from netplanner.export.geometry import (
    label_anchor,
    offset_endpoints,
    parallel_link_offsets,
    point_along,
)
from netplanner.export.styles import (
    LINK_STYLES,
    STYLES,
    link_style_for_value,
    style_for_value,
)
from netplanner.log import default_log_dir
from netplanner.persistence.project_file import load_project, save_project
from netplanner.persistence.repository import PlanRepository


# --------------------------------------------------------------- fixtures
@pytest.fixture()
def controller():
    return AppController(repository=MagicMock())


@pytest.fixture()
def pair(controller):
    a = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    b = controller.add_device("rtr1", DeviceType.ROUTER, 300, 0)
    return a, b


# --------------------------------------------------------------- commands
def test_command_stack_can_undo_redo_flags(controller):
    assert controller.commands.can_undo is False
    assert controller.commands.can_redo is False
    controller.add_device("d1", DeviceType.SWITCH, 0, 0)
    assert controller.commands.can_undo is True
    controller.undo()
    assert controller.commands.can_redo is True


def test_move_device_command_execute_and_undo(controller):
    device = controller.add_device("d1", DeviceType.SWITCH, 10, 20)
    controller.move_device(device.id, 50, 60)
    assert (device.x, device.y) == (50, 60)
    controller.undo()
    assert (device.x, device.y) == (10, 20)
    controller.redo()
    assert (device.x, device.y) == (50, 60)


def test_move_device_command_missing_device_is_noop():
    plan = NetworkPlan(name="p")
    cmd = MoveDeviceCommand(plan, "ghost", 5, 5)
    assert cmd.old == (0.0, 0.0)  # fallback when the device is absent
    cmd.execute()  # neither call should raise
    cmd.undo()


def test_delete_device_command_missing_device_undo_returns():
    plan = NetworkPlan(name="p")
    cmd = DeleteDeviceCommand(plan, "ghost")
    assert cmd.device is None
    cmd.execute()
    cmd.undo()  # early return: nothing to restore
    assert plan.devices == []


# ------------------------------------------------------------- controller
def test_free_interfaces_unknown_device_returns_empty(controller):
    assert controller.free_interfaces("nope") == []


def test_interface_name_edge_cases(controller, pair):
    a, _ = pair
    assert controller.interface_name(a.id, None) == ""  # unset id
    assert controller.interface_name("ghost", "iface") == ""  # unknown device
    assert controller.interface_name(a.id, "bogus") == ""  # unknown interface
    assert controller.interface_name(a.id, a.interfaces[0].id) == a.interfaces[0].name


def test_devices_in_site_passthrough(controller, pair):
    a, _ = pair
    site = controller.add_site("Rack", -50, -50, width=400, height=300)
    inside = controller.devices_in_site(site.id)
    assert a in inside


def test_get_interface_unknown_device_returns_none(controller):
    assert controller.plan.interface_for("ghost", "iface-id") is None


# ------------------------------------------------------------- validation
def test_validate_flags_overlapping_subnets(controller):
    controller.plan.add_subnet(Subnet(name="a", cidr="10.0.0.0/24"))
    controller.plan.add_subnet(Subnet(name="b", cidr="10.0.0.0/25"))
    issues = validate(controller.plan)
    assert any("overlap" in i.message for i in issues)


def test_validate_flags_duplicate_macs(controller, pair):
    a, b = pair
    a.interfaces[0].mac_address = "aa:bb:cc:00:11:22"
    b.interfaces[0].mac_address = "AA:BB:CC:00:11:22"  # same MAC, different case
    issues = validate(controller.plan)
    dupes = [i for i in issues if "Duplicate MAC" in i.message]
    assert len(dupes) == 1
    assert dupes[0].severity is Severity.WARNING


# --------------------------------------------------------------- entities
def test_vlan_mode_labels():
    assert VlanMode.ACCESS.label == "Access"
    assert VlanMode.TRUNK.label == "Trunk"


def test_subnet_network_property():
    subnet = Subnet(name="lan", cidr="192.168.1.0/24")
    assert subnet.network.num_addresses == 256


def test_config_format_labels_and_comment_prefixes():
    for fmt in ConfigFormat:
        assert fmt.label
        assert isinstance(fmt.comment_prefixes, tuple)


def test_detect_config_format_ios_keywords_without_version():
    text = "interface GigabitEthernet0/1\n switchport mode access\n"
    assert detect_config_format(text) is ConfigFormat.CISCO_IOS


def test_detect_config_format_cfg_extension_with_braces():
    """A .cfg brace fragment, such as a firewall-only EdgeOS snippet, is
    Ubiquiti; a Junos one is caught first (#232)."""
    text = "firewall {\n  all-ping enable\n}\n"
    assert detect_config_format(text, "edge.cfg") is ConfigFormat.UBIQUITI
    junos = "interfaces {\n    ge-0/0/0 {\n        unit 0;\n    }\n}\n"
    assert detect_config_format(junos, "r.cfg") is ConfigFormat.PLAIN_TEXT


def test_interface_by_name():
    device = Device(name="sw", device_type=DeviceType.SWITCH)
    device.interfaces.append(Interface(name="Gig0/1"))
    iface = device.interfaces[0]
    assert device.interface_by_name(iface.name) is iface
    assert device.interface_by_name("nope") is None


# ------------------------------------------------------------------ model
def test_add_link_requires_both_devices():
    plan = NetworkPlan(name="p")
    device = Device(name="a", device_type=DeviceType.SWITCH)
    plan.add_device(device)
    link = Link(a_device_id=device.id, b_device_id="ghost")
    with pytest.raises(ValueError):
        plan.add_link(link)


def test_interface_for_edge_cases(controller, pair):
    a, _ = pair
    plan = controller.plan
    assert plan.interface_for(a.id, None) is None
    assert plan.interface_for("ghost", "iface") is None
    assert plan.interface_for(a.id, a.interfaces[0].id) is a.interfaces[0]


def test_add_subnet_and_neighbors(controller, pair):
    a, b = pair
    plan = controller.plan
    subnet = plan.add_subnet(Subnet(name="lan", cidr="10.1.0.0/24"))
    assert plan.subnets[subnet.id] is subnet
    controller.add_link(a.id, b.id, LinkType.ETHERNET)
    assert plan.neighbors(a.id) == [b]


# ----------------------------------------------------------------- layout
@pytest.mark.parametrize("algorithm", ["circular", "kamada_kawai"])
def test_auto_layout_alternate_algorithms(controller, pair, algorithm):
    a, b = pair
    controller.add_link(a.id, b.id, LinkType.ETHERNET)
    controller.run_auto_layout(algorithm)
    assert (a.x, a.y) != (b.x, b.y)


@pytest.mark.parametrize("algorithm", ["spring", "circular", "kamada_kawai"])
def test_auto_layout_leaves_no_two_cards_overlapping(controller, algorithm):
    """A fixed scale squeezed every plan into about 800 units, piling the
    cards on top of each other. The layout now spreads just far enough."""
    from netplanner.domain.layout import CARD_GAP
    from netplanner.export.nodecard import build_card

    kinds = [DeviceType.ROUTER, DeviceType.SWITCH, DeviceType.FIREWALL, DeviceType.SERVER,
             DeviceType.ACCESS_POINT, DeviceType.WORKSTATION]
    devices = [controller.add_device(f"d{i}", kinds[i % len(kinds)], 0, 0) for i in range(12)]
    for i in range(1, 12):  # a hub and a chain, so the layout has structure
        controller.add_link(devices[0 if i % 3 else i - 1].id, devices[i].id, LinkType.ETHERNET)
    controller.run_auto_layout(algorithm)

    boxes = []
    for d in devices:
        card = build_card(d, plan=controller.plan)
        boxes.append((d.x - card.width / 2, d.y - card.height / 2,
                      d.x + card.width / 2, d.y + card.height / 2))
    for i, (l1, t1, r1, b1) in enumerate(boxes):
        for l2, t2, r2, b2 in boxes[i + 1:]:
            apart_x = l2 >= r1 + CARD_GAP - 1e-6 or l1 >= r2 + CARD_GAP - 1e-6
            apart_y = t2 >= b1 + CARD_GAP - 1e-6 or t1 >= b2 + CARD_GAP - 1e-6
            assert apart_x or apart_y


def _snap(pos, sizes):
    """Card centres for loose cards, by id: the grid placement on its own."""
    from netplanner.domain.layout import CARD_GAP, _place, _Unit

    cell_w = max((w for w, _ in sizes.values()), default=0.0) + CARD_GAP
    cell_h = max((h for _, h in sizes.values()), default=0.0) + CARD_GAP
    units = [_Unit(k, *sizes.get(k, (0.0, 0.0)), {k: (0.0, 0.0)}, (float(x), float(y)))
             for k, (x, y) in pos.items()]
    return _place(units, cell_w, cell_h)


def _rects_apart(a, b, gap=0.0):
    """Two (left, top, right, bottom) boxes don't overlap, with `gap` to spare."""
    return (a[2] + gap <= b[0] or b[2] + gap <= a[0]
            or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def _card_rect(device, plan):
    from netplanner.export.nodecard import build_card

    card = build_card(device, plan=plan)
    return (device.x - card.width / 2, device.y - card.height / 2,
            device.x + card.width / 2, device.y + card.height / 2)


def test_kamada_kawai_lays_out_each_linked_group_apart(controller):
    """#111: Kamada-Kawai on a whole plan with unlinked devices put every
    linked device on one point. Each connected group is laid out alone."""
    from netplanner.domain.layout import auto_layout

    chain = [controller.add_device(f"sw{n}", DeviceType.SWITCH, 0, 0) for n in range(3)]
    controller.add_link(chain[0].id, chain[1].id)
    controller.add_link(chain[1].id, chain[2].id)
    for n in range(3):
        controller.add_device(f"lone{n}", DeviceType.ROUTER, 0, 0)
    auto_layout(controller.plan, "kamada_kawai")
    points = {(round(d.x), round(d.y)) for d in controller.plan.devices}
    assert len(points) == 6  # nobody on top of anybody
    xs = [d.x for d in chain]
    assert max(xs) - min(xs) > 100 or max(d.y for d in chain) - min(d.y for d in chain) > 100
    # Everything stays inside the usual spread.
    assert all(abs(d.x) <= 400.001 and abs(d.y) <= 400.001 for d in controller.plan.devices)


@pytest.mark.parametrize("algorithm", ["spring", "circular", "kamada_kawai"])
def test_auto_layout_keeps_each_site_with_its_devices(controller, algorithm):
    """Membership is positional, so moving devices but not sites emptied
    them. Each site's devices are now laid out inside it, and the site
    moves as one block; nothing overlaps, and no site shrinks."""
    plan = controller.plan
    room = controller.add_site("Server Room", -100, -100, width=900, height=500)
    lobby = controller.add_site("Lobby", 900, -100, width=300, height=300)
    controller.add_site("Empty store", 2000, 2000, width=400, height=300)
    inside = [controller.add_device(f"s{i}", DeviceType.SWITCH, 150 * i, 100) for i in range(4)]
    door = [controller.add_device(f"d{i}", DeviceType.CARD_READER, 1000 + 50 * i, 50)
            for i in range(3)]
    outside = [controller.add_device(f"o{i}", DeviceType.ROUTER, 300 * i, 900) for i in range(5)]
    for d in door + outside:
        controller.add_link(inside[0].id, d.id, LinkType.ETHERNET)
    before = {s.id: {d.id for d in plan.devices_in_site(s.id)} for s in plan.sites.values()}
    sizes_before = {s.id: (s.width, s.height) for s in plan.sites.values()}

    controller.run_auto_layout(algorithm)

    after = {s.id: {d.id for d in plan.devices_in_site(s.id)} for s in plan.sites.values()}
    assert after == before
    assert after[room.id] == {d.id for d in inside} and after[lobby.id] == {d.id for d in door}
    for s in plan.sites.values():
        assert s.width >= sizes_before[s.id][0] and s.height >= sizes_before[s.id][1]
    cards = [_card_rect(d, plan) for d in plan.devices]
    for i, a in enumerate(cards):
        assert all(_rects_apart(a, b) for b in cards[i + 1:])
    boxes = [(s.x, s.y, s.x + s.width, s.y + s.height) for s in plan.sites.values()]
    for i, a in enumerate(boxes):
        assert all(_rects_apart(a, b) for b in boxes[i + 1:])
    # And every card sits wholly inside its site, below the title band.
    from netplanner.domain.layout import SITE_HEADER

    for s in (room, lobby):
        for d in plan.devices_in_site(s.id):
            left, top, right, bottom = _card_rect(d, plan)
            assert s.x <= left and right <= s.x + s.width
            assert s.y + SITE_HEADER <= top and bottom <= s.y + s.height


def test_a_full_site_grows_to_fit_its_devices(controller):
    site = controller.add_site("Closet", 0, 0, width=200, height=150)
    crowd = [controller.add_device(f"s{i}", DeviceType.SWITCH, 100, 75) for i in range(6)]
    controller.run_auto_layout()
    assert site.width > 200 and site.height > 150
    assert {d.id for d in controller.plan.devices_in_site(site.id)} == {d.id for d in crowd}


def test_auto_layout_keeps_blade_nodes_around_their_enclosure(controller):
    from netplanner.domain.catalog import find_template, nodes_for

    frame = find_template("Dell/PowerEdge MX7000")
    enclosure = controller.add_device_from_template(frame, 0, 0)
    nodes = [controller.add_node(enclosure.id, nodes_for(frame)[0], bay)
             for bay in controller.free_bays(enclosure.id)[:3]]
    loose = controller.add_device("rtr1", DeviceType.ROUTER, 0, 900)
    controller.add_link(enclosure.id, loose.id, LinkType.ETHERNET)
    offsets = [v for n in nodes for v in (n.x - enclosure.x, n.y - enclosure.y)]

    controller.run_auto_layout()

    moved = [v for n in nodes for v in (n.x - enclosure.x, n.y - enclosure.y)]
    assert moved == pytest.approx(offsets)
    cards = [_card_rect(d, controller.plan) for d in controller.plan.devices]
    for i, a in enumerate(cards):
        assert all(_rects_apart(a, b) for b in cards[i + 1:])


def test_a_nested_site_stays_inside_the_one_holding_it(controller):
    """Each site used to be placed on its own, pulling a rack out of its hall."""
    plan = controller.plan
    hall = controller.add_site("Hall", 0, 0, width=1500, height=1500)
    rack = controller.add_site("Rack", 100, 100, width=400, height=400)
    controller.add_site("Shelf", 600, 600, width=300, height=300)  # empty, inside the hall
    a = controller.add_device("a", DeviceType.SWITCH, 200, 200)
    b = controller.add_device("b", DeviceType.SWITCH, 1000, 1000)
    c = controller.add_device("c", DeviceType.ROUTER, 3000, 3000)
    controller.add_link(a.id, b.id, LinkType.ETHERNET)
    controller.add_link(b.id, c.id, LinkType.ETHERNET)
    before = {s.id: {d.id for d in plan.devices_in_site(s.id)} for s in plan.sites.values()}

    controller.run_auto_layout()

    after = {s.id: {d.id for d in plan.devices_in_site(s.id)} for s in plan.sites.values()}
    assert after == before
    for inner in (s for s in plan.sites.values() if s is not hall):
        assert hall.x <= inner.x and inner.x + inner.width <= hall.x + hall.width
        assert hall.y <= inner.y and inner.y + inner.height <= hall.y + hall.height
    assert c.id not in after[hall.id] and a.id in after[rack.id]


def test_auto_layout_reseats_dragged_blade_nodes(controller):
    """The group's footprint came from where the nodes sat, so one dragged
    far off bloated it, and one dragged onto the frame still overlapped."""
    from netplanner.domain.catalog import find_template, nodes_for
    from netplanner.domain.layout import seat_offset
    from netplanner.export.nodecard import NODE_W, build_card

    frame = find_template("Dell/PowerEdge MX7000")
    enclosure = controller.add_device_from_template(frame, 0, 0)
    nodes = [controller.add_node(enclosure.id, nodes_for(frame)[0], bay)
             for bay in controller.free_bays(enclosure.id)[:3]]
    nodes[0].x, nodes[0].y = 4000.0, 4000.0  # dragged far away
    nodes[1].x, nodes[1].y = enclosure.x, enclosure.y  # dragged onto the frame

    controller.run_auto_layout()

    plan = controller.plan
    for index, node in enumerate(nodes):
        dx, dy = seat_offset(index, build_card(enclosure, plan=plan).height, NODE_W,
                             build_card(node, plan=plan).height)
        assert (node.x - enclosure.x, node.y - enclosure.y) == pytest.approx((dx, dy))
    cards = [_card_rect(d, plan) for d in plan.devices]
    for i, a in enumerate(cards):
        assert all(_rects_apart(a, b) for b in cards[i + 1:])


def test_blade_nodes_in_odd_bays_still_get_their_own_seats():
    """A node in a bay the template doesn't list, or two in one bay, take
    the next free seats rather than landing on each other."""
    from netplanner.domain.entities import Device
    from netplanner.domain.layout import seat_offsets

    enclosure = Device(name="enc1", device_type=DeviceType.ENCLOSURE,
                       manufacturer="Dell", device_model="PowerEdge MX7000")
    nodes = [Device(name=f"n{i}", device_type=DeviceType.SERVER, enclosure_bay=bay)
             for i, bay in enumerate(["Slot 1", "Slot 1", "Nowhere"])]
    seats = seat_offsets(enclosure, nodes, lambda _id: (190.0, 200.0))
    assert len(set(seats.values())) == 3


def test_auto_layout_undoes_and_redoes_as_one_step(controller):
    """Sites move now too: undoing an earlier site move after a layout put
    the site back without its devices, emptying it."""
    plan = controller.plan
    site = controller.add_site("Room", 0, 0, width=400, height=300)
    a = controller.add_device("a", DeviceType.SWITCH, 100, 100)
    b = controller.add_device("b", DeviceType.ROUTER, 900, 900)
    controller.add_link(a.id, b.id, LinkType.ETHERNET)
    before = ((a.x, a.y), (b.x, b.y), (site.x, site.y, site.width, site.height))

    controller.run_auto_layout()
    after = ((a.x, a.y), (b.x, b.y), (site.x, site.y, site.width, site.height))
    controller.undo()
    assert ((a.x, a.y), (b.x, b.y), (site.x, site.y, site.width, site.height)) == before
    controller.redo()
    assert ((a.x, a.y), (b.x, b.y), (site.x, site.y, site.width, site.height)) == after
    assert [d.id for d in plan.devices_in_site(site.id)] == [a.id]


def test_a_tall_blade_node_clears_its_enclosure():
    from netplanner.domain.layout import CARD_GAP, seat_offset

    _, dy = seat_offset(0, enclosure_height=100.0, node_width=190.0, node_height=400.0)
    assert dy - 400.0 / 2 >= 100.0 / 2 + CARD_GAP - 1e-9  # node top below frame bottom
    assert seat_offset(0, 100.0, 190.0, 200.0)[1] == 100.0 / 2 + 160  # usual nodes unchanged


def test_a_shared_bay_does_not_push_a_node_out_of_its_own():
    from netplanner.domain.entities import Device
    from netplanner.domain.layout import seat_offset, seat_offsets

    enclosure = Device(name="enc1", device_type=DeviceType.ENCLOSURE,
                       manufacturer="Dell", device_model="PowerEdge MX7000")
    a = Device(name="a", device_type=DeviceType.SERVER, enclosure_bay="Slot 1", id="a")
    b = Device(name="b", device_type=DeviceType.SERVER, enclosure_bay="Slot 1", id="b")
    c = Device(name="c", device_type=DeviceType.SERVER, enclosure_bay="Slot 2", id="c")
    seats = seat_offsets(enclosure, [a, b, c], lambda _id: (190.0, 200.0))
    assert seats["a"] == seat_offset(0, 200.0, 190.0, 200.0)
    assert seats["c"] == seat_offset(1, 200.0, 190.0, 200.0)  # still under Slot 2
    assert seats["b"] == seat_offset(2, 200.0, 190.0, 200.0)  # the next free seat


def test_a_chain_of_enclosures_places_each_device_once(controller):
    """C <- B <- A, or a device seated in itself, is possible only in a
    hand-edited file; each device must still land once, clear of the rest."""
    plan = controller.plan
    c = controller.add_device("c", DeviceType.ENCLOSURE, 0, 0)
    b = controller.add_device("b", DeviceType.ENCLOSURE, 500, 0)
    a = controller.add_device("a", DeviceType.SERVER, 900, 0)
    selfish = controller.add_device("s", DeviceType.SERVER, 1300, 0)
    b.enclosure_id, b.enclosure_bay = c.id, "Bay 1"
    a.enclosure_id, a.enclosure_bay = b.id, "Bay 1"
    selfish.enclosure_id = selfish.id
    controller.run_auto_layout()
    assert b.y > c.y  # seated under its frame
    cards = [_card_rect(d, plan) for d in plan.devices]
    for i, x in enumerate(cards):
        assert all(_rects_apart(x, y) for y in cards[i + 1:])


def test_cards_stay_clear_of_a_sites_notes(controller):
    from netplanner.domain.layout import SITE_HEADER, SITE_NOTES_H

    site = controller.add_site("Room", 0, 0, width=200, height=150,
                               notes="Building A\nRack 1\nBadge access\nKey at desk")
    crowd = [controller.add_device(f"s{i}", DeviceType.SWITCH, 100, 75) for i in range(3)]
    controller.run_auto_layout()
    for d in crowd:
        assert _card_rect(d, controller.plan)[1] >= site.y + SITE_HEADER + SITE_NOTES_H


def test_an_empty_nested_site_keeps_its_corner(controller):
    hall = controller.add_site("Hall", 0, 0, width=2000, height=2000)
    shelf = controller.add_site("Shelf", 1500, 1500, width=300, height=300)  # bottom right
    devices = [controller.add_device(f"d{i}", DeviceType.SWITCH, 200 + 300 * i, 300)
               for i in range(4)]
    for x, y in itertools.pairwise(devices):
        controller.add_link(x.id, y.id, LinkType.ETHERNET)
    controller.run_auto_layout()
    middle = (hall.x + hall.width / 2, hall.y + hall.height / 2)
    assert shelf.x + shelf.width / 2 > middle[0] and shelf.y + shelf.height / 2 > middle[1]


def test_add_node_in_an_unlisted_bay_takes_a_free_seat(controller):
    """It took the seat numbered by how many nodes there were, which could
    already be someone's."""
    from netplanner.domain.catalog import find_template, nodes_for

    frame = find_template("Dell/PowerEdge MX7000")
    enclosure = controller.add_device_from_template(frame, 0, 0)
    first = controller.add_node(enclosure.id, nodes_for(frame)[0], "Slot 1")
    third = controller.add_node(enclosure.id, nodes_for(frame)[0], "Slot 3")
    odd = controller.add_node(enclosure.id, nodes_for(frame)[0], "Nowhere")
    assert len({(n.x, n.y) for n in (first, third, odd)}) == 3


def test_an_empty_site_keeps_its_place_relative_to_the_plan(controller):
    """Every empty site used to be pulled to the middle of the plan."""
    west = controller.add_site("West store", -5000, 0, width=300, height=300)
    east = controller.add_site("East store", 5000, 0, width=300, height=300)
    a = controller.add_device("a", DeviceType.SWITCH, -4000, 150)
    b = controller.add_device("b", DeviceType.SWITCH, 4000, 150)
    controller.add_link(a.id, b.id, LinkType.ETHERNET)
    controller.run_auto_layout()
    assert west.x + west.width / 2 < 0 < east.x + east.width / 2


def test_a_device_in_nested_sites_goes_with_the_smallest(controller):
    from netplanner.domain.layout import _site_of

    hall = controller.add_site("Hall", 0, 0, width=1000, height=1000)
    rack = controller.add_site("Rack", 100, 100, width=300, height=300)
    assert _site_of(controller.plan, 200, 200) is rack
    assert _site_of(controller.plan, 800, 800) is hall
    assert _site_of(controller.plan, 5000, 5000) is None


def test_grid_snapping_separates_coincident_and_crowded_devices():
    """Each device takes its own cell, so nothing overlaps however many
    there are or however close the algorithm put them, and the plan stays
    compact: a uniform scale set by the closest pair spread a 400-device
    plan across tens of thousands of units and still overlapped."""
    from netplanner.domain.layout import CARD_GAP

    card = (190.0, 278.0)
    same = _snap({"a": (0.0, 0.0), "b": (0.0, 0.0)}, {"a": card, "b": card})
    assert same["a"] != same["b"]

    n = 400
    pos = {f"d{i}": (math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n))
           for i in range(n)}
    placed = _snap(pos, dict.fromkeys(pos, card))
    cells = {(round(x / (card[0] + CARD_GAP)), round(y / (card[1] + CARD_GAP)))
             for x, y in placed.values()}
    assert len(cells) == n  # one device per cell: no two cards can touch
    xs = [x for x, _ in placed.values()]
    assert max(xs) - min(xs) < 50 * (card[0] + CARD_GAP)  # about 2*sqrt(n) cells
    # The layout keeps its shape: a device on the right stays on the right.
    assert placed["d0"][0] > 0 > placed[f"d{n // 2}"][0]


def test_grid_rings_keep_proportions_and_stay_quick():
    import time

    from netplanner.domain.layout import _ring

    assert _ring(0, 0, 0) == [(0, 0)]
    for r in (1, 2, 5):
        cells = _ring(3, -2, r)
        assert len(cells) == len(set(cells)) == 8 * r
        assert all(max(abs(x - 3), abs(y + 2)) == r for x, y in cells)

    # Cards much taller than wide: a circle stays round, not stretched tall.
    n, card = 24, (190.0, 400.0)
    pos = {f"d{i}": (math.cos(2 * math.pi * i / n), math.sin(2 * math.pi * i / n))
           for i in range(n)}
    placed = _snap(pos, dict.fromkeys(pos, card))
    xs, ys = [p[0] for p in placed.values()], [p[1] for p in placed.values()]
    assert 0.6 < (max(xs) - min(xs)) / (max(ys) - min(ys)) < 1.7

    # Thousands crowded at one spot, which a full-square scan made crawl.
    start = time.perf_counter()
    crowd = _snap({f"c{i}": (0.0, 0.0) for i in range(2000)}, {})
    assert len(set(crowd.values())) == 2000
    assert time.perf_counter() - start < 10


def test_nearest_free_cell_prefers_the_closest():
    from netplanner.domain.layout import _Grid, _nearest_free

    assert _nearest_free(0.0, 0.0, _Grid()) == (0, 0)
    # (0, 0) taken: of its neighbours, the one the point leans towards.
    assert _nearest_free(0.3, 0.0, _Grid({(0, 0)})) == (1, 0)
    assert _nearest_free(0.0, -0.4, _Grid({(0, 0)})) == (0, -1)


def _brute_nearest_free(fx, fy, taken, weight, span, side):
    """The nearest free span by looking at every spot near the taken cells,
    which all lie in [-side, side): the answer _nearest_free must give,
    ties and all. A spot farther out is free, and so is the spot on this
    box's edge between it and the point, which is no farther away."""
    k, m = span
    best = None
    for gx in range(-side - k - 1, side + 2):
        for gy in range(-side - m - 1, side + 2):
            if any((gx + i, gy + j) in taken for i in range(k) for j in range(m)):
                continue
            score = (math.hypot((gx - fx) * weight[0], (gy - fy) * weight[1]), (gx, gy))
            if best is None or score < best:
                best = score
    return best[1]


def test_nearest_free_span_matches_a_full_search():
    """The tiled search finds exactly the spot a look at every cell would,
    near the point or far past a crowd, with ties on the smaller (x, y)."""
    import random

    from netplanner.domain.layout import _Grid, _nearest_free

    rnd = random.Random(224)  # noqa: S311 - reproducible test data, not secrets
    for trial in range(400):
        side = rnd.choice((3, 12, 40))
        fill = rnd.choice((0.3, 0.8, 1.0))
        taken = {(x, y) for x in range(-side, side) for y in range(-side, side)
                 if rnd.random() < fill}
        # Some points sit on a cell or exactly between two, for ties.
        fx = rnd.choice((rnd.uniform(-side, side), rnd.randrange(-side, side) + 0.5, 0.0))
        fy = rnd.choice((rnd.uniform(-side, side), rnd.randrange(-side, side), -0.5))
        weight = rnd.choice(((1.0, 1.0), (1.0, 1.4375), (2.5, 1.0)))
        span = rnd.choice(((1, 1), (1, 1), (2, 1), (3, 2), (4, 6)))
        got = _nearest_free(fx, fy, _Grid(taken), weight, span)
        assert got == _brute_nearest_free(fx, fy, taken, weight, span, side), trial


def test_grid_counts_each_taken_cell_once():
    from netplanner.domain.layout import _TILES, _Grid

    grid = _Grid()
    side = _TILES[0]
    for x in range(side):
        for y in range(side):
            assert not grid.full(0, (0, 0))
            grid.take((x, y))
    grid.take((0, 0))  # again: still one cell
    assert grid.full(0, (0, 0))
    assert grid.counts[-1][(0, 0)] == side * side


def test_a_crowd_is_placed_without_looking_at_every_cell():
    """Thousands of cards wanting one spot: each looks at a number of cells
    that grows far slower than the crowd, where searching outward from the
    spot looked at about every card already placed (#224). Counted, not
    timed."""
    from netplanner.domain import layout

    looks = [0]

    class CountingSet(set):
        def __contains__(self, cell):
            looks[0] += 1
            return super().__contains__(cell)

    class CountingGrid(layout._Grid):
        def __init__(self, cells=()):
            super().__init__(cells)
            self.cells = CountingSet(self.cells)

    per_card = {}
    with patch.object(layout, "_Grid", CountingGrid):
        for n in (500, 4000):
            looks[0] = 0
            placed = _snap({f"c{i}": (0.0, 0.0) for i in range(n)}, {})
            assert len(set(placed.values())) == n
            per_card[n] = looks[0] / n
    # Eight times the cards; a search that looked at every placed card
    # would look eight times as long per card. The ceiling is only a
    # backstop, far above what the tiles give.
    assert per_card[4000] < 2 * per_card[500]
    assert per_card[4000] < 1000


# --------------------------------------------------------------- geometry
def test_parallel_link_offsets_ignores_self_loops():
    loop = Link(a_device_id="x", b_device_id="x")
    normal = Link(a_device_id="x", b_device_id="y")
    offsets = parallel_link_offsets([loop, normal])
    assert loop.id not in offsets
    assert normal.id in offsets


def test_offset_endpoints_zero_and_nonzero():
    assert offset_endpoints(0, 0, 10, 0, 0) == (0, 0, 10, 0)
    # Degenerate zero-length segment: returned unchanged.
    assert offset_endpoints(3, 3, 3, 3, 5) == (3, 3, 3, 3)
    _, y1, _, y2 = offset_endpoints(0, 0, 10, 0, 5)
    assert (y1, y2) == (5, 5)  # perpendicular shift for a horizontal line


def test_point_along():
    assert point_along(0, 0, 10, 20, 0.5) == (5, 10)


def test_label_anchor_degenerate_direction():
    # Target coincides with the center: fall back to the exit point.
    ex_ey = label_anchor(0, 0, 0, 0, 50, 30, 40, 10)
    assert len(ex_ey) == 2  # falls back to the raw exit point


# ----------------------------------------------------------------- styles
def test_style_for_value_lookup_and_fallback():
    assert style_for_value(DeviceType.ROUTER.value) is STYLES[DeviceType.ROUTER]
    assert style_for_value("not-a-type") is STYLES[DeviceType.OTHER]


def test_link_style_for_value_fallback():
    assert link_style_for_value("not-a-media") is LINK_STYLES[LinkType.ETHERNET]


# -------------------------------------------------------------------- log
def test_default_log_dir_xdg_fallback(monkeypatch, tmp_path):
    monkeypatch.delenv("NETPLANNER_LOG_DIR", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert default_log_dir() == tmp_path / "netplanner" / "logs"


# ------------------------------------------------------------ persistence
def _rich_plan() -> NetworkPlan:
    plan = NetworkPlan(name="rich")
    a = Device(name="sw1", device_type=DeviceType.SWITCH)
    a.interfaces.append(Interface(name="Gig0/1"))
    b = Device(name="rtr1", device_type=DeviceType.ROUTER)
    b.interfaces.append(Interface(name="Gig0/0"))
    plan.add_device(a)
    plan.add_device(b)
    plan.add_link(
        Link(
            a_device_id=a.id,
            b_device_id=b.id,
            a_interface_id=a.interfaces[0].id,
            b_interface_id=b.interfaces[0].id,
        )
    )
    plan.add_subnet(Subnet(name="lan", cidr="10.9.0.0/24"))
    plan.add_vlan(Vlan(vlan_id=10, name="users"))
    return plan


def test_project_file_roundtrip_with_subnets_vlans_links(tmp_path):
    plan = _rich_plan()
    path = tmp_path / "plan.netplan"
    save_project(plan, path)
    loaded = load_project(path)
    assert [d.name for d in loaded.devices] == ["sw1", "rtr1"]
    assert len(loaded.links) == 1
    assert [s.cidr for s in loaded.subnets.values()] == ["10.9.0.0/24"]
    assert [v.vlan_id for v in loaded.vlans.values()] == [10]


def test_project_file_write_failure_wrapped(tmp_path):
    plan = _rich_plan()
    # A directory in place of the file forces an OSError from open().
    target = tmp_path / "blocked.netplan"
    target.mkdir()
    with pytest.raises(PersistenceError) as excinfo:
        save_project(plan, target)
    assert "blocked.netplan" in str(excinfo.value)


def test_repository_roundtrip_with_meta_and_delete(tmp_path):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan = _rich_plan()
    repo.save(plan)
    loaded = repo.load(plan.id)
    assert [s.cidr for s in loaded.subnets.values()] == ["10.9.0.0/24"]
    assert [v.vlan_id for v in loaded.vlans.values()] == [10]
    assert len(loaded.links) == 1

    repo.delete(plan.id)
    assert repo.list_plans() == []
    repo.delete(plan.id)  # deleting a missing row is a silent no-op


def test_repository_save_failure_wrapped(tmp_path, monkeypatch):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    monkeypatch.setattr(
        repo, "_save_impl", MagicMock(side_effect=SQLAlchemyError("boom"))
    )
    with pytest.raises(PersistenceError) as excinfo:
        repo.save(_rich_plan())
    assert "boom" in str(excinfo.value)


def test_repository_load_failure_wrapped(tmp_path, monkeypatch):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    monkeypatch.setattr(
        repo, "_load_impl", MagicMock(side_effect=SQLAlchemyError("bad read"))
    )
    with pytest.raises(PersistenceError) as excinfo:
        repo.load("some-id")
    assert "bad read" in str(excinfo.value)


def test_device_type_labels_keep_acronyms():
    """AP and REX stay in capitals; every other word is title-cased (#174)."""
    labels = {t: t.label for t in DeviceType}
    assert labels[DeviceType.AP_RADIO] == "AP Radio"
    assert labels[DeviceType.REX_SENSOR] == "REX Sensor"
    assert labels[DeviceType.ACCESS_POINT] == "Access Point"
    assert labels[DeviceType.ACCESS_CONTROL_PANEL] == "Access Control Panel"
    assert labels[DeviceType.SECURITY_CAMERA] == "Security Camera"
