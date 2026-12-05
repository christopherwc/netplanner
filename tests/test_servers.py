"""Enterprise server templates: chassis capacity, parts, the Hardware tab."""

from __future__ import annotations

import os
import re
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netplanner.app.controller import AppController
from netplanner.domain.catalog import find_template, load_catalog, part_pools
from netplanner.domain.catalog.hardware import (
    Part,
    ServerHardware,
    ServerOptions,
    capacity_left,
    capacity_room,
    compatibility_warnings,
    fits_chassis,
    free_hw_slots,
    is_nvme,
)
from netplanner.domain.entities import (
    Component,
    Device,
    DeviceType,
    hardware_summary,
    sized_model,
)
from netplanner.domain.model import NetworkPlan

SR630 = "Lenovo/ThinkSystem SR630 V4 (10x 2.5in)"


def _drive(text: str, form: str = "2.5in") -> Part:
    """The SR630 V4's first drive of `form` whose description has `text`;
    drives are vendor part numbers, so they're found by description."""
    host = find_template(SR630)
    return next(p for p in host.options.parts
                if p.kind == "drive" and p.form == form and text in p.detail)


def _part(model_prefix: str, kind: str | None = None) -> Part:
    host = find_template(SR630)
    return next(
        p for p in host.options.parts
        if p.model.startswith(model_prefix) and (kind is None or p.kind == kind)
    )


# ------------------------------------------------------------------ data
def test_servers_declare_their_chassis_and_resolve_their_options():
    servers = [t for t in load_catalog() if t.hardware is not None]
    assert servers
    for t in servers:
        assert t.device_type is DeviceType.SERVER
        assert t.options is not None and t.options.parts
        # A blade node takes its enclosure's height; a tower without a rack kit has none.
        assert t.rack_units or t.fits or t.summary.startswith("Tower"), t.model
        # Blade nodes may be managed through their enclosure instead.
        assert t.fits or any(p.role == "management" for p in t.ports), "no BMC port"
        hw = t.hardware
        assert hw.cpu and hw.dimm and (hw.bays or t.fits)  # a diskless blade
        for part in t.options.parts:
            if part.kind == "drive":
                assert part.form and part.capacity_gb
    # A family's layouts differ (a direct-attach NVMe chassis has no RAID
    # slot; the Hardware tab only offers a part where a slot is free), but
    # every positional part must fit some model of its family.
    families: dict[str, set[str]] = {}
    for t in servers:
        families.setdefault(t.family, set()).update(s.kind for s in t.hardware.slots)
    for t in servers:
        for part in t.options.parts:
            if part.slot_kinds:
                assert set(part.slot_kinds) & families[t.family], (t.family, part.model)


def test_part_pools_have_well_formed_cpus_and_dimms():
    pools = part_pools()
    cpus = pools["xeon6-6500p-6700p-6700e"]
    assert {c["model"] for c in cpus} >= {"Xeon 6 6737P", "Xeon 6 6787P", "Xeon 6 6766E"}
    assert all(c["cores"] > 0 for c in cpus)
    assert [m["capacity_gb"] for m in pools["ddr5-6400-rdimm"]] == [16, 32, 48, 64, 96, 128, 256]


def test_hardware_parsing_and_summary():
    hw = ServerHardware.parse({
        "cpu": 1, "dimm": 8, "bays": [{"form": "3.5in", "count": 4}],
        "slots": [{"id": "Slot 1", "kind": "pcie"}],
    })
    assert hw.summary() == "1 socket, 8 DIMM slots, 4x 3.5in bays, 1 PCIe"
    assert ServerHardware.parse({}).summary() == ""
    assert find_template(SR630).hardware.summary() == (
        "2 sockets, 32 DIMM slots, 10x 2.5in bays, 3 PCIe, OCP 3.0"
    )


def test_parts_become_components_and_nics_bring_ports():
    nic = _part("Broadcom 57504 10/25GbE SFP28 4-Port OCP")
    assert nic.label.startswith("Broadcom 57504") and "4x 25G" in nic.label
    component, ports = nic.to_component(slot="OCP 1")
    assert [p.name for p in ports] == [f"OCP 1 Port {n}" for n in range(1, 5)]
    assert {p.max_speed_mbps for p in ports} == {25000}
    assert component.interface_ids == [p.id for p in ports]
    assert (component.kind, component.slot) == ("nic", "OCP 1")

    cpu = _part("Xeon 6 6737P")
    component, ports = cpu.to_component(quantity=2)
    assert ports == [] and (component.cores, component.quantity) == (32, 2)
    assert Part.parse({"kind": "psu", "model": "PSU"}).label == "PSU"
    assert ServerOptions.parse({"pools": [], "parts": []}, {}).parts == ()


def test_capacity_and_slots_are_counted():
    hw = find_template(SR630).hardware
    fitted = [
        _part("Xeon 6 6737P").to_component(2)[0],
        _part("64 GB DDR5").to_component(16)[0],
        _drive("NVMe").to_component(6)[0],
        _part("ThinkSystem 800W").to_component(2)[0],
        Component(kind="drive", model="stray", form="E1.S"),  # not a bay this chassis has
        _part("ThinkSystem RAID 940-8i").to_component(slot="Internal RAID")[0],
    ]
    left = capacity_left(hw, fitted)
    assert left == {"cpu": 0, "dimm": 16, "psu": 0, "bay:2.5in": 4}
    assert capacity_room(hw, fitted, _part("Xeon 6 6737P")) == 0
    assert capacity_room(hw, fitted, _drive("SATA")) == 4
    raid = _part("ThinkSystem RAID 940-8i")
    assert free_hw_slots(hw, fitted, raid.slot_kinds) == ["Slot 1", "Slot 2", "Slot 3"]


def test_the_card_line_sums_memory_and_lists_cpus_and_drives():
    components = [
        Component(kind="cpu", model="Xeon 6 6737P", quantity=2),
        Component(kind="memory", model="64 GB", quantity=24, capacity_gb=64),
        Component(kind="drive", model="NVMe SSD", quantity=8, capacity_gb=3840, form="2.5in"),
        Component(kind="drive", model="Boot SSD", quantity=1),
        Component(kind="memory", model="16 GB", quantity=2, capacity_gb=16),
        Component(kind="nic", model="NIC"),
    ]
    assert hardware_summary(components) == (
        "2x Xeon 6 6737P · 1.53 TB RAM · 8x 3.84 TB NVMe SSD · 1x Boot SSD"
    )
    assert hardware_summary([Component(kind="memory", model="m", quantity=4, capacity_gb=128)]) == (
        "512 GB RAM"
    )
    assert hardware_summary([]) == ""


