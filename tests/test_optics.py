"""Transceivers, cages and cable media: catalog, ports, links, validation, GUI."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QComboBox

from netplanner.app.controller import AppController
from netplanner.app.validation import Severity, validate
from netplanner.domain.catalog import (
    _expand,
    find_template,
    load_catalog,
    load_modules,
    merge_template_interfaces,
    optics,
    part_pools,
)
from netplanner.domain.config_interfaces import ParsedInterface, mirror_interfaces
from netplanner.domain.entities import (
    Device,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Transceiver,
    negotiated_speed_mbps,
)
from netplanner.domain.model import NetworkPlan
from netplanner.persistence.repository import (
    _device_from_dict,
    _device_to_dict,
    _link_from_dict,
    _link_to_dict,
)


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    yield existing or QApplication([])


def spec(key: str) -> optics.TransceiverSpec:
    found = optics.find_transceiver(key)
    assert found is not None, key
    return found


def module(key: str) -> Transceiver:
    return spec(key).build()


SR = "/10GBASE-SR"  # generic parts have no manufacturer, so their key starts with "/"
LR = "/10GBASE-LR"


# ------------------------------------------------------------------ catalog
def test_every_module_states_a_known_form_media_and_reach():
    media_keys = {m.key for m in optics.load_media()}
    classes = {m.media_class for m in optics.load_media()}
    for t in optics.load_transceivers():
        assert t.part.form in optics.cages(), t.key
        assert t.part.media in classes, t.key
        assert t.part.reach_m, f"{t.key} states no reach"
        assert set(t.part.reach_m) <= media_keys, t.key
        # Every rated cable is of the class the module drives.
        for key in t.part.reach_m:
            assert optics.find_media(key).media_class == t.part.media, (t.key, key)
        assert t.source, t.key


def test_vendor_parts_say_when_they_were_checked():
    for t in optics.pluggable():
        if t.part.manufacturer:
            date.fromisoformat(t.checked)
            assert t.source.startswith("https://"), t.key


def test_catalog_keys_are_unique():
    keys = [t.key for t in optics.load_transceivers() if not t.builtin]
    assert len(keys) == len(set(keys))


def test_every_cage_takes_its_own_form_except_fixed_copper():
    for cage, forms in optics.cages().items():
        assert (cage in forms) != (cage == "RJ45")


def test_spec_labels_name_the_maker_and_the_standard():
    assert spec("Cisco/SFP-10G-SR").label == "Cisco SFP-10G-SR (10GBASE-SR)"
    assert spec(SR).label == "10GBASE-SR"
    assert optics.find_transceiver("nobody/nothing") is None


def test_build_gives_each_port_its_own_reach_table():
    a, b = spec(SR).build(), spec(SR).build()
    a.reach_m["om3"] = 1
    assert b.reach_m["om3"] == 300
    assert spec(SR).part.reach_m["om3"] == 300


def test_dac_and_aoc_are_integral():
    assert module("Cisco/SFP-H10GB-CU3M").integral
    assert module("Cisco/SFP-10G-AOC3M").integral
    assert not module(SR).integral


@pytest.mark.parametrize(
    ("cage", "form", "fits"),
    [
        ("SFP+", "SFP", True),
        ("SFP+", "SFP28", False),
        ("SFP28", "SFP+", True),
        ("QSFP28", "QSFP+", True),
        ("QSFP+", "QSFP28", False),
        ("RJ45", "SFP", False),
        (None, "QSFP-DD", True),
        ("Mystery", "SFP", True),  # a cage the table does not know is not judged
    ],
)
def test_fits(cage, form, fits):
    assert optics.fits(cage, form) is fits


def test_modules_offered_for_a_cage_fit_it_fastest_first():
    offered = optics.transceivers_for("SFP28")
    assert offered
    assert all(optics.fits("SFP28", t.part.form) for t in offered)
    rates = [t.part.rate_mbps for t in offered]
    assert rates == sorted(rates, reverse=True)
    assert not any(t.builtin for t in offered)
    assert optics.transceivers_for("RJ45") == []


def test_generic_looks_up_the_ieee_type_only():
    assert optics.generic("10GBASE-SR").part.manufacturer == ""
    assert optics.generic("no-such-standard") is None


# ------------------------------------------------------------------ ports
def test_a_slower_module_caps_the_port():
    port = Interface(name="Te1/1/1", max_speed_mbps=10_000, transceiver=module("/1000BASE-SX"))
    assert port.speed_mbps == 1_000
    assert port.speed_label == "1 Gbps"


def test_a_faster_module_does_not_raise_the_port():
    port = Interface(name="x", max_speed_mbps=10_000, transceiver=module("/25GBASE-SR"))
    assert port.speed_mbps == 10_000


def test_a_port_with_no_rate_takes_the_modules():
    port = Interface(name="x", max_speed_mbps=None, transceiver=module(SR))
    assert port.speed_mbps == 10_000


def test_a_link_negotiates_over_the_capped_rate():
    a = Interface(name="a", max_speed_mbps=10_000, transceiver=module("/1000BASE-SX"))
    b = Interface(name="b", max_speed_mbps=10_000)
    assert negotiated_speed_mbps(a, b) == 1_000


def test_port_phy_is_the_module_or_the_rj45_phy():
    assert optics.port_phy(Interface(name="x", transceiver=module(SR))).standard == "10GBASE-SR"
    copper = optics.port_phy(Interface(name="x", cage="RJ45", max_speed_mbps=10_000))
    assert copper.standard == "10GBASE-T"
    assert optics.port_phy(Interface(name="x", cage="RJ45", max_speed_mbps=None)) is None
    assert optics.port_phy(Interface(name="x", cage="RJ45", max_speed_mbps=123)) is None
    assert optics.port_phy(Interface(name="x", cage="SFP+")) is None
    assert optics.port_phy(Interface(name="x")) is None


# ------------------------------------------------------------- templates
def test_template_ports_carry_their_cage():
    template = next(t for t in load_catalog() if t.model == "CRS326-24S+2Q+RM")
    ports = {i.name: i for i in template.build_interfaces()}
    assert ports["sfp-sfpplus1"].cage == "SFP+"
    assert ports["qsfpplus1-1"].cage == "QSFP+"
    assert ports["ether1"].cage == "RJ45"


def test_consoles_never_get_a_cage():
    for template in load_catalog():
        for iface in template.build_interfaces():
            if iface.terminal:
                assert iface.cage is None and iface.transceiver is None


def test_meraki_names_state_the_cage():
    template = next(
        t for t in load_catalog()
        if t.manufacturer == "Meraki" and any("(SFP+)" in p.name for p in t.ports)
    )
    for iface in template.build_interfaces():
        if "(SFP+)" in iface.name:
            assert iface.cage == "SFP+"


def test_modules_with_built_in_optics_come_fitted():
    sr = next(m for m in load_modules() if m.model == "FPR3K-XNM-6X10SRF")
    ports = sr.build_interfaces("2")
    assert ports[0].name == "Ethernet2/1"
    assert ports[0].cage == "SFP+"
    assert ports[0].transceiver.standard == "10GBASE-SR"
    plain = next(m for m in load_modules() if m.model == "C9300-NM-8X")
    assert all(p.cage == "SFP+" and p.transceiver is None for p in plain.build_interfaces("1/1"))


def test_server_nic_ports_carry_their_cage():
    nics = [
        part
        for template in load_catalog()
        if template.options
        for part in template.options.parts
        if part.kind == "nic"
    ]
    sfp28 = next(p for p in nics if "SFP28" in p.model)
    assert {i.cage for i in sfp28.build_interfaces("OCP")} == {"SFP28"}
    base_t = next(p for p in nics if "BASE-T" in p.model.upper())
    assert {i.cage for i in base_t.build_interfaces("Slot 1")} == {"RJ45"}
    assert part_pools()  # parts.json still loads alongside the annotations


def test_a_port_group_may_not_name_an_unknown_form_or_optic():
    with pytest.raises(ValueError, match="unknown form"):
        _expand({"name": "x", "speed": 1000, "form": "SFP9000"})
    with pytest.raises(ValueError, match="unknown optic"):
        _expand({"name": "x", "speed": 1000, "form": "SFP+", "optic": "10GBASE-XX"})


def test_reapplying_a_template_keeps_a_module_its_cage_still_takes():
    template = find_template("Cisco/C9200L-24T-4X")
    if template.ports[-1].form is None:  # Cisco fixed ports carry no cage yet
        template = next(t for t in load_catalog() if t.model == "CRS326-24S+2Q+RM")
    existing = template.build_interfaces()
    sfp = next(i for i in existing if i.cage == "SFP+")
    sfp.transceiver = module(SR)
    qsfp = next(i for i in existing if i.cage == "QSFP+")
    qsfp.transceiver = module(SR)  # an SFP+ optic in a QSFP+ cage: dropped on re-apply

    merged = {i.id: i for i in merge_template_interfaces(existing, template)}
    assert merged[sfp.id].transceiver == module(SR)
    assert merged[qsfp.id].transceiver is None


def test_reapplying_a_template_keeps_a_cage_set_by_hand():
    template = find_template("Cisco/C9200L-24T-4X")
    existing = template.build_interfaces()
    uplink = next(i for i in existing if i.name == "TenGigabitEthernet1/1/1")
    assert uplink.cage is None  # Cisco fixed ports state no cage
    uplink.cage, uplink.transceiver = "SFP+", module(LR)
    merged = {i.id: i for i in merge_template_interfaces(existing, template)}
    assert merged[uplink.id].cage == "SFP+"
    assert merged[uplink.id].transceiver == module(LR)


def test_fitting_a_slower_module_moves_an_auto_tracked_link():
    from dataclasses import replace

    from netplanner.domain.entities import DeviceStatus

    ctrl = AppController(repository=MagicMock())
    a = ctrl.add_device("a", DeviceType.SWITCH, 0, 0)
    b = ctrl.add_device("b", DeviceType.SWITCH, 300, 0)
    pa = next(i for i in a.interfaces if i.max_speed_mbps == 10_000)
    pb = next(i for i in b.interfaces if i.max_speed_mbps == 10_000)
    link = ctrl.add_link(a.id, b.id, LinkType.FIBER, a_interface_id=pa.id, b_interface_id=pb.id)
    assert link.bandwidth_mbps == 10_000

    edited = [
        replace(i, transceiver=module("/1000BASE-SX")) if i.id == pa.id else replace(i)
        for i in a.interfaces
    ]
    ctrl.edit_device_properties(a.id, "", None, "", 1, DeviceStatus.ACTIVE, edited)
    assert link.bandwidth_mbps == 1_000
    ctrl.undo()
    assert link.bandwidth_mbps == 10_000


def test_config_sync_keeps_fitted_modules():
    port = Interface(name="TenGigabitEthernet1/1/1", cage="SFP+", transceiver=module(SR))
    synced = mirror_interfaces([port], [ParsedInterface(name="Te1/1/1", ip_address="10.0.0.1/30")])
    assert synced[0].transceiver == module(SR)
    assert synced[0].cage == "SFP+"


# ------------------------------------------------------------ persistence
def test_modules_and_cables_survive_a_save():
    device = Device(
        name="sw", interfaces=[Interface(name="Te1", cage="SFP+", transceiver=module(SR))]
    )
    restored = _device_from_dict(_device_to_dict(device))
    assert restored.interfaces[0].transceiver == module(SR)
    assert isinstance(restored.interfaces[0].transceiver, Transceiver)
    assert restored.interfaces[0].cage == "SFP+"

    link = Link("a", "b", cable="om4", length_m=120.5)
    again = _link_from_dict(_link_to_dict(link))
    assert (again.cable, again.length_m) == ("om4", 120.5)


def test_plans_from_before_modules_load_with_none():
    data = _device_to_dict(Device(name="old", interfaces=[Interface(name="e0")]))
    for iface in data["interfaces"]:
        del iface["cage"], iface["transceiver"]
    restored = _device_from_dict(data).interfaces[0]
    assert restored.cage is None and restored.transceiver is None
    link_data = _link_to_dict(Link("a", "b"))
    del link_data["cable"], link_data["length_m"]
    assert _link_from_dict(link_data).cable is None


# -------------------------------------------------------------- validation
def _pair(a: Interface, b: Interface, **link_fields) -> NetworkPlan:
    plan = NetworkPlan()
    da, db = Device(name="A", interfaces=[a]), Device(name="B", interfaces=[b])
    plan.add_device(da)
    plan.add_device(db)
    plan.add_link(Link(da.id, db.id, a.id, b.id, **link_fields))
    return plan


def _messages(plan: NetworkPlan) -> list[str]:
    return [i.message for i in validate(plan) if "links" not in i.message]


def test_a_well_matched_run_is_quiet():
    plan = _pair(
        Interface(name="a", cage="SFP+", transceiver=module(SR)),
        Interface(name="b", cage="SFP28", transceiver=module("Cisco/SFP-10G-SR")),
        link_type=LinkType.FIBER, cable="om4", length_m=350,
    )
    assert _messages(plan) == []


def test_unknown_ends_and_cables_say_nothing():
    plan = _pair(
        Interface(name="a"), Interface(name="b"),
        link_type=LinkType.FIBER, cable="om4", length_m=9999,
    )
    assert _messages(plan) == []


def test_a_module_that_does_not_fit_its_cage_is_a_warning():
    plan = _pair(
        Interface(name="a", cage="SFP+", transceiver=module("/100GBASE-SR4")),
        Interface(name="b"),
    )
    issues = [i for i in validate(plan) if "fitted" in i.message]
    assert len(issues) == 1
    assert issues[0].severity is Severity.WARNING
    assert "SFP+ port" in issues[0].message and "QSFP28 module" in issues[0].message


def test_mismatched_standards_do_not_interoperate():
    plan = _pair(
        Interface(name="a", transceiver=module(LR)),
        Interface(name="b", transceiver=module("/10GBASE-ER")),
    )
    (message,) = _messages(plan)
    assert "10GBASE-LR at one end and 10GBASE-ER at the other, which may not" in message


def test_different_media_classes_are_flagged():
    plan = _pair(
        Interface(name="a", transceiver=module("Cisco/SFP-H10GB-CU3M")),
        Interface(name="b", transceiver=module(SR)),
    )
    (message,) = _messages(plan)
    assert "drive different media" in message


def test_copper_ends_of_different_rates_negotiate():
    plan = _pair(
        Interface(name="a", cage="RJ45", max_speed_mbps=1_000),
        Interface(name="b", cage="RJ45", max_speed_mbps=10_000),
        cable="cat6", length_m=50,
    )
    assert _messages(plan) == []


def test_the_wrong_cable_class_is_flagged_at_each_end():
    plan = _pair(
        Interface(name="a", transceiver=module(SR)),
        Interface(name="b", transceiver=module(SR)),
        link_type=LinkType.FIBER, cable="os2",
    )
    messages = _messages(plan)
    assert len(messages) == 2
    assert all("needs multimode fiber, but the cable is OS2" in m for m in messages)


def test_a_cable_the_module_is_not_rated_for_is_flagged():
    plan = _pair(
        Interface(name="a", transceiver=module("/25GBASE-SR")),
        Interface(name="b"),
        link_type=LinkType.FIBER, cable="om1",
    )
    (message,) = _messages(plan)
    assert "not rated for OM1" in message


def test_better_cable_inherits_the_reach_of_a_lower_grade():
    # The MikroTik SR part is only rated on OM3; OM4 reaches at least as far.
    plan = _pair(
        Interface(name="a", transceiver=module("MikroTik/S+85DLC03D")),
        Interface(name="b"),
        link_type=LinkType.FIBER, cable="om4", length_m=300,
    )
    assert _messages(plan) == []
    plan.links[0].length_m = 301
    (message,) = _messages(plan)
    assert "rated for 300 m over OM4" in message


def test_a_run_longer_than_the_reach_is_flagged():
    plan = _pair(
        Interface(name="a", cage="RJ45", max_speed_mbps=10_000),
        Interface(name="b"),
        cable="cat6", length_m=80,
    )
    (message,) = _messages(plan)
    assert "rated for 55 m over Cat6, but the run is 80 m" in message


def test_dac_links_check_the_assembly_length():
    dac = "Cisco/SFP-H10GB-CU3M"
    plan = _pair(
        Interface(name="a", transceiver=module(dac)),
        Interface(name="b", transceiver=module(dac)),
        cable="dac", length_m=5,
    )
    messages = _messages(plan)
    assert len(messages) == 2 and all("rated for 3 m" in m for m in messages)


def test_a_link_drawn_in_the_wrong_style_is_noted():
    plan = _pair(Interface(name="a"), Interface(name="b"), cable="os2")
    issues = [i for i in validate(plan) if "drawn as" in i.message]
    assert len(issues) == 1 and issues[0].severity is Severity.INFO
    assert "drawn as ethernet" in issues[0].message


def test_wan_and_serial_links_are_not_restyled_by_their_cable():
    plan = _pair(Interface(name="a"), Interface(name="b"), link_type=LinkType.WAN, cable="os2")
    assert _messages(plan) == []


def test_link_ends_without_a_port_are_skipped():
    plan = NetworkPlan()
    a = Device(name="A", interfaces=[Interface(name="a", transceiver=module(SR))])
    b = Device(name="B", interfaces=[Interface(name="b", transceiver=module(LR))])
    plan.add_device(a)
    plan.add_device(b)
    # One end names a port that has since been removed, the other none.
    plan.add_link(Link(a.id, b.id, a.interfaces[0].id, "removed", LinkType.FIBER, cable="os2"))
    plan.add_link(Link(a.id, b.id, None, b.interfaces[0].id, LinkType.FIBER, cable="os2"))
    messages = _messages(plan)
    # The removed port is its own warning (#163)...
    assert [m for m in messages if "no longer has" in m] == [
        "The cable from 'B' to 'A' a is plugged into a port 'B' no longer has"
    ]
    # ...and the media check sees only A's SR optic on singlemode, with no
    # end-to-end check across the missing port.
    media = [m for m in messages if "no longer has" not in m]
    assert len(media) == 1
    assert "needs multimode fiber" in media[0]


# --------------------------------------------------------------- commands
def test_cable_edits_are_one_undo_step():
    ctrl = AppController(repository=MagicMock())
    a = ctrl.add_device("a", DeviceType.SWITCH, 0, 0)
    b = ctrl.add_device("b", DeviceType.SWITCH, 300, 0)
    link = ctrl.add_link(a.id, b.id, LinkType.ETHERNET)
    ctrl.edit_link(link.id, "", LinkType.FIBER, None, cable="om4", length_m=90)
    assert (link.cable, link.length_m) == ("om4", 90)
    ctrl.undo()
    assert (link.cable, link.length_m, link.link_type) == (None, None, LinkType.ETHERNET)
    ctrl.redo()
    assert link.cable == "om4"


# -------------------------------------------------------------------- GUI
def _tab(device: Device):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    dialog = DevicePropertiesDialog(device)
    return dialog, dialog._interfaces


def test_the_editor_round_trips_cage_and_module(app):
    from netplanner.gui.dialogs import COL_CAGE, COL_MODULE

    device = Device(
        name="sw", interfaces=[Interface(name="Te1", cage="SFP+", transceiver=module(SR))]
    )
    dialog, tab = _tab(device)
    (result,) = tab.result_interfaces()
    assert result.cage == "SFP+" and result.transceiver == module(SR)
    assert tab.table.cellWidget(0, COL_MODULE).currentText() == "10GBASE-SR"
    assert tab.table.cellWidget(0, COL_CAGE).currentText() == "SFP+"
    dialog.deleteLater()


def test_choosing_a_module_updates_negotiated(app):
    from netplanner.gui.dialogs import COL_MODULE, COL_NEGOTIATED

    device = Device(
        name="sw", interfaces=[Interface(name="Te1", max_speed_mbps=10_000, cage="SFP+")]
    )
    dialog, tab = _tab(device)
    combo: QComboBox = tab.table.cellWidget(0, COL_MODULE)
    assert tab.table.item(0, COL_NEGOTIATED).text() == "10"
    combo.setCurrentIndex(combo.findText("1000BASE-SX"))
    assert tab.table.item(0, COL_NEGOTIATED).text() == "1"
    assert tab.result_interfaces()[0].transceiver.standard == "1000BASE-SX"
    dialog.deleteLater()


def test_changing_the_cage_refilters_but_keeps_the_fitted_module(app):
    from netplanner.gui.dialogs import COL_CAGE, COL_MODULE

    device = Device(
        name="sw", interfaces=[Interface(name="Te1", cage="SFP+", transceiver=module(SR))]
    )
    dialog, tab = _tab(device)
    cage: QComboBox = tab.table.cellWidget(0, COL_CAGE)
    modules: QComboBox = tab.table.cellWidget(0, COL_MODULE)
    cage.setCurrentIndex(cage.findData("QSFP28"))
    texts = [modules.itemText(i) for i in range(modules.count())]
    assert "100GBASE-SR4" in texts
    assert modules.currentText() == "10GBASE-SR — does not fit"
    (result,) = tab.result_interfaces()
    assert result.cage == "QSFP28" and result.transceiver == module(SR)
    dialog.deleteLater()


def test_a_fitted_module_missing_from_the_catalog_stays_listed(app):
    from netplanner.gui.dialogs import COL_MODULE

    odd = Transceiver(
        model="X-1", standard="10GBASE-SR", form="SFP+", rate_mbps=10_000,
        media="mmf", manufacturer="Acme",
    )
    device = Device(name="sw", interfaces=[Interface(name="Te1", cage="SFP+", transceiver=odd)])
    dialog, tab = _tab(device)
    assert tab.table.cellWidget(0, COL_MODULE).currentText() == "Acme X-1 (10GBASE-SR)"
    assert tab.result_interfaces()[0].transceiver == odd
    dialog.deleteLater()


def test_terminal_rows_lock_cage_and_module(app):
    from netplanner.gui.dialogs import COL_CAGE, COL_MODULE

    device = Device(name="panel", interfaces=[Interface(name="Reader 1", terminal=True)])
    dialog, tab = _tab(device)
    assert not tab.table.cellWidget(0, COL_CAGE).isEnabled()
    assert not tab.table.cellWidget(0, COL_MODULE).isEnabled()
    dialog.deleteLater()


def test_link_dialog_edits_cable_and_length(app):
    from netplanner.gui.dialogs import LinkPropertiesDialog

    dialog = LinkPropertiesDialog(Link("a", "b", cable="cat6a", length_m=40))
    assert dialog.result_cable() == "cat6a"
    assert dialog.result_length_m() == 40
    dialog.cable_combo.setCurrentIndex(dialog.cable_combo.findData("om4"))
    assert dialog.result_link_type() is LinkType.FIBER  # restyled to match
    dialog.cable_combo.setCurrentIndex(0)
    assert dialog.result_cable() is None
    assert dialog.result_link_type() is LinkType.FIBER  # "not stated" changes nothing
    dialog.length_spin.setValue(0)
    assert dialog.result_length_m() is None
    dialog.deleteLater()


def test_link_dialog_leaves_wan_links_alone(app):
    from netplanner.gui.dialogs import LinkPropertiesDialog

    dialog = LinkPropertiesDialog(Link("a", "b", link_type=LinkType.WAN))
    dialog.cable_combo.setCurrentIndex(dialog.cable_combo.findData("os2"))
    assert dialog.result_link_type() is LinkType.WAN
    dialog.deleteLater()
