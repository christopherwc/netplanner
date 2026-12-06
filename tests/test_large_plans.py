"""Large plans: work that should grow with the plan, not with its square.

Each test counts the calls a slow path would make, rather than timing
anything, so a return to a pairwise scan fails here without the test
being at the mercy of a busy machine.
"""

from __future__ import annotations

import os
import random
from ipaddress import IPv4Network
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QApplication, QMenu

from netplanner.app.controller import AppController
from netplanner.app.validation import (
    Issue,
    Severity,
    _check_enclosure_bays,
    _check_overlapping_subnets,
)
from netplanner.domain.catalog import find_template, nodes_for
from netplanner.domain.entities import ConfigFile, Device, DeviceType, Interface, Subnet
from netplanner.domain.model import NetworkPlan
from netplanner.export import nodecard
from netplanner.export.vlans import plan_vlan_usage
from netplanner.gui.canvas import DeviceItem, PlanScene
from netplanner.gui.main_window import MainWindow

SUPERBLADE = "Supermicro/SBE-610J"


def _pairwise_overlaps(plan: NetworkPlan) -> list[str]:
    """What the overlap check reported when it compared every pair."""
    parsed = []
    for subnet in plan.subnets.values():
        try:
            parsed.append((subnet, subnet.network))
        except ValueError:
            continue
    return [
        f"Subnets {a.cidr} and {b.cidr} overlap"
        for i, (a, a_net) in enumerate(parsed)
        for b, b_net in parsed[i + 1:]
        if a_net.overlaps(b_net)
    ]


def _random_plan(seed: int) -> NetworkPlan:
    """Nested, repeated, disjoint and malformed subnets, in random order."""
    rnd = random.Random(seed)  # noqa: S311 - reproducible test data, not secrets
    plan = NetworkPlan()
    for _ in range(rnd.randrange(1, 60)):
        prefix = rnd.randrange(8, 33)
        base = rnd.choice((0x0A000000, 0x0A010000, 0xC0A80000)) + rnd.randrange(0, 1 << 18)
        net = IPv4Network((base >> (32 - prefix) << (32 - prefix), prefix))
        plan.add_subnet(Subnet(cidr=str(net)))
        if rnd.random() < 0.1:
            plan.add_subnet(Subnet(cidr=str(net)))  # the same block twice
        if rnd.random() < 0.05:
            plan.add_subnet(Subnet(cidr="10.0.0.1/24"))  # host bits set: invalid
    return plan


def test_overlapping_subnets_match_a_pairwise_scan_exactly():
    """Same issues, in the same order, as comparing every pair."""
    for seed in range(300):
        plan = _random_plan(seed)
        got = [i.message for i in _check_overlapping_subnets(plan)
               if i.message.endswith(" overlap")]
        assert got == _pairwise_overlaps(plan), seed


def test_invalid_subnets_still_come_before_the_overlaps():
    plan = NetworkPlan()
    for cidr in ("10.0.0.0/16", "10.0.1.0/24", "10.0.0.1/24", "10.0.1.0/24"):
        plan.add_subnet(Subnet(cidr=cidr))
    issues = _check_overlapping_subnets(plan)
    assert issues[0].message.startswith("Subnet '10.0.0.1/24' is not a valid network")
    assert issues[1:] == [
        Issue(Severity.ERROR, "Subnets 10.0.0.0/16 and 10.0.1.0/24 overlap"),
        Issue(Severity.ERROR, "Subnets 10.0.0.0/16 and 10.0.1.0/24 overlap"),
        Issue(Severity.ERROR, "Subnets 10.0.1.0/24 and 10.0.1.0/24 overlap"),
    ]


def test_five_thousand_subnets_are_not_compared_pairwise():
    """5000 disjoint /24s: a pairwise scan makes 12.5 million comparisons."""
    plan = NetworkPlan()
    for i in range(5000):
        plan.add_subnet(Subnet(cidr=f"10.{i // 256}.{i % 256}.0/24"))
    calls = 0
    real = IPv4Network.overlaps

    def counted(self, other):
        nonlocal calls
        calls += 1
        if calls > 50_000:  # stop a slow path early rather than run it out
            raise AssertionError("subnets compared pairwise")
        return real(self, other)

    with patch.object(IPv4Network, "overlaps", counted):
        assert _check_overlapping_subnets(plan) == []
    assert calls < 50_000


