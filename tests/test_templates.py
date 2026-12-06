"""Vendor equipment templates: the catalog's data, placing a model, and
applying one to a device that already exists."""

from __future__ import annotations

import os
import re
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netplanner.app.controller import AppController
from netplanner.domain.catalog import (
    ROLES,
    DeviceTemplate,
    _expand,
    find_template,
    load_catalog,
    merge_template_interfaces,
)
from netplanner.domain.config_interfaces import interface_match_key
from netplanner.domain.entities import (
    DeviceType,
    Interface,
    LinkType,
)

NETWORK_VENDORS = {"Cisco", "Meraki", "MikroTik"}
RADIO_VENDORS = {"Ubiquiti", "Siklu", "Aviat"}
SERVER_VENDORS = {"Dell", "HPE", "Lenovo", "Supermicro", "IEIT Systems"}
MANUFACTURERS = NETWORK_VENDORS | RADIO_VENDORS | SERVER_VENDORS
SPEEDS = {100, 1000, 2500, 5000, 10000, 25000, 40000, 50000, 100000, 200000, 400000}


# ------------------------------------------------------------- the data
@pytest.mark.parametrize("template", load_catalog(), ids=lambda t: t.key)
def test_every_template_is_well_formed(template: DeviceTemplate):
    """Also the guard against transcription slips in the JSON."""
    assert template.manufacturer in MANUFACTURERS
    assert isinstance(template.device_type, DeviceType)
    assert template.summary
    assert template.source.startswith("https://")
    date.fromisoformat(template.checked)

    names = [p.name for p in template.ports]
    assert len(names) == len(set(names)), "duplicate port names"
    # An enclosure may have no ports of its own, nor a blade before its
    # mezzanine cards: they bring the ports.
    if template.device_type is not DeviceType.ENCLOSURE and not template.fits:
        assert any(p.role != "console" for p in template.ports), "no network port"
    for port in template.ports:
        assert port.role in ROLES
        if port.role == "console":
            assert port.speed is None
        else:
            assert port.speed is None or port.speed in SPEEDS, port


RADIO_TYPES = {DeviceType.DISH_RADIO, DeviceType.AP_RADIO}


@pytest.mark.parametrize(
    "template",
    [t for t in load_catalog() if t.device_type in RADIO_TYPES],
    ids=lambda t: t.key,
)
def test_every_radio_has_an_air_side_and_a_wired_side(template: DeviceTemplate):
    """A radio template is only useful on a diagram if it can be cabled
    to the network and linked over the air: at least one wired port
    with a rate, and at least one radio interface, which has none."""
    network = [p for p in template.ports if p.role != "console"]
    assert any(p.speed is None for p in network), "no radio interface"
    assert any(p.speed is not None for p in network), "no wired port"


def test_every_radio_vendor_ships_radios():
    radios = {t.manufacturer for t in load_catalog() if t.device_type in RADIO_TYPES}
    assert RADIO_VENDORS | {"MikroTik"} <= radios


def test_models_are_unique_within_a_vendor_and_every_vendor_ships():
    keys = [t.key for t in load_catalog()]
    assert len(keys) == len(set(keys))
    assert {t.manufacturer for t in load_catalog()} == MANUFACTURERS


def test_a_counted_port_group_must_number_its_ports():
    assert [p.name for p in _expand({"name": "ether{n}", "count": 3, "start": 2})] == [
        "ether2", "ether3", "ether4",
    ]
    with pytest.raises(ValueError, match=r"port group 'LAN': a count of 2 needs \{n\}"):
        _expand({"name": "LAN", "count": 2})


def test_consoles_become_terminals_and_network_ports_keep_their_rate():
    template = find_template("Cisco/C9200L-48P-4X")
    assert template is not None and template.label == "Cisco C9200L-48P-4X"
    ports = {i.name: i for i in template.build_interfaces()}
    assert len(ports) == 48 + 4 + 1 + 2
    assert ports["GigabitEthernet1/0/48"].max_speed_mbps == 1000
    assert ports["TenGigabitEthernet1/1/4"].max_speed_mbps == 10000
    assert not ports["GigabitEthernet0/0"].terminal  # management: a network port
    console = ports["Console (RJ-45)"]
    assert console.terminal and console.max_speed_mbps is None
    assert find_template("Nobody/none") is None


def test_template_port_names_match_how_a_running_config_names_them():
    """Configs -> Sync matches by this key, so a template's ports pick up
    a real config's addressing without being renamed."""
    for template_name, config_name in [
        ("GigabitEthernet1/0/1", "Gi1/0/1"),
        ("TenGigabitEthernet1/1/1", "Te1/1/1"),
        ("TwoGigabitEthernet1/0/1", "Tw1/0/1"),
        ("FiveGigabitEthernet1/0/1", "Fi1/0/1"),
        ("TwentyFiveGigE1/1/1", "Twe1/1/1"),
        ("FiftyGigabitEthernet1/0/1", "Fif1/0/1"),
        ("FiftyGigE1/0/1", "Fif1/0/1"),
        ("HundredGigE1/1/1", "Hu1/1/1"),
        ("FourHundredGigE1/0/29", "Fou1/0/29"),
        ("sfp-sfpplus1", "SFP-SFPPLUS1"),
    ]:
        assert interface_match_key(template_name) == interface_match_key(config_name)
    assert interface_match_key("Tw1/0/1") != interface_match_key("Twe1/0/1")
    assert interface_match_key("Fi1/0/1") != interface_match_key("Fif1/0/1")


