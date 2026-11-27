"""Blade and modular systems: enclosures, the compute nodes in their bays."""

from __future__ import annotations

import os
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netplanner.app.controller import AppController
from netplanner.app.validation import Severity, validate
from netplanner.domain.catalog import (
    find_template,
    free_slots,
    load_catalog,
    modules_for,
    nodes_for,
)
from netplanner.domain.entities import Device, DeviceType, Interface
from netplanner.domain.interfaces import default_interfaces
from netplanner.domain.model import NetworkPlan
from netplanner.export import nodecard

SUPERBLADE = "Supermicro/SBE-610J"
D3 = "Lenovo/ThinkSystem D3 Chassis"


def _controller_with_enclosure(key: str = SUPERBLADE) -> tuple[AppController, Device]:
    controller = AppController(repository=MagicMock())
    enclosure = controller.add_device_from_template(find_template(key), 0, 0)
    return controller, enclosure


# ------------------------------------------------------------------ catalog
def test_every_enclosure_has_bays_and_nodes_that_fit_it():
    enclosures = [t for t in load_catalog() if t.device_type is DeviceType.ENCLOSURE]
    assert {t.manufacturer for t in enclosures} >= {"Lenovo", "Supermicro", "IEIT Systems"}
    for t in enclosures:
        assert t.node_bays and len(set(t.node_bays)) == len(t.node_bays)
        assert nodes_for(t), t.model
        assert t.rack_units
    models = {t.model for t in enclosures}
    for t in load_catalog():
        if t.fits:
            assert t.device_type is DeviceType.SERVER and t.hardware is not None
            assert set(t.fits) <= models, t.model


def test_an_enclosure_has_no_generic_ports():
    assert default_interfaces(DeviceType.ENCLOSURE) == []
    assert DeviceType.ENCLOSURE.label == "Enclosure"


def test_named_interconnect_slots_fill_with_their_modules():
    host = find_template(SUPERBLADE)
    assert [s.id for s in host.module_slots][:2] == ["ICM 1", "ICM 2"]
    module = modules_for(host.manufacturer, host.model)[0]
    ports = module.build_interfaces("ICM 1")
    assert ports[0].name.startswith("ICM 1 ")
    assert "ICM 1" not in free_slots(host, ports, "icm")
    assert "ICM 2" in free_slots(host, ports, "icm")
    # "ICM 10" would not be mistaken for a port of "ICM 1".
    assert "ICM 1" in free_slots(host, [Interface(name="ICM 10 Port 1")], "icm")


# --------------------------------------------------------------- controller
def test_nodes_are_seated_in_free_bays_under_their_enclosure():
    controller, enclosure = _controller_with_enclosure()
    host = find_template(SUPERBLADE)
    node_t = nodes_for(host)[0]
    assert controller.free_bays(enclosure.id) == list(host.node_bays)

    first = controller.add_node(enclosure.id, node_t, "Bay 1")
    fifth = controller.add_node(enclosure.id, node_t, "Bay 5")
    assert (first.enclosure_id, first.enclosure_bay) == (enclosure.id, "Bay 1")
    assert first.device_type is DeviceType.SERVER and first.device_model == node_t.model
    assert first.y > enclosure.y and fifth.y > first.y  # second row
    assert controller.free_bays(enclosure.id)[:2] == ["Bay 2", "Bay 3"]
    assert controller.plan.nodes_in(enclosure.id) == [first, fifth]

    # A bay the template doesn't list still gets a place (after the others).
    odd = controller.add_node(enclosure.id, node_t, "Bay 99")
    assert odd.enclosure_bay == "Bay 99"

    controller.undo()
    assert controller.plan.nodes_in(enclosure.id) == [first, fifth]
    with pytest.raises(ValueError):
        controller.add_node("missing", node_t, "Bay 1")


def test_free_bays_needs_a_catalog_enclosure():
    controller = AppController(repository=MagicMock())
    bare = controller.add_device("enc1", DeviceType.ENCLOSURE, 0, 0)
    assert controller.free_bays(bare.id) == []
    assert controller.free_bays("missing") == []


