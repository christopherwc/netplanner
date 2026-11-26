"""Physical security and life-safety device types: the per-type tables
stay complete, auto-names stay distinct, and the palette offers them."""

from netplanner.domain.entities import DeviceType
from netplanner.domain.interfaces import _TEMPLATES, default_interfaces
from netplanner.domain.model import NetworkPlan
from netplanner.export.styles import STYLES
from netplanner.persistence.repository import PlanRepository

SECURITY_TYPES = {
    DeviceType.ACCESS_CONTROL_PANEL,
    DeviceType.SECURITY_CAMERA,
    DeviceType.CARD_READER,
    DeviceType.KEYPAD,
    DeviceType.REX_SENSOR,
    DeviceType.DOOR_CONTACT,
    DeviceType.FIRE_ALARM_PANEL,
    DeviceType.INTRUSION_ALARM_PANEL,
}


def test_every_type_has_its_own_port_template():
    # default_interfaces falls back to OTHER's single eth0 silently, so
    # a missing row would hand a door contact an Ethernet port.
    assert set(_TEMPLATES) == set(DeviceType)


def test_name_prefixes_are_unique():
    prefixes = [style.name_prefix for style in STYLES.values()]
    assert len(prefixes) == len(set(prefixes))


def test_field_devices_have_no_ethernet_port():
    for dtype in (DeviceType.CARD_READER, DeviceType.KEYPAD,
                  DeviceType.REX_SENSOR, DeviceType.DOOR_CONTACT):
        ports = default_interfaces(dtype)
        assert len(ports) == 1
        assert not ports[0].name.startswith("eth")
        assert ports[0].max_speed_mbps is None


def test_panels_have_a_network_uplink_and_field_terminals():
    acp = [i.name for i in default_interfaces(DeviceType.ACCESS_CONTROL_PANEL)]
    assert acp == ["eth0", "rdr1", "rdr2", "in1", "in2", "in3", "in4"]
    facp = [i.name for i in default_interfaces(DeviceType.FIRE_ALARM_PANEL)]
    assert facp == ["eth0", "slc1", "nac1", "nac2"]
    iap = [i.name for i in default_interfaces(DeviceType.INTRUSION_ALARM_PANEL)]
    assert iap == ["eth0", "kp-bus", "zone1", "zone2", "zone3", "zone4"]
    cam = default_interfaces(DeviceType.SECURITY_CAMERA)
    assert [(i.name, i.max_speed_mbps) for i in cam] == [("eth0 (PoE)", 100)]


def test_labels_title_case_except_the_rex_acronym():
    assert DeviceType.REX_SENSOR.label == "REX Sensor"
    assert DeviceType.FIRE_ALARM_PANEL.label == "Fire Alarm Panel"
    assert DeviceType.ACCESS_POINT.label == "Access Point"


def test_auto_names_use_the_security_prefixes():
    from unittest.mock import MagicMock

    from netplanner.app.controller import AppController

    ctrl = AppController(repository=MagicMock())
    assert ctrl.next_device_name(DeviceType.FIRE_ALARM_PANEL) == "facp1"
    ctrl.add_device("rex1", DeviceType.REX_SENSOR, 0, 0)
    assert ctrl.next_device_name(DeviceType.REX_SENSOR) == "rex2"


def test_security_devices_survive_the_database(tmp_path):
    from netplanner.domain.entities import Device

    repo = PlanRepository(db_path=tmp_path / "security.db")
    plan = NetworkPlan("security")
    for dtype in sorted(SECURITY_TYPES, key=lambda t: t.value):
        plan.add_device(Device(name=dtype.value, device_type=dtype,
                               interfaces=default_interfaces(dtype)))
    repo.save(plan)

    restored = {d.name: d for d in repo.load(plan.id).devices}
    for dtype in SECURITY_TYPES:
        device = restored[dtype.value]
        assert device.device_type is dtype
        assert [i.name for i in device.interfaces] == [
            i.name for i in default_interfaces(dtype)
        ]


# ------------------------------------------------------- field terminals
def _door_plan() -> NetworkPlan:
    """The plan from the hands-on UX run: one door, its panel, a camera
    and both alarm panels, all uplinked to one switch."""
    from netplanner.domain.entities import Device

    plan = NetworkPlan("door")
    for name, dtype in [
        ("sw1", DeviceType.SWITCH), ("acp1", DeviceType.ACCESS_CONTROL_PANEL),
        ("rdr1", DeviceType.CARD_READER), ("kp1", DeviceType.KEYPAD),
        ("rex1", DeviceType.REX_SENSOR), ("dc1", DeviceType.DOOR_CONTACT),
        ("cam1", DeviceType.SECURITY_CAMERA), ("facp1", DeviceType.FIRE_ALARM_PANEL),
        ("iap1", DeviceType.INTRUSION_ALARM_PANEL),
    ]:
        plan.add_device(Device(name=name, device_type=dtype,
                               interfaces=default_interfaces(dtype)))
    return plan