# ------------------------------------------------------- model and files
def _server_with_parts() -> Device:
    host = find_template(SR630)
    device = Device(name="srv1", device_type=DeviceType.SERVER,
                    manufacturer="Lenovo", device_model=host.model,
                    interfaces=host.build_interfaces())
    device.components = [_part("Xeon 6 6737P").to_component(2)[0],
                         _part("64 GB DDR5").to_component(16)[0]]
    nic, ports = _part("Broadcom 57414 10/25GbE SFP28 2-Port OCP").to_component(slot="OCP 1")
    device.components.append(nic)
    device.interfaces += ports
    return device


def test_components_survive_the_database_and_a_project_file(tmp_path):
    from netplanner.persistence.project_file import load_project, save_project
    from netplanner.persistence.repository import PlanRepository, _device_from_dict

    plan = NetworkPlan("servers")
    plan.add_device(_server_with_parts())
    repo = PlanRepository(db_path=tmp_path / "s.db")
    repo.save(plan)
    save_project(plan, tmp_path / "s.json")
    for restored in (repo.load(plan.id), load_project(tmp_path / "s.json")):
        (device,) = restored.devices
        assert [(c.kind, c.model, c.quantity) for c in device.components] == [
            (c.kind, c.model, c.quantity) for c in plan.devices[0].components
        ]
        assert device.components[2].interface_ids == plan.devices[0].components[2].interface_ids
    legacy = _device_from_dict({"name": "old", "device_type": "server"})
    assert legacy.components == []


def test_components_are_one_undoable_edit():
    controller = AppController(repository=MagicMock())
    device = controller.add_device("srv1", DeviceType.SERVER, 0, 0)
    fitted = [Component(kind="cpu", model="Xeon 6 6737P", quantity=2)]
    args = (device.id, "", None, "", 1, device.status, device.interfaces)
    controller.edit_device_properties(*args, components=fitted)
    assert device.components == fitted
    controller.edit_device_properties(*args)  # components not given: unchanged
    assert device.components == fitted
    controller.undo()
    controller.undo()
    assert device.components == []


def test_cards_and_exports_show_the_hardware_line(tmp_path):
    from netplanner.export import nodecard
    from netplanner.export.pdf_exporter import export_pdf
    from netplanner.export.png_exporter import export_png

    device = _server_with_parts()
    card = nodecard.build_card(device)
    assert card.hardware_lines == ["2x Xeon 6 6737P · 1 TB RAM"]
    bare = nodecard.build_card(Device(name="b", device_type=DeviceType.SERVER,
                                      manufacturer=device.manufacturer,
                                      device_model=device.device_model,
                                      interfaces=device.interfaces))
    assert card.height - bare.height == nodecard.HARDWARE_H
    plan = NetworkPlan("p")
    plan.add_device(device)
    export_png(plan, tmp_path / "p.png")
    export_pdf(plan, tmp_path / "p.pdf")
    assert (tmp_path / "p.pdf").read_bytes().startswith(b"%PDF")


def test_a_long_hardware_line_wraps_inside_the_card():
    from netplanner.export import nodecard

    width = nodecard.HARDWARE_CHARS_PER_LINE
    # Breaks between items, never inside one that fits a line.
    lines = nodecard._wrap_hardware("2x Xeon 6 6737P · 1 TB RAM · 6x 3.84 TB NVMe SSD")
    assert lines == ["2x Xeon 6 6737P · 1 TB RAM", "6x 3.84 TB NVMe SSD"]
    # An item wider than a line is elided on its own line.
    long_item = "2x " + "X" * 60
    assert nodecard._wrap_hardware(long_item) == [long_item[: width - 1] + "…"]
    # Past the cap, the last line says there is more.
    many = " · ".join(f"{n}x 3.84 TB NVMe SSD" for n in range(1, 9))
    lines = nodecard._wrap_hardware(many)
    assert len(lines) == nodecard.HARDWARE_MAX_LINES
    assert lines[-1].endswith("…")
    assert all(len(line) <= width for line in lines)
    assert nodecard._wrap_hardware("") == []

    device = _server_with_parts()
    device.components.append(
        Component(kind="drive", model="NVMe SSD", quantity=6, capacity_gb=3840, form="2.5in")
    )
    card = nodecard.build_card(device)
    assert len(card.hardware_lines) == 2
    bare = nodecard.build_card(Device(name="b", device_type=DeviceType.SERVER,
                                      manufacturer=device.manufacturer,
                                      device_model=device.device_model,
                                      interfaces=device.interfaces))
    assert card.height - bare.height == 2 * nodecard.HARDWARE_H


# ------------------------------------------------------------------ compatibility advice
def _cpu(model: str, tdp: int | None = 270, channels: int | None = 8) -> Part:
    return Part(kind="cpu", model=model, cores=32, tdp_w=tdp, memory_channels=channels)


def _fitted(*rows: tuple[Part, int]) -> list[Component]:
    return [part.to_component(qty)[0] for part, qty in rows]


DIMM = Part(kind="memory", model="64 GB DDR5", capacity_gb=64)


def test_matching_parts_in_a_balanced_server_draw_no_advice():
    hw = ServerHardware(cpu=2, dimm=32, psu=2, max_cpu_tdp_w=350)
    cpu = _cpu("A")
    opts = ServerOptions((cpu, DIMM))
    assert compatibility_warnings(hw, opts, _fitted((cpu, 2), (DIMM, 16))) == []
    assert compatibility_warnings(hw, opts, []) == []


def test_mixed_cpus_dimms_and_psus_are_flagged():
    hw = ServerHardware(cpu=2, dimm=32, psu=2)
    a, b = _cpu("A"), _cpu("B")
    dimm2 = Part(kind="memory", model="32 GB DDR5", capacity_gb=32)
    psu1, psu2 = Part(kind="psu", model="800W"), Part(kind="psu", model="1100W")
    warnings = compatibility_warnings(
        hw, ServerOptions((a, b, DIMM, dimm2)),
        _fitted((a, 1), (b, 1), (DIMM, 8), (dimm2, 8), (psu1, 1), (psu2, 1)),
    )
    assert any("processors differ" in w for w in warnings)
    assert any("DIMMs differ" in w for w in warnings)
    assert any("power supplies differ" in w for w in warnings)