class _Name(str):
    """A device name or id that counts how often it is compared for
    equality."""

    compared = 0

    def __eq__(self, other):
        _Name.compared += 1
        return str.__eq__(self, other)

    __hash__ = str.__hash__


def test_vlan_legend_lists_devices_without_rescanning_the_list():
    """3000 devices on one VLAN: checking each against the devices listed
    so far compares 4.5 million pairs. The tally keys on device ids
    (#312), so the ids count their comparisons as well as the names."""
    plan = NetworkPlan()
    for i in range(3000):
        plan.add_device(Device(id=_Name(f"id{i}"), name=_Name(f"d{i}"),
                               interfaces=[Interface(name="e0")]))
    plan.add_device(Device(id=_Name("id-last"), name=_Name("d0"),
                           interfaces=[Interface(name="e0")]))
    _Name.compared = 0
    (usage,) = plan_vlan_usage(plan)
    assert _Name.compared < 10_000
    # The last device shares d0's name but is a device of its own (#312).
    assert usage.device_names == [*(f"d{i}" for i in range(3000)), "d0"]
    assert usage.native_on == usage.device_names
    assert (usage.access_interfaces, usage.device_count) == (3001, 3001)


def _counting_devices():
    """Count whole-plan device scans: each read of plan.devices is one."""
    calls = {"devices": 0}
    real = NetworkPlan.devices.fget

    def counted(self):
        calls["devices"] += 1
        return real(self)

    return calls, patch.object(NetworkPlan, "devices", property(counted))


def _enclosure_plan(enclosures: int) -> NetworkPlan:
    """Enclosures from a template, three nodes each: two share a bay,
    and one names a bay the enclosure doesn't have."""
    host = find_template(SUPERBLADE)
    node = nodes_for(host)[0]
    plan = NetworkPlan()
    for e in range(enclosures):
        frame = plan.add_device(Device(
            name=f"enc{e}", device_type=DeviceType.ENCLOSURE,
            manufacturer=host.manufacturer, device_model=host.model))
        for n, bay in enumerate((host.node_bays[0], host.node_bays[0], "no such bay")):
            plan.add_device(Device(
                name=f"enc{e}-n{n}", device_type=DeviceType.SERVER,
                manufacturer=node.manufacturer, device_model=node.model,
                enclosure_id=frame.id, enclosure_bay=bay))
    return plan


def test_enclosure_bays_scan_the_plan_a_fixed_number_of_times():
    plan = _enclosure_plan(200)
    expected = [i.message for i in _check_enclosure_bays(_enclosure_plan(2))]
    calls, counting = _counting_devices()
    with counting:
        issues = _check_enclosure_bays(plan)
    assert calls["devices"] <= 2
    assert len(issues) == 200 * 2
    assert [i.message for i in issues[:4]] == expected


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


def test_a_repaint_lays_each_card_out_once(app):
    """Qt asks for an item's boundingRect several times per paint; each
    used to lay the card out again. Now a paint lays out its own card
    and nothing else does, however often the scene is drawn."""
    controller = AppController(repository=MagicMock())
    controller.plan = _enclosure_plan(20)
    scene = PlanScene(controller)
    scene.rebuild()
    devices = len(controller.plan.devices)
    image = QImage(800, 600, QImage.Format.Format_ARGB32)

    def render() -> None:
        painter = QPainter(image)
        scene.render(painter)
        painter.end()

    render()  # the first paint works out each card's size
    real = nodecard.build_card
    with patch.object(nodecard, "build_card", side_effect=real) as build_card:
        for _ in range(3):
            render()
    assert build_card.call_count == 3 * devices
    _assert_cards_fit(scene, controller.plan)


def _assert_cards_fit(scene: PlanScene, plan: NetworkPlan) -> None:
    """Every card on the scene is the size its content lays out to now."""
    assert set(scene._device_items) == {d.id for d in plan.devices}
    for item in scene._device_items.values():
        card = nodecard.build_card(item.device, plan=plan)
        rect = item.boundingRect()
        assert (rect.width(), rect.height()) == (card.width, card.height), item.device.name