def test_merging_keeps_same_named_ports_and_their_cables():
    template = find_template("Cisco/C9200L-24T-4G")
    assert template is not None
    uplink = Interface(name="Gig1/0/1", ip_address="10.0.0.2/24", access_vlan=20)
    stray = Interface(name="Gig0/9")
    console_as_port = Interface(name="Console (RJ-45)")  # same name, but not a terminal
    merged = merge_template_interfaces([uplink, stray, console_as_port], template)

    by_name = {i.name: i for i in merged}
    kept = by_name["GigabitEthernet1/0/1"]
    assert kept.id == uplink.id
    assert (kept.ip_address, kept.access_vlan) == ("10.0.0.2/24", 20)
    assert stray.id not in {i.id for i in merged}
    assert by_name["Console (RJ-45)"].id != console_as_port.id
    assert len(merged) == len(template.ports)

    # Re-applying keeps a console's id too (and its serial cable).
    console = by_name["Console (RJ-45)"]
    again = {i.name: i for i in merge_template_interfaces(merged, template)}
    assert again["Console (RJ-45)"].id == console.id and again["Console (RJ-45)"].terminal


def test_two_template_ports_with_one_match_key_take_one_old_id():
    """The old port goes to the first; the second gets an id of its own,
    so the merged list never holds one id twice (#185)."""
    old = Interface(name="Gig1/0/1", ip_address="10.0.0.2/24")
    template = MagicMock()
    template.build_interfaces.return_value = [
        Interface(name="GigabitEthernet1/0/1"), Interface(name="Gi1/0/1")]
    first, second = merge_template_interfaces([old], template)
    assert first.id == old.id and first.ip_address == "10.0.0.2/24"
    assert second.id != old.id and second.ip_address is None


def test_two_old_ports_on_one_key_go_to_two_template_ports_on_it():
    """Both old ports keep their ids, so a cable in either stays put. A
    lone template port still takes the last of them, as it always did."""
    cabled = Interface(name="Gi1/0/1")
    other = Interface(name="GigabitEthernet1/0/1")
    template = MagicMock()
    template.build_interfaces.return_value = [
        Interface(name="GigabitEthernet1/0/1"), Interface(name="Gi1/0/1")]
    first, second = merge_template_interfaces([cabled, other], template)
    assert (first.id, second.id) == (other.id, cabled.id)
    template.build_interfaces.return_value = [Interface(name="Gig1/0/1")]
    (only,) = merge_template_interfaces([cabled, other], template)
    assert only.id == other.id


def test_no_template_has_two_ports_with_one_match_key():
    """Template re-apply matches old ports by key, so two ports sharing
    one would leave the second without its old port (#185)."""
    from collections import Counter

    for template in load_catalog():
        keys = Counter(interface_match_key(i.name) for i in template.build_interfaces())
        assert [k for k, n in keys.items() if n > 1] == [], template.key


# ------------------------------------------------------------ the model
@pytest.fixture()
def controller():
    return AppController(repository=MagicMock())


def test_placing_a_template_fills_the_device_and_undoes(controller):
    template = find_template("MikroTik/RB5009UG+S+IN")
    assert template is not None
    device = controller.add_device_from_template(template, 10, 20)
    assert (device.name, device.device_type) == ("rtr1", DeviceType.ROUTER)
    assert (device.manufacturer, device.device_model) == ("MikroTik", "RB5009UG+S+IN")
    assert device.notes == template.summary
    assert [i.name for i in device.interfaces][:2] == ["ether1", "ether2"]
    assert device.interfaces[0].max_speed_mbps == 2500

    from netplanner.export.nodecard import build_card

    assert build_card(device).device_model == "MikroTik RB5009UG+S+IN"
    controller.undo()
    assert controller.plan.devices == []


def test_manufacturer_is_an_undoable_property_edit(controller):
    device = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    args = (device.id, "C9200L-24T-4G", None, "", 1, device.status, device.interfaces)
    controller.edit_device_properties(*args, manufacturer="Cisco")
    assert device.manufacturer == "Cisco"
    controller.edit_device_properties(*args)  # not given: unchanged
    assert device.manufacturer == "Cisco"
    controller.undo()
    controller.undo()
    assert device.manufacturer == ""


def test_linked_interface_ids_lists_only_cabled_ports(controller):
    a = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    b = controller.add_device("rtr1", DeviceType.ROUTER, 300, 0)
    controller.add_link(a.id, b.id, LinkType.ETHERNET,
                        a_interface_id=a.interfaces[2].id, b_interface_id=b.interfaces[0].id)
    assert controller.plan.linked_interface_ids(a) == {a.interfaces[2].id}


# ---------------------------------------------------------------- the GUI
@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    existing = QApplication.instance()
    yield existing or QApplication([])


def _model_item(dialog, model: str):
    from PyQt6.QtWidgets import QTreeWidgetItemIterator

    it = QTreeWidgetItemIterator(dialog.tree)
    while it.value() is not None:
        if it.value().text(0) == model:
            return it.value()
        it += 1
    raise LookupError(model)


def _visible_models(dialog) -> list[str]:
    from PyQt6.QtWidgets import QTreeWidgetItemIterator

    names = []
    it = QTreeWidgetItemIterator(dialog.tree)
    while it.value() is not None:
        item = it.value()
        if item.childCount() == 0 and not item.isHidden():
            names.append(item.text(0))
        it += 1
    return names