def test_a_cpu_hotter_than_the_chassis_cools_is_flagged():
    hot, unknown = _cpu("Hot", tdp=350), _cpu("Unknown", tdp=None)
    opts = ServerOptions((hot, unknown))
    capped = ServerHardware(cpu=1, dimm=16, max_cpu_tdp_w=270)
    assert compatibility_warnings(capped, opts, _fitted((hot, 1))) == [
        "Hot is 350 W; this configuration cools at most 270 W"
    ]
    # No stated TDP, no stated limit, or a part not in the options: not checked.
    assert compatibility_warnings(capped, opts, _fitted((unknown, 1))) == []
    assert compatibility_warnings(ServerHardware(cpu=1, dimm=16), opts, _fitted((hot, 1))) == []
    assert compatibility_warnings(capped, None, _fitted((hot, 1))) == []


def test_memory_needs_its_processors():
    hw = ServerHardware(cpu=2, dimm=32)
    cpu = _cpu("A")
    opts = ServerOptions((cpu, DIMM))
    assert compatibility_warnings(hw, opts, _fitted((DIMM, 8))) == [
        "memory is fitted but no processor; DIMMs need a CPU to work"
    ]
    assert compatibility_warnings(hw, opts, _fitted((cpu, 1), (DIMM, 24)))[0] == (
        "24 DIMMs but only 16 slots work with 1 CPU fitted"
    )
    # A chassis that states no sockets has nothing to share out.
    assert compatibility_warnings(ServerHardware(dimm=8), opts, _fitted((cpu, 1), (DIMM, 8))) == []


def test_dimm_population_rules():
    hw = ServerHardware(cpu=2, dimm=32, dimm_mts_1dpc=6400, dimm_mts_2dpc=5200)
    cpu = _cpu("A")
    opts = ServerOptions((cpu, DIMM))
    assert compatibility_warnings(hw, opts, _fitted((cpu, 2), (DIMM, 9))) == [
        "9 DIMMs don't divide evenly over 2 processors"
    ]
    assert compatibility_warnings(hw, opts, _fitted((cpu, 2), (DIMM, 12))) == [
        "6 DIMMs per CPU over 8 memory channels is unbalanced; fit 8 or 16 per CPU "
        "for full bandwidth"
    ]
    assert compatibility_warnings(hw, opts, _fitted((cpu, 2), (DIMM, 32))) == [
        "two DIMMs per channel: memory runs slower than with one (5200 MT/s instead of 6400)"
    ]
    # Without stated speeds the 2DPC note carries no figures.
    plain = ServerHardware(cpu=2, dimm=32)
    assert compatibility_warnings(plain, opts, _fitted((cpu, 2), (DIMM, 32))) == [
        "two DIMMs per channel: memory runs slower than with one"
    ]
    # A CPU without a stated channel count, or not in the options: no channel rules.
    bare = _cpu("Bare", channels=None)
    assert compatibility_warnings(
        hw, ServerOptions((bare, DIMM)), _fitted((bare, 2), (DIMM, 12))
    ) == []
    assert compatibility_warnings(hw, None, _fitted((cpu, 2), (DIMM, 12))) == []


def test_catalog_cpus_carry_tdp_and_channels():
    for name, channels in (("xeon6-6500p-6700p-6700e", 8), ("xeon6-6500p-6700p", 8),
                           ("xeon-scalable-4-5gen", 8),
                           ("epyc-9005", 12)):
        for row in part_pools()[name]:
            part = Part.parse(row)
            assert part.tdp_w and part.detail.endswith(f"{part.tdp_w} W")
            assert part.memory_channels == channels
    single = {r["model"] for rows in part_pools().values() for r in rows if r.get("single_socket")}
    assert {"Xeon Gold 5433N", "EPYC 9655P"} <= single


def test_mrdimms_run_at_one_dimm_per_channel_only():
    hw = ServerHardware(cpu=2, dimm=32, dimm_mts_1dpc=6400, dimm_mts_2dpc=5200)
    cpu = _cpu("A")
    mr = Part(kind="memory", model="64 GB DDR5-8800 MRDIMM", capacity_gb=64, mrdimm=True)
    opts = ServerOptions((cpu, mr))
    assert compatibility_warnings(hw, opts, _fitted((cpu, 2), (mr, 16))) == []
    assert compatibility_warnings(hw, opts, _fitted((cpu, 2), (mr, 32))) == [
        "MRDIMMs run at one DIMM per channel only; fit at most 8 per CPU"
    ]
    assert part_pools()["mrdimm-8800"] and all(
        Part.parse(r).mrdimm for r in part_pools()["mrdimm-8800"]
    )


def test_a_single_socket_cpu_in_two_sockets_is_flagged():
    hw = ServerHardware(cpu=2, dimm=24)
    one_s = Part(kind="cpu", model="EPYC 9655P", tdp_w=400, single_socket=True)
    opts = ServerOptions((one_s,))
    assert compatibility_warnings(hw, opts, _fitted((one_s, 2))) == [
        "EPYC 9655P is a 1-socket-only processor; fit just one"
    ]
    assert compatibility_warnings(hw, opts, _fitted((one_s, 1))) == []


def test_validate_reports_server_hardware_advice():
    from netplanner.app.validation import Severity, validate

    device = _server_with_parts()  # 2x Xeon 6 6737P, 16 DIMMs: balanced
    unknown = Device(name="custom", device_type=DeviceType.SERVER, device_model="DIY box",
                     components=_fitted((_cpu("A"), 1), (DIMM, 3)))
    switch = Device(name="sw", device_model="C9300-48P", manufacturer="Cisco",
                    components=[Component(kind="psu", model="PWR-C1-715WAC")])
    plan = NetworkPlan("p")
    for d in (device, unknown, switch):
        plan.add_device(d)
    assert not [i for i in validate(plan) if i.message.startswith("Server ")]

    device.components.append(_part("Xeon 6 6503P").to_component(1)[0])
    advice = [i for i in validate(plan) if i.message.startswith("Server ")]
    assert advice and all(i.severity is Severity.WARNING for i in advice)
    assert advice[0].device_id == device.id
    assert "processors differ" in advice[0].message


# ------------------------------------------------------------------ GUI
@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    existing = QApplication.instance()
    yield existing or QApplication([])