class _MenuEvent:
    """The one thing a card's context menu asks of its event."""

    def screenPos(self) -> QPoint:
        return QPoint(10, 10)

    def accept(self) -> None:
        pass


@pytest.fixture()
def window(app):
    win = MainWindow(AppController(repository=MagicMock()))
    yield win
    win.close()
    win.deleteLater()


def test_a_card_keeps_its_size_in_step_with_edits_and_undo(window):
    """The card size is kept on the item, so every edit that changes it
    must leave a card of the new size: here ports, notes and a config,
    added through the properties dialog, then undone and redone from
    the Edit menu's handlers."""
    ctl, scene = window.controller, window.canvas._scene
    device = ctl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    window._refresh_all()
    image = QImage(400, 400, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    scene.render(painter)  # fills in each card's size
    painter.end()
    before = scene._device_items[device.id].boundingRect().height()

    ports = [*device.interfaces[:2], *(Interface(name=f"x{i}") for i in range(2))]
    device.interfaces = device.interfaces[:2]  # few enough that each port shows
    window._refresh_all()
    small = scene._device_items[device.id].boundingRect().height()
    assert small < before
    dialog = "netplanner.gui.canvas.DevicePropertiesDialog"
    with patch.object(QMenu, "exec", lambda menu, *a: next(
            a for a in menu.actions() if a.text().startswith("Edit properties"))), \
            patch(f"{dialog}.exec", return_value=1), \
            patch(f"{dialog}.result_interfaces", return_value=ports), \
            patch(f"{dialog}.result_notes", return_value="spine uplink " * 12), \
            patch(f"{dialog}.result_configs",
                  return_value=[ConfigFile(filename="sw1.cfg", content="hostname sw1\n")]):
        scene._device_items[device.id].contextMenuEvent(_MenuEvent())
    grown = scene._device_items[device.id].boundingRect().height()
    assert grown > small
    _assert_cards_fit(scene, ctl.plan)

    heights = [grown]
    for step in (window._undo, window._undo, window._redo, window._redo):
        step()
        _assert_cards_fit(scene, ctl.plan)
        heights.append(scene._device_items[device.id].boundingRect().height())
    # Configs, then the properties, come off and go back on.
    assert heights[2] == small and heights[4] == grown
    assert heights[1] < grown and heights[3] == heights[1]


def test_renaming_an_enclosure_repaints_its_nodes_cards(app):
    """A seated node's card says which enclosure it is in, so renaming
    the enclosure must redraw those cards too, not just its own."""
    controller = AppController(repository=MagicMock())
    controller.plan = _enclosure_plan(2)
    scene = PlanScene(controller)
    scene.rebuild()
    frame = controller.plan.devices[0]
    nodes = controller.plan.nodes_in(frame.id)
    repainted = set()
    with patch("netplanner.gui.canvas.QInputDialog.getText",
               return_value=("chassisA", True)), \
            patch.object(DeviceItem, "update",
                         lambda item, *a: repainted.add(item.device.id)):
        scene._device_items[frame.id]._rename()
    assert repainted == {frame.id, *(n.id for n in nodes)}
    for node in nodes:
        card = nodecard.build_card(node, plan=controller.plan)
        assert card.enclosure_line.endswith("of chassisA")
    scene.repaint_devices(["not on the scene"])  # skipped, not an error

    # A card not on a scene has no other cards to repaint; the rename
    # still goes through.
    loose = DeviceItem(frame, controller)
    with patch("netplanner.gui.canvas.QInputDialog.getText",
               return_value=("chassisB", True)):
        loose._rename()
    assert frame.name == "chassisB"


# ---------------------------------------------------- enclosure node counts
def test_seated_counts_match_nodes_in_for_every_device():
    plan = _enclosure_plan(5)
    # A node seated in an enclosure that isn't in the plan, and a device
    # seated in itself (possible only in a hand-edited file).
    plan.add_device(Device(name="orphan", device_type=DeviceType.SERVER, enclosure_id="gone"))
    odd = plan.add_device(Device(name="self", device_type=DeviceType.ENCLOSURE))
    odd.enclosure_id = odd.id
    counts = plan.seated_counts()
    for device_id in [*(d.id for d in plan.devices), "gone"]:
        assert counts.get(device_id, 0) == len(plan.nodes_in(device_id)), device_id


def test_enclosure_cards_count_their_nodes_once_per_pass(app):
    """A rebuild or a repaint reads the plan's device list a fixed number
    of times, however many enclosures it shows: each enclosure's card
    used to scan the whole plan for its nodes (#228)."""
    reads = {}
    for enclosures in (5, 40):
        controller = AppController(repository=MagicMock())
        controller.plan = _enclosure_plan(enclosures)
        scene = PlanScene(controller)
        image = QImage(400, 300, QImage.Format.Format_ARGB32)
        calls, counting = _counting_devices()
        with counting:
            scene.rebuild()
            for _ in range(3):
                painter = QPainter(image)
                scene.render(painter)
                painter.end()
        reads[enclosures] = calls["devices"]
        assert scene.seated is None  # nothing held between passes
    assert reads[5] == reads[40]


def test_an_enclosure_card_shows_a_node_seated_since_the_last_rebuild(app):
    """The counts last one paint pass, so a node seated without a rebuild
    still shows on the next paint: they can't go stale."""
    controller = AppController(repository=MagicMock())
    host = find_template(SUPERBLADE)
    frame = controller.add_device_from_template(host, 0, 0)
    scene = PlanScene(controller)
    scene.rebuild()
    image = QImage(400, 300, QImage.Format.Format_ARGB32)
    real = nodecard.build_card

    def drawn() -> set[str]:
        """The enclosure line of each card for the frame built in a paint."""
        built = []

        def record(*args, **kwargs):
            built.append(card := real(*args, **kwargs))
            return card

        with patch.object(nodecard, "build_card", side_effect=record):
            painter = QPainter(image)
            scene.render(painter)
            painter.end()
        return {card.enclosure_line for card in built if card.name == frame.name}

    assert drawn() == {f"Nodes: 0/{len(host.node_bays)} bays"}
    controller.add_node(frame.id, nodes_for(host)[0], host.node_bays[0])  # no rebuild
    assert drawn() == {f"Nodes: 1/{len(host.node_bays)} bays"}


def test_the_canvas_counts_enclosure_nodes_once_per_repaint(app):
    """The real view's paint, not only scene.render, holds the counts."""
    from netplanner.gui.canvas import NetworkCanvas

    reads = {}
    for enclosures in (5, 40):
        controller = AppController(repository=MagicMock())
        controller.plan = _enclosure_plan(enclosures)
        canvas = NetworkCanvas(controller)
        canvas.resize(600, 400)
        canvas.grab()  # first paint: the scene index and every card's size
        calls, counting = _counting_devices()
        with counting:
            for _ in range(3):
                canvas.viewport().update()
                canvas.grab()
        reads[enclosures] = calls["devices"]
        assert canvas.scene().seated is None
    assert reads[5] == reads[40]


def test_node_counts_are_dropped_however_a_block_ends(app):
    controller = AppController(repository=MagicMock())
    controller.plan = _enclosure_plan(2)
    scene = PlanScene(controller)
    with scene.counting_nodes():
        outer = scene.seated
        with scene.counting_nodes():
            assert scene.seated is outer  # an inner block keeps the outer counts
        assert scene.seated is outer
    assert scene.seated is None
    with pytest.raises(RuntimeError), scene.counting_nodes():
        raise RuntimeError("a pass that fails")
    assert scene.seated is None


def test_a_card_off_any_scene_counts_its_nodes_itself(app):
    controller = AppController(repository=MagicMock())
    controller.plan = _enclosure_plan(1)
    frame = controller.plan.devices[0]
    item = DeviceItem(frame, controller)
    assert item._seated() is None
    assert item.boundingRect().height() > 0


def test_an_export_counts_enclosure_nodes_once():
    from netplanner.export.renderer import build_scene

    reads = {}
    for enclosures in (5, 40):
        plan = _enclosure_plan(enclosures)
        calls, counting = _counting_devices()
        with counting:
            build_scene(plan)
        reads[enclosures] = calls["devices"]
    assert reads[5] == reads[40]