def test_picker_lists_filters_and_selects(app):
    from netplanner.gui.template_picker import TemplatePickerDialog

    dialog = TemplatePickerDialog()
    assert len(_visible_models(dialog)) == len(load_catalog())
    assert dialog.selected_template() is None
    assert not dialog._ok_button().isEnabled()

    dialog.search.setText("48pl")
    assert sorted(_visible_models(dialog)) == ["C9200-48PL", "C9200L-48PL-4G", "C9200L-48PL-4X"]
    dialog.search.setText("")
    dialog.manufacturer.setCurrentText("Meraki")
    assert all(find_template(f"Meraki/{m}") for m in _visible_models(dialog))

    family = _model_item(dialog, "MX Security & SD-WAN Appliances")
    dialog.tree.setCurrentItem(family)  # a family is not a choice
    assert not dialog._ok_button().isEnabled() and dialog.source.text() == ""
    dialog._on_double_clicked(family, 0)
    assert dialog.result() == 0

    item = _model_item(dialog, "MX68")
    dialog.tree.setCurrentItem(item)
    assert dialog._ok_button().isEnabled()
    assert f"checked {find_template('Meraki/MX68').checked}" in dialog.source.text()
    dialog._on_double_clicked(item, 0)
    assert dialog.result() == 1
    assert dialog.selected_template().key == "Meraki/MX68"


def test_picker_for_an_existing_device_offers_only_its_type(app):
    from netplanner.gui.template_picker import TemplatePickerDialog

    dialog = TemplatePickerDialog(DeviceType.FIREWALL)
    shown = set(_visible_models(dialog))
    assert shown
    assert {t.device_type for t in load_catalog() if t.model in shown} == {DeviceType.FIREWALL}


def test_palette_arms_the_chosen_template_or_returns_to_select(app):
    from netplanner.gui.palette import TEMPLATE_BUTTON_TEXT, EquipmentPalette
    from netplanner.gui.template_picker import TemplatePickerDialog

    palette = EquipmentPalette()
    emitted = []
    palette.tool_changed.connect(emitted.append)
    template = find_template("MikroTik/hEX (RB750Gr3)")
    with patch.object(TemplatePickerDialog, "exec", return_value=1), patch.object(
        TemplatePickerDialog, "selected_template", return_value=template
    ):
        palette._template_btn.click()
    assert emitted[-1] is template
    assert palette._template_btn.text().endswith("MikroTik hEX (RB750Gr3)")

    with patch.object(TemplatePickerDialog, "exec", return_value=0):
        palette._template_btn.click()
    assert emitted[-1] is None
    assert palette._template_btn.text() == TEMPLATE_BUTTON_TEXT
    palette.close()
    palette.deleteLater()


def test_clicking_the_canvas_places_the_armed_template(app, controller):
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtTest import QTest

    from netplanner.gui.canvas import NetworkCanvas

    canvas = NetworkCanvas(controller)
    canvas.resize(800, 600)
    canvas.show()
    canvas.set_tool(find_template("Meraki/MX75"))
    target = canvas.mapFromScene(QPointF(0, 0))
    QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=target)
    (device,) = controller.plan.devices
    assert (device.name, device.device_model) == ("fw1", "MX75")
    canvas.close()
    canvas.deleteLater()


def _dialog_for(controller, device):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    return DevicePropertiesDialog(
        device,
        controller.plan.peer_speeds_for(device),
        linked_ports=controller.plan.linked_interface_ids(device),
    )


def test_applying_a_template_in_properties(app, controller):
    from netplanner.gui.template_picker import TemplatePickerDialog

    switch = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    dialog = _dialog_for(controller, switch)
    template = find_template("Cisco/C9200L-24T-4X")
    with patch.object(TemplatePickerDialog, "exec", return_value=1), patch.object(
        TemplatePickerDialog, "selected_template", return_value=template
    ):
        dialog._general.apply_template_btn.click()  # nothing cabled: no prompt
    assert dialog.result_manufacturer() == "Cisco"
    assert dialog.result_device_model() == "C9200L-24T-4X"
    assert dialog.result_notes() == template.summary
    assert len(dialog.result_interfaces()) == len(template.ports)

    controller.edit_device_properties(
        switch.id, dialog.result_device_model(), None, dialog.result_notes(), 1,
        switch.status, dialog.result_interfaces(), manufacturer=dialog.result_manufacturer(),
    )
    assert switch.manufacturer == "Cisco"

    with patch.object(TemplatePickerDialog, "exec", return_value=0):
        dialog._general.apply_template_btn.click()  # cancelled: nothing changes
    assert dialog.result_device_model() == "C9200L-24T-4X"