def test_deleting_an_enclosure_unseats_its_nodes_until_undo():
    controller, enclosure = _controller_with_enclosure()
    node = controller.add_node(enclosure.id, nodes_for(find_template(SUPERBLADE))[0], "Bay 3")
    controller.delete_device(enclosure.id)
    assert controller.plan.get_device(node.id) is node
    assert (node.enclosure_id, node.enclosure_bay) == (None, "")
    controller.undo()
    assert (node.enclosure_id, node.enclosure_bay) == (enclosure.id, "Bay 3")


# ---------------------------------------------------------------- validation
def _messages(plan: NetworkPlan) -> list[tuple[Severity, str]]:
    return [(i.severity, i.message) for i in validate(plan) if " of '" in i.message]


def test_validate_checks_bays_and_fit():
    controller, enclosure = _controller_with_enclosure()
    node_t = nodes_for(find_template(SUPERBLADE))[0]
    a = controller.add_node(enclosure.id, node_t, "Bay 1")
    assert _messages(controller.plan) == []

    b = controller.add_node(enclosure.id, node_t, "Bay 1")
    c = controller.add_node(enclosure.id, node_t, "Bay 42")
    lenovo_node = nodes_for(find_template(D3))[0]
    d = controller.add_node(enclosure.id, lenovo_node, "Bay 2")
    found = _messages(controller.plan)
    shared = f"'{b.name}' in Bay 1 of 'enc1' shares the bay with '{a.name}'"
    assert (Severity.ERROR, shared) in found
    assert any(s is Severity.ERROR and c.name in m and "no such bay" in m for s, m in found)
    assert any(s is Severity.WARNING and d.name in m and "isn't listed" in m for s, m in found)

    # An enclosure without a template: only shared bays can be checked.
    bare = controller.add_device("box", DeviceType.ENCLOSURE, 500, 0)
    for n in range(2):
        controller.plan.add_device(Device(name=f"n{n}", device_type=DeviceType.SERVER,
                                          enclosure_id=bare.id))
    shared = [m for s, m in _messages(controller.plan) if "'box'" in m]
    assert shared == ["'n1' in no bay of 'box' shares the bay with 'n0'"]


# --------------------------------------------------------------------- cards
def test_cards_say_where_a_node_sits_and_how_full_an_enclosure_is(tmp_path):
    from netplanner.export.pdf_exporter import export_pdf
    from netplanner.export.png_exporter import export_png

    controller, enclosure = _controller_with_enclosure()
    node = controller.add_node(enclosure.id, nodes_for(find_template(SUPERBLADE))[0], "Bay 2")
    plan = controller.plan
    assert nodecard.build_card(enclosure, plan=plan).enclosure_line == "Nodes: 1/10 bays"
    assert nodecard.build_card(enclosure).enclosure_line == "Nodes: 0/10 bays"
    assert nodecard.build_card(node, plan=plan).enclosure_line == "Bay 2 of enc1"
    assert nodecard.build_card(node).enclosure_line == "In Bay 2"
    plain = Device(name="x", device_type=DeviceType.SERVER)
    assert nodecard.build_card(plain, plan=plan).enclosure_line == ""
    with_line = nodecard.build_card(node, plan=plan)
    node.enclosure_id = None
    assert with_line.height - nodecard.build_card(node).height == nodecard.ENCLOSURE_H
    node.enclosure_id = enclosure.id

    # Without a template an enclosure counts its nodes, and says nothing when empty.
    bare = Device(name="box", device_type=DeviceType.ENCLOSURE)
    plan.add_device(bare)
    assert nodecard.build_card(bare, plan=plan).enclosure_line == ""
    lost = Device(name="lost", device_type=DeviceType.SERVER, enclosure_id=bare.id)
    plan.add_device(lost)
    assert nodecard.build_card(bare, plan=plan).enclosure_line == "Nodes: 1"
    assert nodecard.build_card(lost, plan=plan).enclosure_line == "a bay of box"
    gone = Device(name="gone", device_type=DeviceType.SERVER, enclosure_id="nowhere",
                  enclosure_bay="Bay 1")
    assert nodecard.build_card(gone, plan=plan).enclosure_line == "In Bay 1"

    export_png(plan, tmp_path / "e.png")
    export_pdf(plan, tmp_path / "e.pdf")
    assert (tmp_path / "e.pdf").read_bytes().startswith(b"%PDF")


