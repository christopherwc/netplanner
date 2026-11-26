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