def test_dropping_a_cabled_port_asks_first_and_keeps_written_notes(app, controller):
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    switch = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    router = controller.add_device("rtr1", DeviceType.ROUTER, 300, 0)
    # Gig0/1 (default naming) is gi0/1, which no C9200L port matches.
    controller.add_link(switch.id, router.id, LinkType.ETHERNET,
                        a_interface_id=switch.interfaces[0].id,
                        b_interface_id=router.interfaces[0].id)
    switch.notes = "IDF 2, rack 4"
    dialog = _dialog_for(controller, switch)
    template = find_template("Cisco/C9200L-48T-4G")
    before = [i.name for i in dialog.result_interfaces()]

    with patch.object(
        PlainMessageBox, "question", return_value=QMessageBox.StandardButton.No
    ) as ask:
        assert dialog.apply_template(template) is False
    assert "1 port that has a cable" in ask.call_args.args[2]
    assert [i.name for i in dialog.result_interfaces()] == before

    with patch.object(PlainMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        assert dialog.apply_template(template) is True
    assert dialog.result_device_model() == "C9200L-48T-4G"
    assert dialog.result_notes() == "IDF 2, rack 4"


def test_summary_text_reads_naturally_for_several_dropped_ports(app, controller):
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    switch = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    router = controller.add_device("rtr1", DeviceType.ROUTER, 300, 0)
    for n in range(2):
        controller.add_link(switch.id, router.id, LinkType.ETHERNET,
                            a_interface_id=switch.interfaces[n].id,
                            b_interface_id=router.interfaces[n].id)
    dialog = _dialog_for(controller, switch)
    with patch.object(
        PlainMessageBox, "question", return_value=QMessageBox.StandardButton.No
    ) as ask:
        dialog.apply_template(find_template("Cisco/C9200L-48T-4G"))
    assert re.search(r"2 ports that have a cable", ask.call_args.args[2])


def test_apply_template_is_off_for_types_without_templates(app, controller):
    reader = controller.add_device("rdr1", DeviceType.CARD_READER, 0, 0)
    reader_dialog = _dialog_for(controller, reader)  # keep: it owns the button
    button = reader_dialog._general.apply_template_btn
    assert not button.isEnabled()
    assert "No templates for Card Reader" in button.toolTip()
    switch = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    switch_dialog = _dialog_for(controller, switch)
    assert switch_dialog._general.apply_template_btn.isEnabled()


def test_end_of_sale_models_are_not_offered():
    """Each went end-of-sale on 2026-07-28 (EOL15648, EOL15650, EOL15719)."""
    gone = ["ISR1100-4G", "ISR1100-6G", "ISR1100-4GLTENA", "ISR1100-4GLTEGB",
            "ISR1100X-4G", "ISR1100X-6G", "C1101-4P", "C1101-4PLTEP",
            "C1109-2PLTEGB", "C1111X-8P"]
    assert not [m for m in gone if find_template(f"Cisco/{m}")]
    assert find_template("Cisco/C1121X-8P") is not None  # the named replacement


def test_catalyst_9500_management_and_edge_consoles():
    for t in load_catalog():
        if t.family == "Catalyst 9500":
            assert ("GigabitEthernet0/0", 1000, "management") in {
                (p.name, p.speed, p.role) for p in t.ports
            }
    edge = {p.name for p in find_template("Cisco/C8300-1N1S-6T").ports if p.role == "console"}
    assert edge == {"Console (RJ-45)", "Console (micro-USB)"}


def test_catalyst_9500_consoles_match_each_model():
    """The C9500 and C9500X state different second consoles."""
    def consoles(key):
        return {p.name for p in find_template(key).ports if p.role == "console"}

    assert consoles("Cisco/C9500X-28C8D") == {"Console (RJ-45)", "Console (USB-C)"}
    assert consoles("Cisco/C9500-32C") == {"Console (RJ-45)", "Console (USB mini-B)"}


# ------------------------------------------------------------ modules
def _module(model):
    from netplanner.domain.catalog import load_modules

    return next(m for m in load_modules() if m.model == model)


def test_every_module_fits_real_hosts_and_expands_cleanly():
    from netplanner.domain.catalog import load_modules

    modules = load_modules()
    assert modules
    for module in modules:
        assert module.fits, module.model
        assert module.source.startswith("https://")
        for host_model in module.fits:
            host = find_template(f"{module.manufacturer}/{host_model}")
            assert host is not None, (module.model, host_model)
            assert host.module_slots, (module.model, host_model)
        for port in module.ports:
            assert "{slot}" in port.name
            # Only a cellular PIM's port, or an interconnect link/stacking port
            # whose source gives only breakouts ("2x 100GbE"), has no rate.
            assert port.speed in SPEEDS or (module.kind in ("pim", "icm") and port.speed is None)
        names = [i.name for i in module.build_interfaces("1/1")]
        assert len(names) == len(set(names)) and all("{slot}" not in n for n in names)
        # In a host whose slot starts empty, a module's ports never
        # collide with the fixed ports (a bundle like C9500-16X-2Q ships
        # with its slot already filled, so it is not "empty").
        from netplanner.domain.catalog import free_slots

        for host_model in module.fits:
            host = find_template(f"{module.manufacturer}/{host_model}")
            if free_slots(host, host.build_interfaces()):
                fixed = {p.name for p in host.ports}
                assert not fixed & set(names), (module.model, host_model)


def test_module_ports_and_compatibility():
    from netplanner.domain.catalog import modules_for

    nm = _module("C9300-NM-8X")
    assert nm.label == "Cisco C9300-NM-8X"
    ports = nm.build_interfaces("1/1")
    assert [p.name for p in ports][:2] == ["TenGigabitEthernet1/1/1", "TenGigabitEthernet1/1/2"]
    assert {p.max_speed_mbps for p in ports} == {10000}
    on_9300x = {m.model for m in modules_for("Cisco", "C9300X-48HXN")}
    assert "C9300X-NM-4C" not in on_9300x and "C9300X-NM-8Y" in on_9300x
    assert "C9300-NM-8X" not in on_9300x
    assert modules_for("Cisco", "C9500-32C") == []


def test_a_slot_with_ports_in_it_is_taken():
    from netplanner.domain.catalog import free_slots

    host = find_template("Cisco/C9300-48P")
    fresh = host.build_interfaces()
    assert free_slots(host, fresh) == ["1/1"]  # console and mgmt names don't count
    fitted = fresh + _module("C9300-NM-2Q").build_interfaces("1/1")
    assert free_slots(host, fitted) == []
    # The C9500-16X-2Q ships with its 2x40G module already in the slot.
    bundled = find_template("Cisco/C9500-16X-2Q")
    assert free_slots(bundled, bundled.build_interfaces()) == []


def _props(controller, device_type, manufacturer="", model=""):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    device = controller.add_device("dev", device_type, 0, 0)
    device.manufacturer, device.device_model = manufacturer, model
    return DevicePropertiesDialog(device)


@pytest.mark.parametrize(
    ("dtype", "manufacturer", "model", "expect"),
    [
        (DeviceType.SWITCH, "", "", "isn't a catalog model"),
        (DeviceType.SWITCH, "Cisco", "C9300L-24T-4G", "No network modules are listed"),
        (DeviceType.SWITCH, "Cisco", "C9500-16X-2Q", "is in use"),
    ],
)
def test_add_module_explains_why_not(app, controller, dtype, manufacturer, model, expect):
    from netplanner.gui.qtutil import PlainMessageBox

    dialog = _props(controller, dtype, manufacturer, model)
    if model == "C9500-16X-2Q":
        dialog._interfaces.load_interfaces(find_template("Cisco/C9500-16X-2Q").build_interfaces())
    with patch.object(PlainMessageBox, "information") as info:
        dialog._interfaces.add_module_btn.click()
    assert expect in info.call_args.args[2]


def test_add_module_appends_the_modules_ports(app, controller):
    from netplanner.gui.template_picker import ModulePickerDialog

    dialog = _props(controller, DeviceType.SWITCH)
    dialog.apply_template(find_template("Cisco/C9300-48P"))  # model set in the same dialog
    before = len(dialog.result_interfaces())

    with patch.object(ModulePickerDialog, "exec", return_value=0):
        dialog._interfaces.add_module_btn.click()  # cancelled
    assert len(dialog.result_interfaces()) == before

    nm = _module("C9300-NM-8X")
    with patch.object(ModulePickerDialog, "exec", return_value=1), patch.object(
        ModulePickerDialog, "selection", return_value=(nm, "1/1")
    ):
        dialog._interfaces.add_module_btn.click()
    added = dialog.result_interfaces()[before:]
    assert [i.name for i in added] == [f"TenGigabitEthernet1/1/{n}" for n in range(1, 9)]
    assert all(i.max_speed_mbps == 10000 and not i.terminal for i in added)


def test_module_picker_lists_modules_and_slots(app):
    from netplanner.domain.catalog import modules_for
    from netplanner.gui.template_picker import ModulePickerDialog

    picker = ModulePickerDialog(modules_for("Cisco", "C9300-48P"), {"module": ["1/1"]})
    assert picker.selection() is None and not picker._ok_button().isEnabled()
    assert picker.slot.count() == 0  # slots follow the module picked
    assert picker.modules.count() == 4
    picker.modules.setCurrentRow(1)
    assert picker._ok_button().isEnabled()
    module, slot = picker.selection()
    assert (module.model, slot) == (picker.modules.item(1).data(0x0100).model, "1/1")
    picker.modules.itemDoubleClicked.emit(picker.modules.item(1))
    assert picker.result() == 1


# ------------------------------------------------------- slot kinds
def test_slot_kinds_parse_with_module_as_the_default():
    from netplanner.domain.catalog import Slot

    assert Slot.parse("3/0:supervisor") == Slot("3/0", "supervisor")
    assert Slot.parse("1/1") == Slot("1/1", "module")


def test_a_chassis_takes_supervisors_and_line_cards_in_their_own_slots():
    from netplanner.domain.catalog import free_slots

    chassis = find_template("Cisco/C9407R")
    ports = chassis.build_interfaces()
    assert [p.name for p in ports] == [
        "GigabitEthernet0/0", "Console (RJ-45)", "Console (USB mini-B)",
    ]
    assert free_slots(chassis, ports, "supervisor") == ["3/0", "4/0"]
    assert free_slots(chassis, ports, "linecard") == ["1/0", "2/0", "5/0", "6/0", "7/0"]

    sup = _module("C9400X-SUP-2").build_interfaces("3/0")
    assert [p.name for p in sup][3:5] == ["TwentyFiveGigE3/0/4", "HundredGigE3/0/5"]
    lc = _module("C9400-LC-48UX").build_interfaces("1/0")
    assert (lc[23].name, lc[23].max_speed_mbps) == ("GigabitEthernet1/0/24", 1000)
    assert (lc[24].name, lc[24].max_speed_mbps) == ("TenGigabitEthernet1/0/25", 10000)
    fitted = ports + sup + lc
    assert free_slots(chassis, fitted, "supervisor") == ["4/0"]
    assert free_slots(chassis, fitted, "linecard") == ["2/0", "5/0", "6/0", "7/0"]
    # The 1XL-Y's two 25G-capable uplinks keep their own type name.
    xly = [p.name for p in _module("C9400-SUP-1XL-Y").build_interfaces("5/0")]
    assert xly[0] == "TwentyFiveGigE5/0/1" and xly[1] == "TenGigabitEthernet5/0/2"


def test_firewall_modules_fill_nm2_then_nm3():
    from netplanner.domain.catalog import free_slots

    fw = find_template("Cisco/FPR4215")
    nm = _module("FPR4K-XNM-8X25G").build_interfaces("2")
    assert [p.name for p in nm][:2] == ["Ethernet2/1", "Ethernet2/2"]
    assert free_slots(fw, fw.build_interfaces() + nm) == ["3"]
    # 25G modules aren't recognized on the smaller 3100s.
    from netplanner.domain.catalog import modules_for

    assert "FPR3K-XNM-8X25G" not in {m.model for m in modules_for("Cisco", "FPR3105")}


def test_router_nims_and_pims_use_their_subslots():
    from netplanner.domain.catalog import free_slots, modules_for

    edge = find_template("Cisco/C8300-1N1S-6T")
    nim = _module("C-NIM-8T").build_interfaces("0/1")
    assert nim[0].name == "GigabitEthernet0/1/0"
    pim = _module("P-5GS6-GL").build_interfaces("0/2")
    assert [(p.name, p.max_speed_mbps) for p in pim] == [("Cellular0/2/0", None)]
    assert free_slots(edge, edge.build_interfaces() + nim, "nim") == []
    assert free_slots(edge, edge.build_interfaces() + nim, "pim") == ["0/2"]
    assert "C-NIM-4X" not in {m.model for m in modules_for("Cisco", "C8200-1N-4T")}


def test_c8300_switching_sm_uses_its_sm_slot():
    """#64: the C-SM-16P4M2X's ports, as the configuration guide's examples
    name them (Gi2/0/0-15, Tw2/0/16-19, Te2/0/20); 1RU models have SM slot
    1/0, 2RU models 1/0 and 2/0."""
    from netplanner.domain.catalog import free_slots, modules_for

    sm = _module("C-SM-16P4M2X")
    ports = sm.build_interfaces("1/0")
    pairs = [(p.name, p.max_speed_mbps) for p in ports]
    assert len(ports) == 22
    assert pairs[0] == ("GigabitEthernet1/0/0", 1000)
    assert pairs[15] == ("GigabitEthernet1/0/15", 1000)
    assert pairs[16:20] == [(f"TwoGigabitEthernet1/0/{n}", 2500) for n in range(16, 20)]
    assert [p.name for p in ports][-2:] == ["TenGigabitEthernet1/0/20", "TenGigabitEthernet1/0/21"]
    assert ports[-1].cage == "SFP+" and ports[-1].max_speed_mbps == 10000
    one_ru = find_template("Cisco/C8300-1N1S-6T")
    two_ru = find_template("Cisco/C8300-2N2S-4T2X")
    assert free_slots(one_ru, one_ru.build_interfaces(), "sm") == ["1/0"]
    assert free_slots(two_ru, two_ru.build_interfaces(), "sm") == ["1/0", "2/0"]
    assert free_slots(one_ru, one_ru.build_interfaces() + ports, "sm") == []
    # One service module per chassis: once 1/0 or 2/0 holds one, the other
    # isn't offered.
    assert free_slots(two_ru, two_ru.build_interfaces() + ports, "sm") == []
    in_two = sm.build_interfaces("2/0")
    assert free_slots(two_ru, two_ru.build_interfaces() + in_two, "sm") == []
    assert free_slots(two_ru, two_ru.build_interfaces() + in_two, "nim") == ["0/1", "0/2"]
    # The NIM and PIM slots are unchanged, and the 8200 takes no SM.
    assert free_slots(one_ru, one_ru.build_interfaces(), "nim") == ["0/1"]
    assert "C-SM-16P4M2X" not in {m.model for m in modules_for("Cisco", "C8200-1N-4T")}


def test_c8300_2ru_has_two_nim_slots_and_its_pim_after_them():
    """#109: the 2RU models have 2 NIM slots and a PIM (data sheet). Their
    subslots are inferred, left to right, as 0/1, 0/2 and 0/3; the 1RU
    models keep NIM 0/1 and PIM 0/2."""
    from netplanner.domain.catalog import free_slots

    for model in ("C8300-2N2S-4T2X", "C8300-2N2S-6T"):
        two_ru = find_template(f"Cisco/{model}")
        ports = two_ru.build_interfaces()
        assert free_slots(two_ru, ports, "nim") == ["0/1", "0/2"]
        assert free_slots(two_ru, ports, "pim") == ["0/3"]
        # A NIM in the first slot still leaves the second.
        nim = _module("C-NIM-4X").build_interfaces("0/1")
        assert free_slots(two_ru, ports + nim, "nim") == ["0/2"]
        pim = _module("P-5GS6-GL").build_interfaces("0/3")
        assert [p.name for p in pim] == ["Cellular0/3/0"]
        # A PIM fills only its own slot; a NIM in the second slot only that.
        assert free_slots(two_ru, ports + pim, "pim") == []
        assert free_slots(two_ru, ports + pim, "nim") == ["0/1", "0/2"]
        in_second = _module("C-NIM-4X").build_interfaces("0/2")
        assert free_slots(two_ru, ports + in_second, "nim") == ["0/1"]
        assert free_slots(two_ru, ports + in_second, "pim") == ["0/3"]
    for model in ("C8300-1N1S-4T2X", "C8300-1N1S-6T"):
        one_ru = find_template(f"Cisco/{model}")
        assert free_slots(one_ru, one_ru.build_interfaces(), "nim") == ["0/1"]
        assert free_slots(one_ru, one_ru.build_interfaces(), "pim") == ["0/2"]


def test_module_picker_offers_only_slots_of_the_picked_kind(app):
    from netplanner.gui.template_picker import ModulePickerDialog

    modules = [_module("C9400X-SUP-2"), _module("C9400-LC-48P")]
    picker = ModulePickerDialog(modules, {"supervisor": ["3/0", "4/0"], "linecard": ["1/0", "2/0"]})
    picker.modules.setCurrentRow(1)
    assert [picker.slot.itemText(i) for i in range(picker.slot.count())] == ["1/0", "2/0"]
    picker.modules.setCurrentRow(0)
    assert [picker.slot.itemText(i) for i in range(picker.slot.count())] == ["3/0", "4/0"]
    picker.modules.setCurrentRow(-1)
    assert picker.slot.count() == 0


def test_add_module_into_a_chassis(app, controller):
    from netplanner.gui.template_picker import ModulePickerDialog

    dialog = _props(controller, DeviceType.SWITCH)
    dialog.apply_template(find_template("Cisco/C9404R"))
    offered = {}

    def capture(self):
        offered.update({self.modules.item(i).data(0x0100).model: None
                        for i in range(self.modules.count())})
        offered["slots"] = self._slots
        return 0

    with patch.object(ModulePickerDialog, "exec", capture):
        dialog._interfaces.add_module_btn.click()
    assert offered["slots"] == {"supervisor": ["2/0", "3/0"], "linecard": ["1/0", "4/0"]}
    assert "C9400-LC-48P" in offered and "C9600-LC-48S" not in offered


# ------------------------------------------------------------- Ubiquiti
def _ports(key: str) -> dict[str, Interface]:
    template = find_template(key)
    assert template is not None, key
    return {i.name: i for i in template.build_interfaces()}


def test_edgerouter_ports_start_at_eth0_so_an_edgeos_config_syncs_onto_them():
    """EdgeOS numbers from eth0; a template counting from 1 would leave
    the config's eth0 with no port to land on, and sync would append it."""
    from netplanner.domain.config_interfaces import mirror_interfaces, parse_interfaces
    from netplanner.domain.entities import ConfigFormat

    template = find_template("Ubiquiti/ER-4 (EdgeRouter 4)")
    assert template is not None
    interfaces = template.build_interfaces()
    assert [i.name for i in interfaces] == ["eth0", "eth1", "eth2", "eth3", "Console (RJ-45)"]
    config = "\n".join(
        f"set interfaces ethernet eth{n} address 10.0.{n}.1/24" for n in range(4)
    )
    synced = mirror_interfaces(interfaces, parse_interfaces(config, ConfigFormat.UBIQUITI))
    assert len(synced) == len(interfaces)  # every config port matched; none appended
    assert [i.ip_address for i in synced[:4]] == [f"10.0.{n}.1/24" for n in range(4)]
    console = synced[4]
    assert console.terminal and console.max_speed_mbps is None
    assert len(_ports("Ubiquiti/ER-12 (EdgeRouter 12)")) == 12 + 1
    # The ER-X spec page lists no console port.
    assert "Console (RJ-45)" not in _ports("Ubiquiti/ER-X (EdgeRouter X)")


def test_unifi_gateways_and_switches_carry_their_rated_speeds():
    udm_se = _ports("Ubiquiti/UDM-SE (Dream Machine SE)")
    assert [n for n, i in udm_se.items() if i.max_speed_mbps == 1000] == [
        f"Port {n}" for n in range(1, 9)
    ]
    assert udm_se["WAN"].max_speed_mbps == 2500
    assert udm_se["SFP+ 2"].max_speed_mbps == 10000
    ucg_max = _ports("Ubiquiti/UCG-Max (Cloud Gateway Max)")
    assert {i.max_speed_mbps for i in ucg_max.values()} == {2500}
    pro48 = _ports("Ubiquiti/USW-Pro-48-PoE (Pro 48 PoE)")
    assert len(pro48) == 48 + 4 and pro48["SFP+ 4"].max_speed_mbps == 10000
    aggregation = _ports("Ubiquiti/USW-Aggregation (Aggregation)")
    assert set(aggregation) == {f"SFP+ {n}" for n in range(1, 9)}


def test_unifi_access_points_have_one_wired_uplink_and_an_unmeasured_radio():
    """The radio-vendor test covers dish and sector radios only; UniFi
    APs are access points, so they are checked here."""
    aps = [t for t in load_catalog()
           if t.manufacturer == "Ubiquiti" and t.device_type is DeviceType.ACCESS_POINT]
    assert len(aps) == 5
    for template in aps:
        assert [(p.name, p.speed is None) for p in template.ports] == [
            ("eth0", False), ("wlan0", True),
        ], template.key
    assert _ports("Ubiquiti/U7-Pro (U7 Pro)")["eth0"].max_speed_mbps == 2500


def test_placing_a_unifi_camera_gives_a_named_camera(controller):
    template = find_template("Ubiquiti/UVC-G5-Bullet (G5 Bullet)")
    assert template is not None
    device = controller.add_device_from_template(template, 0, 0)
    assert device.device_type is DeviceType.SECURITY_CAMERA
    assert (device.manufacturer, device.device_model) == ("Ubiquiti", "UVC-G5-Bullet (G5 Bullet)")
    assert [(i.name, i.max_speed_mbps) for i in device.interfaces] == [("eth0 (PoE)", 100)]


MERAKI_GUIDED = ("MX Security & SD-WAN Appliances", "MS130", "MS130R", "MS150")


def test_meraki_console_and_management_ports_follow_the_install_guides():
    """#64: the installation guides list no console port on any of these
    models, and a dedicated management port on MX95, MX105, MX250 and MX450,
    the 24- and 48-port MS130s and every MS150, but not on the smaller
    MS130s or the MS130R-8P. Guides read (documentation.meraki.com, under
    SASE_and_SD-WAN/MX/... and Switching/MS_-_Switches/...): MX67/MX68,
    MX75, MX85, MX95/MX105, MX250, MX450, MS130, MS130R and MS150
    Installation Guides. The MX85 keeps the management port an earlier
    commit sourced to its guide: the guide's text lists none, but its rear
    panel is a figure, so that one is left for whoever can read it."""
    meraki = [t for t in load_catalog() if t.manufacturer == "Meraki"]
    assert {t.family for t in meraki} >= set(MERAKI_GUIDED)  # renames can't hide models
    guided = [t for t in meraki if t.family in MERAKI_GUIDED]
    for t in guided:
        assert not any(p.role == "console" for p in t.ports), t.model
    managed = {t.model for t in guided if any(p.role == "management" for p in t.ports)}
    assert {m for m in managed if m.startswith("MX")} == {
        "MX85", "MX95", "MX105", "MX250", "MX450"}
    unmanaged = {"MS130-8", "MS130-8P", "MS130-8P-I", "MS130-8X", "MS130-12X", "MS130R-8P"}
    assert not managed & unmanaged
    assert {t.model for t in guided if t.family == "MS150"} <= managed


def test_cisco_branch_routers_have_no_out_of_band_management_port():
    """#64: no dedicated management Ethernet port on these, per Cisco:
    - Catalyst 8200/8300 Edge: Cisco's Catalyst 8200 and 8300 Series Edge
      Platforms FAQs (recorded in #67, as "no out-of-band mgmt port");
    - 8100 Series Secure Routers: the Hardware Installation Guide's chassis
      views and slots-and-interfaces pages, and the data sheet's front-panel
      tables: WAN/LAN ports, an RJ-45 console and a USB Type-C 3.0 port.
      (The data sheet's Storage row reads "1 x USB Type C 3.0 OOB Mgmt";
      no page calls it a console or an Ethernet port, so it isn't modelled.)
    - ISR 1000 C1109, C1121 and C1131: the Cisco 1000 Series ISR Hardware
      Installation Guide's chassis views and slots-and-interfaces table.
    The C1161 isn't in that guide, so it isn't asserted here."""
    families = ("Catalyst 8200 Edge", "Catalyst 8300 Edge", "8100 Series Secure Routers",
                "ISR 1000")
    routers = [t for t in load_catalog() if t.manufacturer == "Cisco" and t.family in families]
    assert {t.family for t in routers} == set(families)  # renames can't hide models
    checked = [t for t in routers if not t.model.startswith("C1161")]
    assert {t.model[:5] for t in checked if t.family == "ISR 1000"} == {"C1109", "C1121", "C1131"}
    # The out-of-band port is GigabitEthernet0 itself, not GigabitEthernet0/0/0.
    mgmt_name = re.compile(r"^(GigabitEthernet0|Mgmt|Management)(\s|$)", re.IGNORECASE)
    for t in checked:
        assert not any(p.role == "management" for p in t.ports), t.model
        assert not any(mgmt_name.match(p.name) for p in t.ports), t.model
        assert any(p.role == "console" for p in t.ports), t.model


def _select_rows(tab, rows):
    from PyQt6.QtCore import QItemSelectionModel

    tab.table.clearSelection()
    model = tab.table.selectionModel()
    for row in rows:
        model.select(
            tab.table.model().index(row, 0),
            QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
        )


def test_removing_a_cabled_port_asks_first_and_validate_flags_the_cable(app, controller):
    """#163: removing a port with a cable in it asks, as Apply template
    does, and Validate reports the cable left without its port."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.app.validation import validate
    from netplanner.gui.qtutil import PlainMessageBox

    r1 = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    r2 = controller.add_device("rtr2", DeviceType.ROUTER, 300, 0)
    controller.add_link(r1.id, r2.id, LinkType.ETHERNET,
                        a_interface_id=r1.interfaces[0].id,
                        b_interface_id=r2.interfaces[0].id)
    dialog = _dialog_for(controller, r1)
    tab = dialog._interfaces
    count = tab.table.rowCount()

    _select_rows(tab, [1])  # not cabled: removed without a question
    with patch.object(PlainMessageBox, "question") as ask:
        tab._remove_selected()
    ask.assert_not_called()
    assert tab.table.rowCount() == count - 1

    _select_rows(tab, [0])
    with patch.object(
        PlainMessageBox, "question", return_value=QMessageBox.StandardButton.No
    ) as ask:
        tab._remove_selected()
    assert f"{r1.interfaces[0].name} has a cable plugged in" in ask.call_args.args[2]
    assert tab.table.rowCount() == count - 1  # declined: kept

    assert not [i for i in validate(controller.plan) if "no longer has" in i.message]
    with patch.object(PlainMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        tab._remove_selected()
    assert tab.table.rowCount() == count - 2
    controller.edit_device_properties(
        r1.id, dialog.result_device_model(), None, dialog.result_notes(), 1,
        r1.status, dialog.result_interfaces(),
    )
    # Validate's link-ports rule (#204) then reports the cable.
    (issue,) = [i for i in validate(controller.plan) if "no longer has" in i.message]
    assert issue.device_id == r1.id


def test_removing_several_cabled_ports_names_them_all(app, controller):
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    r1 = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    r2 = controller.add_device("rtr2", DeviceType.ROUTER, 300, 0)
    for n in range(2):
        controller.add_link(r1.id, r2.id, LinkType.ETHERNET,
                            a_interface_id=r1.interfaces[n].id,
                            b_interface_id=r2.interfaces[n].id)
    dialog = _dialog_for(controller, r1)
    tab = dialog._interfaces
    tab.table.item(1, 0).setText("  ")  # an unnamed port still gets a name in the question
    _select_rows(tab, [0, 1])
    with patch.object(
        PlainMessageBox, "question", return_value=QMessageBox.StandardButton.No
    ) as ask:
        tab._remove_selected()
    assert ask.call_args.args[1] == "Remove ports"
    assert ask.call_args.args[2].startswith(
        f"{r1.interfaces[0].name}, (unnamed) have cables plugged in. Removing them"
    )


def test_validate_link_ports_ignores_ends_without_a_port(controller):
    from netplanner.app.validation import validate

    r1 = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    r2 = controller.add_device("rtr2", DeviceType.ROUTER, 300, 0)
    controller.add_link(r1.id, r2.id, LinkType.ETHERNET)  # no ports chosen: allowed
    assert not [i for i in validate(controller.plan) if "no longer has" in i.message]