def test_the_canvas_paints_a_server_card(app):
    from PyQt6.QtGui import QImage, QPainter

    from netplanner.gui.canvas import NetworkCanvas

    controller = AppController(repository=MagicMock())
    controller.plan.add_device(_server_with_parts())
    canvas = NetworkCanvas(controller)
    canvas.refresh()
    image = QImage(800, 600, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    canvas.scene().render(painter)
    painter.end()
    canvas.deleteLater()


def _dialog(device):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    return DevicePropertiesDialog(device)


def test_only_servers_get_a_hardware_tab(app):
    from PyQt6.QtWidgets import QTabWidget

    switch = Device(name="sw", device_type=DeviceType.SWITCH,
                    components=[Component(kind="psu", model="kept")])
    dialog = _dialog(switch)
    tabs = dialog.findChild(QTabWidget)
    assert "Hardware" not in [tabs.tabText(i) for i in range(tabs.count())]
    assert [c.model for c in dialog.result_components()] == ["kept"]


def test_components_need_a_catalog_server(app):
    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _dialog(Device(name="srv", device_type=DeviceType.SERVER))
    assert "Nothing fitted yet." in dialog._hardware.totals.text()
    with patch.object(PlainMessageBox, "information") as info:
        dialog._hardware.add_btn.click()
    assert "isn't a catalog server" in info.call_args.args[2]


def test_adding_and_removing_parts_in_the_dialog(app):
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.hardware_tab import ComponentPickerDialog
    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _dialog(Device(name="srv", device_type=DeviceType.SERVER))
    dialog.apply_template(find_template(SR630))
    assert "sockets 0/2" in dialog._hardware.totals.text()

    with patch.object(ComponentPickerDialog, "exec", return_value=0):
        dialog._hardware.add_btn.click()  # cancelled
    assert dialog.result_components() == []

    cpu = _part("Xeon 6 6737P")
    with patch.object(ComponentPickerDialog, "exec", return_value=1), patch.object(
        ComponentPickerDialog, "selection", return_value=(cpu, 2, "")
    ):
        dialog._hardware.add_btn.click()
    nic = _part("Broadcom 57414 10/25GbE SFP28 2-Port OCP")
    before = len(dialog.result_interfaces())
    dialog.add_component(nic, 1, "OCP 2")
    assert [i.name for i in dialog.result_interfaces()[before:]] == ["OCP 2 Port 1", "OCP 2 Port 2"]
    assert "sockets 2/2" in dialog._hardware.totals.text()

    table = dialog._hardware.table
    table.selectRow(1)  # the NIC: keep its ports
    with patch.object(PlainMessageBox, "question", return_value=QMessageBox.StandardButton.No):
        dialog._hardware.remove_btn.click()
    assert len(dialog.result_interfaces()) == before + 2

    dialog.add_component(nic, 1, "OCP 2")
    table.selectRow(1)  # and this time take its ports with it
    with patch.object(PlainMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        dialog._hardware.remove_btn.click()
    assert len(dialog.result_interfaces()) == before + 2  # only the first card's ports remain

    table.selectRow(0)  # a CPU has no ports: no question asked
    with patch.object(PlainMessageBox, "question") as ask:
        dialog._hardware.remove_btn.click()
    ask.assert_not_called()
    assert dialog.result_components() == []


def test_removing_a_card_names_its_cabled_ports(app):
    """#211: the question about a NIC's ports says which have a cable."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _dialog(Device(name="srv", device_type=DeviceType.SERVER))
    dialog.apply_template(find_template(SR630))
    before = len(dialog.result_interfaces())
    dialog.add_component(_part("Broadcom 57414 10/25GbE SFP28 2-Port OCP"), 1, "OCP 2")
    ports = dialog.result_interfaces()[before:]
    dialog._linked_ports.add(ports[1].id)  # Port 2 is cabled
    assert dialog._interfaces._linked_ports is dialog._linked_ports  # one set

    dialog._hardware.table.selectRow(0)
    with patch.object(PlainMessageBox, "question",
                      return_value=QMessageBox.StandardButton.No) as ask:
        dialog._hardware.remove_btn.click()
    text = ask.call_args.args[2]
    assert text.startswith("OCP 2 Port 2 has a cable plugged in.")
    assert "OCP 2 Port 1" not in text
    assert "Remove the card and also the 2 network ports it added?" in text
    assert ask.call_args.kwargs["defaultButton"] == QMessageBox.StandardButton.No
    assert len(dialog.result_interfaces()) == before + 2  # No keeps the ports


def test_removing_cards_counts_and_names_the_ports_still_there(app):
    """Two cards, both ports cabled, one port already removed by hand:
    the question counts the ports left and names them in table order."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _dialog(Device(name="srv", device_type=DeviceType.SERVER))
    dialog.apply_template(find_template(SR630))
    before = len(dialog.result_interfaces())
    nic = _part("Broadcom 57414 10/25GbE SFP28 2-Port OCP")
    dialog.add_component(nic, 1, "OCP 1")
    dialog.add_component(nic, 1, "OCP 2")
    ports = dialog.result_interfaces()[before:]
    dialog._linked_ports.update({ports[1].id, ports[3].id})
    dialog._interfaces.remove_interfaces({ports[0].id})  # removed by hand

    dialog._hardware.table.selectAll()
    with patch.object(PlainMessageBox, "question",
                      return_value=QMessageBox.StandardButton.Yes) as ask:
        dialog._hardware.remove_btn.click()
    text = ask.call_args.args[2]
    assert text.startswith("OCP 1 Port 2, OCP 2 Port 2 have cables plugged in.")
    assert "Remove the cards and also the 3 network ports they added?" in text
    assert len(dialog.result_interfaces()) == before  # Yes takes them all


def test_removing_a_card_whose_ports_are_gone_asks_nothing(app):
    """With none of a card's ports left there's nothing to ask, and a lone
    uncabled port is counted in the singular with Yes as the default."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _dialog(Device(name="srv", device_type=DeviceType.SERVER))
    dialog.apply_template(find_template(SR630))
    before = len(dialog.result_interfaces())
    dialog.add_component(_part("Broadcom 57414 10/25GbE SFP28 2-Port OCP"), 1, "OCP 2")
    ports = dialog.result_interfaces()[before:]
    dialog._interfaces.remove_interfaces({ports[0].id})

    dialog._hardware.table.selectRow(0)
    with patch.object(PlainMessageBox, "question",
                      return_value=QMessageBox.StandardButton.No) as ask:
        dialog._hardware.remove_btn.click()
    assert ask.call_args.args[2] == (
        "Remove the card and also the 1 network port it added?\n\n"
        "Yes removes both, No keeps the ports, Cancel removes nothing."
    )
    assert ask.call_args.kwargs["defaultButton"] == QMessageBox.StandardButton.NoButton

    dialog.add_component(_part("Broadcom 57414 10/25GbE SFP28 2-Port OCP"), 1, "OCP 1")
    added = dialog.result_interfaces()[-2:]
    dialog._interfaces.remove_interfaces({p.id for p in added})
    dialog._hardware.table.selectRow(0)
    with patch.object(PlainMessageBox, "question") as ask:
        dialog._hardware.remove_btn.click()
    ask.assert_not_called()


def test_the_part_picker_follows_capacity_and_slots(app):
    from netplanner.gui.hardware_tab import ComponentPickerDialog

    host = find_template(SR630)
    fitted = [_part("Xeon 6 6737P").to_component(1)[0]]
    picker = ComponentPickerDialog(list(host.options.parts), host.hardware, fitted)
    assert picker.selection() is None and not picker._ok_button().isEnabled()

    def select(prefix):
        for i in range(picker.parts.count()):
            if picker.parts.item(i).data(0x0100).model.startswith(prefix):
                picker.parts.setCurrentRow(i)
                return

    select("Xeon 6 6787P")
    assert picker.quantity.value() == 1 and picker.room.text() == "1 free"  # one socket left
    assert picker.selection()[1:] == (1, "")
    select("ThinkSystem RAID 940-8i")
    assert [picker.slot.itemText(i) for i in range(picker.slot.count())] == [
        "Slot 1", "Slot 2", "Slot 3", "Internal RAID",
    ]
    assert picker.selection()[2] == "Slot 1"
    select(_drive("NVMe").model)
    assert picker.quantity.maximum() == 10

    picker.kind.setCurrentIndex(picker.kind.findData("gpu"))
    shown = [picker.parts.item(i) for i in range(picker.parts.count())
             if not picker.parts.item(i).isHidden()]
    assert {i.data(0x0100).kind for i in shown} == {"gpu"}
    picker.parts.setCurrentRow(-1)
    assert picker.room.text() == "" and not picker._ok_button().isEnabled()


def test_a_full_chassis_offers_nothing(app):
    from netplanner.gui.hardware_tab import ComponentPickerDialog

    host = find_template(SR630)
    fitted = [_part("Xeon 6 6737P").to_component(2)[0],
              *[_part(m).to_component(slot=s)[0] for m, s in [
                  ("ThinkSystem RAID 940-8i", "Slot 1"), ("ThinkSystem RAID 940-8i", "Slot 2"),
                  ("ThinkSystem RAID 940-8i", "Slot 3"),
                  ("ThinkSystem RAID 940-8i", "Internal RAID"),
              ]]]
    picker = ComponentPickerDialog(list(host.options.parts), host.hardware, fitted)
    for i in range(picker.parts.count()):
        part = picker.parts.item(i).data(0x0100)
        if part.model == "Xeon 6 6787P":
            picker.parts.setCurrentRow(i)
            assert picker.room.text() == "No room left for this part."
        if part.model.startswith("ThinkSystem RAID 5350"):
            picker.parts.setCurrentRow(i)
            assert picker.room.text() == "No free slot for this part."
    assert not picker._ok_button().isEnabled()


def test_totals_skip_psus_on_a_chassis_without_them(app):
    from netplanner.gui.hardware_tab import HardwareTab

    tab = HardwareTab([])
    tab.set_hardware(ServerHardware.parse({"cpu": 1, "dimm": 4}))
    assert "PSUs" not in tab.totals.text() and "sockets 0/1" in tab.totals.text()


def test_totals_name_drives_in_no_bay(app):
    """#105: a drive with no form, or one whose form the chassis has no bay
    for, is counted against no bay; the Used line says how many there are."""
    from netplanner.gui.hardware_tab import HardwareTab

    hw = ServerHardware.parse({"cpu": 1, "dimm": 4, "bays": [{"form": "2.5in", "count": 10}]})
    placed = Component(kind="drive", model="NVMe SSD", quantity=2, form="2.5in")
    tab = HardwareTab([placed])
    tab.set_hardware(hw)
    assert "2.5in bays 2/10" in tab.totals.text() and "no bay" not in tab.totals.text()
    bare = Component(kind="drive", model="NVMe SSD", quantity=40, form="")
    lff = Component(kind="drive", model="SAS HDD", quantity=1, form="3.5in")
    tab.load([placed, bare])
    assert "2.5in bays 2/10, 40 drives in no bay" in tab.totals.text()
    tab.load([placed, lff])
    assert "1 drive in no bay" in tab.totals.text()
    # A padded form, from an edited plan, still counts against its bay.
    padded = Component(kind="drive", model="NVMe SSD", quantity=3, form=" 2.5in ")
    tab.load([placed, padded])
    assert "2.5in bays 5/10" in tab.totals.text() and "no bay" not in tab.totals.text()


def test_the_kind_filter_lists_only_kinds_on_offer(app):
    from netplanner.gui.hardware_tab import ComponentPickerDialog

    host = find_template(SR630)
    picker = ComponentPickerDialog([_part("Xeon 6 6737P")], host.hardware, [])
    assert [picker.kind.itemText(i) for i in range(picker.kind.count())] == [
        "All kinds", "Processor",
    ]


def test_lenovo_drives_are_part_numbers_from_the_product_guides():
    """#64: each Lenovo server offers the drives its Lenovo Press product
    guide lists, by part number, rather than generic size tiers. The one
    exception is a bay form the guide lists no drive for (SR630 V4 E3.S 2T)."""
    lenovo_pn = re.compile(r"^[0-9][A-Z0-9]{9}$")
    for t in load_catalog():
        if t.manufacturer != "Lenovo" or t.options is None:
            continue
        drives = [p for p in t.options.parts if p.kind == "drive"]
        assert drives, t.model
        generic = {p.form for p in drives if not lenovo_pn.match(p.model)}
        assert generic <= {"E3.S 2T"}, (t.model, generic)
    # Rows as printed in LP2127 (SR650 V4) and LP1803 (ST250 V3).
    sr650 = {p.model: p for p in find_template(
        "Lenovo/ThinkSystem SR650 V4 (8x 2.5in)").options.parts if p.kind == "drive"}
    assert (sr650["4XB7B07612"].capacity_gb, sr650["4XB7B07612"].form) == (800, "2.5in")
    assert sr650["4XB7B07612"].detail == "2.5in VA Mixed Use SAS 24Gb HS SSD"
    assert (sr650["4XB7B15478"].capacity_gb, sr650["4XB7B15478"].form) == (32000, "3.5in")
    assert sr650["4XB7B07612"].label == (
        "800 GB 4XB7B07612 — 2.5in VA Mixed Use SAS 24Gb HS SSD")
    # The SD535 V3 guide's tables have no Top Choice column; their SED and
    # quantity columns mustn't leak into the description.
    sd535 = [p for p in find_template("Lenovo/ThinkSystem SD535 V3 (Standard Air Cooled)")
             .options.parts if p.kind == "drive"]
    assert sd535 and not any(re.search(r"\b(Support|No) \d", p.detail) for p in sd535)
    # LP1892: "supports up to four M.2 form-factor SATA or NVMe drives".
    sd_hw = find_template("Lenovo/ThinkSystem SD535 V3 (Standard Air Cooled)").hardware
    assert dict(sd_hw.bays)["M.2"] == 4


def test_hpe_drives_are_part_numbers_from_the_quickspecs():
    """#64: each HPE server offers the drives its QuickSpecs lists, by HPE
    part number, rather than generic size tiers."""
    hpe_pn = re.compile(r"^[0-9A-Z]{6}-[0-9A-Z]{3}$")
    for t in load_catalog():
        if t.manufacturer != "HPE" or t.options is None:
            continue
        drives = [p for p in t.options.parts if p.kind == "drive"]
        assert drives and all(hpe_pn.match(p.model) for p in drives), t.model
        # Descriptions are one QuickSpecs row each, never page text.
        assert all(len(p.detail) < 120 and p.detail.endswith(("SSD", "HDD"))
                   for p in drives), t.model
    # Rows as printed in the DL380 Gen12 (a00073551enw) and DL325 Gen12
    # (a50009232enw) QuickSpecs.
    dl380 = {p.model: p for p in find_template(
        "HPE/ProLiant Compute DL380 Gen12 (8 SFF)").options.parts if p.kind == "drive"}
    hdd = dl380["P28618-B21"]
    assert (hdd.capacity_gb, hdd.form) == (2400, "2.5in")
    assert hdd.detail == (
        "SAS 12G Mission Critical 10K SFF BC 3yr Wty 512e FIPS 140-2 TAA-compliant HDD")
    dl325 = {p.model: p for p in find_template(
        "HPE/ProLiant Compute DL325 Gen12 (8 SFF)").options.parts if p.kind == "drive"}
    assert (dl325["P40497-B21"].capacity_gb, dl325["P40497-B21"].detail) == (
        480, "SATA 6G Read Intensive SFF BC Multi Vendor SSD")
    # Rows the QuickSpecs print wrapped, each a shape a first transcription
    # lost: "SSD" alone on the line after the part number (P86746-B21), a
    # part number on a line of its own (P88539-B21), one space before the
    # part number (P61019-B21), and EC1 EDSFF with no "E3.S" (P79623-B21).
    dl360_all = {p.model: p for p in find_template(
        "HPE/ProLiant Compute DL360 Gen12 (20 EDSFF)").options.parts if p.kind == "drive"}
    ml350 = {p.model: p for p in find_template(
        "HPE/ProLiant Compute ML350 Gen12 (8 SFF)").options.parts if p.kind == "drive"}
    assert (dl360_all["P86746-B21"].capacity_gb, dl360_all["P86746-B21"].detail) == (
        61440, "NVMe Gen5 Mainstream Performance Very Read Optimized E3.S EC1"
        " Self-encrypting 6600 SSD")
    assert (dl360_all["P79623-B21"].form, dl360_all["P79623-B21"].capacity_gb) == (
        "E3.S 1T", 61440)
    assert ml350["P88539-B21"].detail.endswith("Self-encrypting CD9P SSD")
    assert (ml350["P61019-B21"].capacity_gb, ml350["P61019-B21"].form) == (1920, "2.5in")
    # The DL360 Gen12 4LFF CTO server's SKU sits in a thermal table the
    # drive-row pattern also matches; it isn't a drive.
    dl360 = find_template("HPE/ProLiant Compute DL360 Gen12 (4 LFF)")
    assert "P72174-B21" not in {p.model for p in dl360.options.parts}
    assert any(p.form == "3.5in" for p in dl360.options.parts if p.kind == "drive")


def test_st250_simple_swap_bays_take_simple_swap_drives_only():
    """LP1803 lists simple-swap and hot-swap drives apart, and a simple-swap
    layout of 6x 3.5in SATA + 2x 3.5in NVMe bays."""
    hs = find_template("Lenovo/ThinkSystem ST250 V3 (8x 3.5in HS)")
    mixed = find_template("Lenovo/ThinkSystem ST250 V3 (6x 3.5in SS + 2x NVMe)")
    assert dict(mixed.hardware.bays) == {"3.5in SS": 6, "3.5in SS NVMe": 2, "M.2": 2}
    def drives_for(t, prefix):
        return {p.model for p in t.options.parts if p.kind == "drive"
                and fits_chassis(t.hardware, p) and p.form.startswith(prefix)}

    # LP1803 Tables 33 and 34 list exactly one simple-swap SATA SSD and one
    # simple-swap NVMe SSD; the simple-swap bays take those and nothing else.
    assert drives_for(mixed, "3.5in") == {"4XB7A17111", "4XB7B01875"}
    assert drives_for(hs, "3.5in SS") == set()
    assert "4XB7A17111" not in drives_for(hs, "3.5in") and drives_for(hs, "3.5in")


def test_a_drive_that_fits_no_bay_is_flagged():
    """A drive whose form no bay has isn't counted, so it is called out: a
    plan saved before the ST250 V3's simple-swap bays got their own form
    holds such drives."""
    ss = find_template("Lenovo/ThinkSystem ST250 V3 (4x 3.5in SS)")
    old = Component(kind="drive", model="SATA SSD", quantity=4, capacity_gb=960, form="3.5in")
    warnings = compatibility_warnings(ss.hardware, ss.options, [old])
    assert "SATA SSD is a 3.5in drive; this chassis has no 3.5in bay" in warnings
    fits = Component(kind="drive", model="4XB7A17111", quantity=1, form="3.5in SS")
    assert not compatibility_warnings(ss.hardware, ss.options, [fits])


def test_nvme_only_bays_take_nvme_drives_only():
    """#103: a direct-connect NVMe backplane has no SAS/SATA lanes. The
    layouts whose summary says so offer only NVMe drives for those bays,
    and Validate flags anything else fitted there."""
    flagged = {t.manufacturer + "/" + t.model for t in load_catalog()
               if t.hardware and t.hardware.nvme_only}
    assert flagged == {"HPE/Synergy 480 Gen12 (4 SFF NVMe)",
                       "HPE/Synergy 480 Gen11 (4 SFF NVMe)",
                       "Dell/PowerEdge T560 (8x 3.5in + 8x 2.5in NVMe)"}
    for key in flagged:
        t = find_template(key)
        offered = [p for p in t.options.parts
                   if p.kind == "drive" and fits_chassis(t.hardware, p)]
        nvme_forms = [p for p in offered if p.form in t.hardware.nvme_only]
        assert nvme_forms and all("NVMe" in f"{p.model} {p.detail}".split()
                                  for p in nvme_forms), key
    # The family offers SAS/SATA SFF drives, which these bays turn away.
    syn_family = find_template("HPE/Synergy 480 Gen12 (4 SFF NVMe)")
    sas_parts = [p for p in syn_family.options.parts
                 if p.kind == "drive" and p.form == "2.5in" and not is_nvme(p.model, p.detail)]
    assert sas_parts and not any(fits_chassis(syn_family.hardware, p) for p in sas_parts)
    assert syn_family.hardware.summary().count("4x 2.5in NVMe-only bays") == 1
    # The T560's 3.5in bays still take SAS/SATA.
    t560 = find_template("Dell/PowerEdge T560 (8x 3.5in + 8x 2.5in NVMe)")
    assert any(p.form == "3.5in" and "NVMe" not in p.model
               for p in t560.options.parts if fits_chassis(t560.hardware, p))
    # A SAS drive fitted to an NVMe-only bay, from an edited plan, is flagged.
    syn = find_template("HPE/Synergy 480 Gen12 (4 SFF NVMe)")
    sas = Component(kind="drive", model="P28618-B21", form="2.5in",
                    detail="SAS 12G Mission Critical 10K SFF BC 3yr Wty 512e FIPS 140-2"
                    " TAA-compliant HDD")
    nvme = Component(kind="drive", model="NVMe SSD", form="2.5in")
    assert compatibility_warnings(syn.hardware, syn.options, [sas, nvme]) == [
        "P28618-B21 isn't an NVMe drive; this chassis's 2.5in bays take NVMe only"]
    # Elsewhere a SAS SFF drive is fine.
    tri = find_template("HPE/Synergy 480 Gen12 (4 SFF OCP)")
    assert not compatibility_warnings(tri.hardware, tri.options, [sas])


def test_is_nvme_reads_any_spelling():
    assert is_nvme("NVMe SSD", "")
    assert is_nvme("P12345-B21", "U.2 NVME SSD")
    assert is_nvme("X", "Gen4 NVMe, U.3") and is_nvme("X", "SAS/NVMe") and is_nvme("X", "(nvme)")
    assert not is_nvme("SAS SSD", "2.5in SAS 12Gb HS SSD")
    assert not is_nvme("X", "NVMeX controller")


def test_no_template_repeats_a_bay_form():
    """Bays are counted, and marked NVMe-only, per form, so two bay groups
    of one form would merge (#103)."""
    for t in load_catalog():
        if t.hardware:
            forms = [f for f, _ in t.hardware.bays]
            assert len(forms) == len(set(forms)), t.model


def test_nvme_only_must_be_literally_true():
    hw = ServerHardware.parse({"bays": [{"form": "2.5in", "count": 4, "nvme_only": False},
                                        {"form": "E1.S", "count": 2, "nvme_only": True}]})
    assert hw.nvme_only == frozenset({"E1.S"})
    # Text that reads as false is refused rather than guessed at (#103).
    with pytest.raises(ValueError, match=r"bay '2\.5in': bay field 'nvme_only' is not true"):
        ServerHardware.parse({"bays": [{"form": "2.5in", "count": 4, "nvme_only": "false"}]})


def test_a_drive_with_no_form_is_flagged():
    """#101: a drive with an empty form is counted against no bay, so a
    plan could hold 40 of them in a 10-bay server silently."""
    sr630 = find_template("Lenovo/ThinkSystem SR630 V4 (10x 2.5in)")
    bare = Component(kind="drive", model="NVMe SSD", quantity=40, capacity_gb=960, form="")
    assert compatibility_warnings(sr630.hardware, sr630.options, [bare]) == [
        "NVMe SSD has no drive form, so it isn't counted against the 2.5in bays;"
        " remove it and add the drive from the catalog"]
    # Two bay forms are both named; a form of only spaces is no form.
    mixed = find_template("Lenovo/ThinkSystem ST250 V3 (6x 3.5in SS + 2x NVMe)")
    spaces = Component(kind="drive", model="NVMe SSD", form="  ")
    assert compatibility_warnings(mixed.hardware, mixed.options, [spaces]) == [
        "NVMe SSD has no drive form, so it isn't counted against the 3.5in SS or"
        " 3.5in SS NVMe or M.2 bays; remove it and add the drive from the catalog"]
    # A drive-less node takes no drive, with a form or without.
    driveless = find_template("HPE/Synergy 480 Gen12 (drive-less)")
    sized = Component(kind="drive", model="NVMe SSD", form="2.5in")
    assert compatibility_warnings(driveless.hardware, driveless.options, [bare, sized]) == [
        "NVMe SSD is a drive; this chassis has no drive bays"] * 2


def test_a_vendor_drive_reads_by_type_on_the_card():
    """A drive modelled by part number shows its interface, medium and
    endurance (or an HDD's speed) on the card, from its description; a
    generic catalog drive keeps its model."""
    vendor = Component(kind="drive", model="4XB7B07612", quantity=6, capacity_gb=800,
                       detail="2.5in VA Mixed Use SAS 24Gb HS SSD")
    hdd = Component(kind="drive", model="7XB7A00027", quantity=2, capacity_gb=1200,
                    detail="2.5in 10K SAS 12Gb Hot Swap 512n HDD")
    generic = Component(kind="drive", model="NVMe SSD", quantity=1, capacity_gb=960,
                        detail="2.5in NVMe SSD")
    assert hardware_summary([vendor, hdd, generic]) == (
        "6x 800 GB SAS SSD MU · 2x 1.2 TB SAS HDD 10K · 1x 960 GB NVMe SSD")
    # Same size and type, told apart by SED.
    sed = Component(kind="drive", model="4XB7B09973", capacity_gb=960,
                    detail="2.5in VA Mixed Use SATA 6Gb HS SSD SED")
    plain = Component(kind="drive", model="4XB7A93092", capacity_gb=960,
                      detail="2.5in PM897a Mixed Use SATA 6Gb HS SSD")
    assert hardware_summary([sed, plain]) == "1x 960 GB SATA SSD MU SED · 1x 960 GB SATA SSD MU"
    # HDDs keep SED and FIPS too.
    hdd_sed = Component(kind="drive", model="7XB7A00031", capacity_gb=600,
                        detail="2.5in 10K SAS 12Gb Hot Swap 512n HDD SED")
    hdd_fips = Component(kind="drive", model="4XB7A13114", capacity_gb=8000,
                         detail="3.5in 7.2K SAS 12Gb Hot Swap 512e HDD FIPS")
    assert hardware_summary([hdd_sed, hdd_fips]) == (
        "1x 600 GB SAS HDD 10K SED · 1x 8 TB SAS HDD 7.2K FIPS")
    # HPE spells SED out.
    hpe = Component(kind="drive", model="P72385-B21", capacity_gb=7680,
                    detail="NVMe Gen5 Mainstream Performance Very Read Optimized E3.S EC1"
                    " Self-encrypting 6600 SSD")
    assert hardware_summary([hpe]) == "1x 7.68 TB NVMe SSD VRO SED"
    # A part number whose description names no interface keeps the number.
    bare = Component(kind="drive", model="P12345-B21", capacity_gb=480, detail="Boot device")
    assert hardware_summary([bare]) == "1x 480 GB P12345-B21"
    # An interface with no medium after it isn't a drive type either.
    cabled = Component(kind="drive", model="P12345-B21", capacity_gb=480, detail="SAS backplane")
    assert hardware_summary([cabled]) == "1x 480 GB P12345-B21"


def test_drives_are_listed_by_size():
    drive = Part(kind="drive", model="NVMe SSD", detail="2.5in NVMe SSD", capacity_gb=3840)
    assert drive.label == "3.84 TB NVMe SSD — 2.5in NVMe SSD"
    assert Part(kind="drive", model="SSD", capacity_gb=960).label == "960 GB SSD"
    assert Part(kind="drive", model="SSD").label == "SSD"  # no size known
    # Memory models already name their size; it isn't said twice.
    assert sized_model("memory", "64 GB DDR5-6400 RDIMM", 64) == "64 GB DDR5-6400 RDIMM"
    # Every server's picker tells its drives apart.
    for t in load_catalog():
        if t.options is None:
            continue
        drives = [p for p in t.options.parts if p.kind == "drive"]
        distinct = {(p.model, p.detail, p.capacity_gb, p.form) for p in drives}
        assert len({p.label for p in drives}) == len(distinct), t.model
        # The label adds the size, so a model naming it would say it twice.
        for p in drives:
            assert not re.search(r"\d+(\.\d+)? ?[GT]B\b", p.model), p.model


def test_the_hardware_table_shows_drive_sizes(app):
    from netplanner.gui.hardware_tab import HardwareTab

    tab = HardwareTab([
        Part(kind="drive", model="NVMe SSD", capacity_gb=960).to_component(2)[0],
        Part(kind="drive", model="NVMe SSD", capacity_gb=7680).to_component(1)[0],
    ])
    assert [tab.table.item(r, 2).text() for r in range(tab.table.rowCount())] == [
        "960 GB NVMe SSD", "7.68 TB NVMe SSD",
    ]


def test_parts_a_layout_cannot_take_are_not_offered():
    from netplanner.domain.catalog.hardware import HwSlot, fits_chassis

    hw = ServerHardware(cpu=2, dimm=32, bays=(("E3.S 1T", 8),),
                        slots=(HwSlot("Slot 1", "pcie"), HwSlot("OCP", "ocp")))
    assert not fits_chassis(hw, Part(kind="controller", model="RAID", slot_kinds=("controller",)))
    assert fits_chassis(hw, Part(kind="nic", model="NIC", slot_kinds=("ocp",)))
    assert not fits_chassis(hw, Part(kind="drive", model="SSD", form="2.5in", capacity_gb=960))
    assert fits_chassis(hw, Part(kind="drive", model="SSD", form="E3.S 1T", capacity_gb=960))
    assert fits_chassis(hw, Part(kind="cpu", model="CPU"))
    # Every catalog server still offers something of each capacity kind.
    for t in load_catalog():
        if t.hardware is not None:
            offered = [p for p in t.options.parts if fits_chassis(t.hardware, p)]
            wanted = {"cpu", "memory"} | ({"drive"} if t.hardware.bays else set())
            assert wanted <= {p.kind for p in offered}, t.model


def test_cancelling_a_card_removal_keeps_the_card_and_its_ports(app):
    """#230: the port question comes before anything is removed, and
    Cancel, or closing the box, keeps the card as well as its ports."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _dialog(Device(name="srv", device_type=DeviceType.SERVER))
    dialog.apply_template(find_template(SR630))
    before = len(dialog.result_interfaces())
    dialog.add_component(_part("Broadcom 57414 10/25GbE SFP28 2-Port OCP"), 1, "OCP 2")

    dialog._hardware.table.selectRow(0)
    with patch.object(PlainMessageBox, "question",
                      return_value=QMessageBox.StandardButton.Cancel) as ask:
        dialog._hardware.remove_btn.click()
        assert ask.call_args.kwargs["buttons"] & QMessageBox.StandardButton.Cancel
    assert len(dialog.result_components()) == 1
    assert len(dialog.result_interfaces()) == before + 2
    assert "Cancel removes nothing." in ask.call_args.args[2]

    def still_fitted(*_args, **_kwargs):
        assert len(dialog._hardware.components()) == 1
        return QMessageBox.StandardButton.Yes

    with patch.object(PlainMessageBox, "question", side_effect=still_fitted):
        dialog._hardware.remove_btn.click()
    assert dialog.result_components() == []
    assert len(dialog.result_interfaces()) == before


@pytest.mark.parametrize("answer, components_left, ports_left", [
    ("Cancel", 2, 2),  # nothing removed
    ("No", 0, 2),  # card and CPU go, ports stay
    ("Yes", 0, 0),  # card, CPU and ports go
])
def test_card_removal_with_another_part_selected(app, answer, components_left, ports_left):
    """A card and a CPU removed together: Cancel removes neither, and the
    rows removed are the ones asked about, even if the selection moves
    while the question is open."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _dialog(Device(name="srv", device_type=DeviceType.SERVER))
    dialog.apply_template(find_template(SR630))
    before = len(dialog.result_interfaces())
    dialog.add_component(_part("Xeon 6 6737P"), 1, "")
    dialog.add_component(_part("Broadcom 57414 10/25GbE SFP28 2-Port OCP"), 1, "OCP 2")
    dialog._hardware.table.selectAll()

    def reply(*_args, **_kwargs):
        dialog._hardware.table.clearSelection()  # the selection moves meanwhile
        return getattr(QMessageBox.StandardButton, answer)

    with patch.object(PlainMessageBox, "question", side_effect=reply):
        dialog._hardware.remove_btn.click()
    assert len(dialog.result_components()) == components_left
    assert len(dialog.result_interfaces()) == before + ports_left