def test_seating_survives_the_database_and_a_project_file(tmp_path):
    from netplanner.persistence.project_file import load_project, save_project
    from netplanner.persistence.repository import PlanRepository, _device_from_dict

    controller, enclosure = _controller_with_enclosure()
    controller.add_node(enclosure.id, nodes_for(find_template(SUPERBLADE))[0], "Bay 4")
    plan = controller.plan
    repo = PlanRepository(db_path=tmp_path / "e.db")
    repo.save(plan)
    save_project(plan, tmp_path / "e.json")
    for restored in (repo.load(plan.id), load_project(tmp_path / "e.json")):
        enc = next(d for d in restored.devices if d.device_type is DeviceType.ENCLOSURE)
        (node,) = restored.nodes_in(enc.id)
        assert node.enclosure_bay == "Bay 4"
    legacy = _device_from_dict({"name": "old", "device_type": "server"})
    assert (legacy.enclosure_id, legacy.enclosure_bay) == (None, "")


# ----------------------------------------------------------------------- GUI
@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    existing = QApplication.instance()
    yield existing or QApplication([])


def _item(controller, device):
    from netplanner.gui.canvas import NetworkCanvas

    canvas = NetworkCanvas(controller)
    canvas.refresh()
    return canvas, canvas._scene._device_items[device.id]


def test_the_context_menu_seats_a_node(app):
    from PyQt6.QtWidgets import QMenu

    from tests.test_coverage_canvas import FakeSceneEvent, pick_action

    controller, enclosure = _controller_with_enclosure()
    canvas, item = _item(controller, enclosure)
    picks = "netplanner.gui.template_picker.NodePickerDialog"
    with patch.object(QMenu, "exec", lambda self, *a: pick_action(self, "Add node…")), \
            patch(f"{picks}.exec", return_value=1), \
            patch(f"{picks}.selection", return_value=(
                nodes_for(find_template(SUPERBLADE))[0], "Bay 7")):
        item.contextMenuEvent(FakeSceneEvent())
    (node,) = controller.plan.nodes_in(enclosure.id)
    assert node.enclosure_bay == "Bay 7"

    with patch(f"{picks}.exec", return_value=0):  # cancelled
        item.add_node()
    assert len(controller.plan.nodes_in(enclosure.id)) == 1

    # Both cards paint their blade line.
    from PyQt6.QtGui import QImage, QPainter

    image = QImage(800, 600, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    canvas._scene.render(painter)
    painter.end()

    # An item not (yet) in a scene still seats the node.
    from netplanner.gui.canvas import DeviceItem

    loose = DeviceItem(enclosure, controller)
    with patch(f"{picks}.exec", return_value=1), \
            patch(f"{picks}.selection", return_value=(
                nodes_for(find_template(SUPERBLADE))[0], "Bay 8")):
        loose.add_node()
    assert len(controller.plan.nodes_in(enclosure.id)) == 2
    canvas.deleteLater()


@pytest.mark.parametrize("case", ["no template", "no nodes", "full"])
def test_add_node_explains_why_it_cannot(app, case):
    controller, enclosure = _controller_with_enclosure()
    if case == "no template":
        enclosure.device_model = "Homemade frame"
    canvas, item = _item(controller, enclosure)
    if case == "full":
        node_t = nodes_for(find_template(SUPERBLADE))[0]
        for bay in find_template(SUPERBLADE).node_bays:
            controller.add_node(enclosure.id, node_t, bay)
    no_nodes = (
        patch("netplanner.gui.canvas.nodes_for", return_value=[])
        if case == "no nodes" else nullcontext()
    )
    with no_nodes, patch("netplanner.gui.canvas.PlainMessageBox.information") as told:
        item.add_node()
    reason = told.call_args.args[2]
    assert {"no template": "placed from a template", "no nodes": "No compute nodes",
            "full": "All 10 bays"}[case] in reason
    canvas.deleteLater()


def test_the_node_picker_offers_bays_and_models(app):
    from netplanner.gui.template_picker import NodePickerDialog

    nodes = nodes_for(find_template(D3))
    picker = NodePickerDialog(nodes, ["Node 2", "Node 3"])
    assert picker.selection() is None
    assert not picker._ok_button().isEnabled()
    picker.nodes.setCurrentRow(1)
    assert picker._ok_button().isEnabled()
    assert picker.selection() == (nodes[1], "Node 2")
    picker.nodes.setCurrentItem(None)
    assert not picker._ok_button().isEnabled()
    picker.deleteLater()