def test_field_wiring_ports_are_terminals_and_uplinks_are_not():
    def flags(dtype):
        return {i.name: i.terminal for i in default_interfaces(dtype)}

    acp = flags(DeviceType.ACCESS_CONTROL_PANEL)
    assert acp.pop("eth0") is False
    assert all(acp.values())  # rdr1-2, in1-4
    assert flags(DeviceType.FIRE_ALARM_PANEL) == {
        "eth0": False, "slc1": True, "nac1": True, "nac2": True,
    }
    assert flags(DeviceType.INTRUSION_ALARM_PANEL)["kp-bus"] is True
    assert flags(DeviceType.SECURITY_CAMERA) == {"eth0 (PoE)": False}
    for dtype in (DeviceType.CARD_READER, DeviceType.KEYPAD,
                  DeviceType.REX_SENSOR, DeviceType.DOOR_CONTACT):
        assert all(flags(dtype).values())
    # Nothing outside the security types picked up a terminal.
    for dtype in (DeviceType.ROUTER, DeviceType.SWITCH, DeviceType.ACCESS_POINT):
        assert not any(flags(dtype).values())


def test_only_field_wired_devices_are_off_the_network():
    from netplanner.domain.entities import Device

    plan = _door_plan()
    off = {d.name for d in plan.devices if not d.on_network}
    assert off == {"rdr1", "kp1", "rex1", "dc1"}
    assert Device(name="bare").on_network  # no ports yet: keep the native VLAN


def test_vlan_legend_counts_network_ports_only():
    from netplanner.export.vlans import plan_vlan_usage

    (vlan1,) = plan_vlan_usage(_door_plan())
    # sw1's 10 ports + the eth0 of acp1, cam1, facp1 and iap1.
    assert vlan1.access_interfaces == 14
    assert sorted(vlan1.native_on) == ["acp1", "cam1", "facp1", "iap1", "sw1"]
    assert vlan1.summary == "5 device(s) · 14 access, native on 5"


def test_vlan_filter_dims_field_wired_devices_and_terminals():
    from netplanner.export.nodecard import build_card
    from netplanner.export.vlans import device_matches_filter, device_vlans

    devices = {d.name: d for d in _door_plan().devices}
    assert device_vlans(devices["rdr1"]) == set()
    assert not device_matches_filter(devices["rdr1"], {1})
    acp_blocks = build_card(devices["acp1"], vlan_filter={1}).iface_blocks
    assert acp_blocks[0].matches_filter  # eth0 is on VLAN 1
    assert not any(b.matches_filter for b in acp_blocks[1:])


def test_cards_draw_terminals_as_a_name_line_only():
    from netplanner.export import nodecard
    from netplanner.export.nodecard import build_card

    devices = {d.name: d for d in _door_plan().devices}
    reader = build_card(devices["rdr1"])
    assert reader.native_vlan_line == ""
    (block,) = reader.iface_blocks
    assert (block.top, block.mac, block.vlan, block.vlan_colors) == (
        "rdr0 (OSDP/Wiegand)", "", "", []
    )
    assert block.terminal and block.height == nodecard.TERMINAL_BLOCK_H
    assert reader.height == (
        nodecard.HEADER_H + nodecard.TYPE_BAND_H + nodecard.TERMINAL_BLOCK_H + nodecard.PAD
    )

    acp = build_card(devices["acp1"])
    assert acp.native_vlan_line == "Native VLAN: 1"
    assert [b.terminal for b in acp.iface_blocks] == [False, True, True, True, True, True]
    assert acp.height == (
        nodecard.HEADER_H + nodecard.TYPE_BAND_H + nodecard.NATIVE_VLAN_H
        + nodecard.IFACE_BLOCK_H + 5 * nodecard.TERMINAL_BLOCK_H
        + nodecard.FOOTER_H + nodecard.PAD  # in4 overflows the 6-block cap
    )


def test_security_plan_exports_to_png_and_pdf(tmp_path):
    from netplanner.export.pdf_exporter import export_pdf
    from netplanner.export.png_exporter import export_png

    plan = _door_plan()
    export_png(plan, tmp_path / "door.png")
    export_pdf(plan, tmp_path / "door.pdf")
    assert (tmp_path / "door.png").stat().st_size > 0
    assert (tmp_path / "door.pdf").read_bytes().startswith(b"%PDF")


def test_terminal_flag_survives_the_database_and_a_project_file(tmp_path):
    from netplanner.persistence.project_file import load_project, save_project

    plan = _door_plan()
    expected = {(d.name, i.name): i.terminal for d in plan.devices for i in d.interfaces}

    repo = PlanRepository(db_path=tmp_path / "door.db")
    repo.save(plan)
    from_db = repo.load(plan.id)
    save_project(plan, tmp_path / "door.json")
    from_file = load_project(tmp_path / "door.json")

    for restored in (from_db, from_file):
        got = {(d.name, i.name): i.terminal for d in restored.devices for i in d.interfaces}
        assert got == expected


def test_payloads_written_before_terminals_load_as_network_ports():
    from netplanner.persistence.repository import _interface_from_dict

    iface = _interface_from_dict({"name": "in1", "max_speed_mbps": None, "id": "x"})
    assert iface.terminal is False

