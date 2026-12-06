"""A module's port left in a slot that now takes another kind (#319).

#109 moved the C8300 2RU models' PIM from subslot 0/2 to 0/3 and made
0/2 their second NIM slot. A device saved before keeps Cellular0/2/0,
which free_slots reads as a module in NIM slot 0/2; Validate says so.
"""

from __future__ import annotations

from netplanner.app.validation import Severity, validate
from netplanner.domain.catalog import (
    find_template,
    load_catalog,
    misplaced_ports,
    modules_for,
)
from netplanner.domain.entities import Device, DeviceType, Interface
from netplanner.domain.model import NetworkPlan

TWO_RU = "Cisco/C8300-2N2S-6T"


def _module(host, model):
    return next(m for m in modules_for(host.manufacturer, host.model) if m.model == model)


def _device(key: str, extra: list[Interface], name: str = "edge1") -> Device:
    host = find_template(key)
    assert host is not None
    return Device(
        name=name, device_type=host.device_type, manufacturer=host.manufacturer,
        device_model=host.model, interfaces=host.build_interfaces() + extra,
    )


def _slot_issues(plan: NetworkPlan) -> list[str]:
    return [i.message for i in validate(plan) if "fit the module again" in i.message]


def test_a_pim_left_in_the_old_slot_is_flagged():
    host = find_template(TWO_RU)
    stale = _module(host, "P-5GS6-GL").build_interfaces("0/2")  # where #109 moved it from
    plan = NetworkPlan("p")
    plan.add_device(_device(TWO_RU, stale))
    [message] = _slot_issues(plan)
    assert message == (
        "Interface 'Cellular0/2/0' on 'edge1' is in slot 0/2, which takes NIM "
        "modules, but only PIM modules name a port like that: remove it and fit "
        "the module again"
    )
    assert [i.severity for i in validate(plan) if i.message == message] == [Severity.WARNING]


def test_modules_in_their_own_slots_are_not_flagged():
    host = find_template(TWO_RU)
    fitted = (_module(host, "P-5GS6-GL").build_interfaces("0/3")
              + _module(host, "C-NIM-4X").build_interfaces("0/2"))
    plan = NetworkPlan("p")
    plan.add_device(_device(TWO_RU, fitted))
    assert _slot_issues(plan) == []


def test_a_port_no_module_names_is_left_alone():
    """Typed by hand: nothing says which module it belongs to."""
    plan = NetworkPlan("p")
    plan.add_device(_device(TWO_RU, [Interface(name="Tunnel0/2/9", max_speed_mbps=None)]))
    assert _slot_issues(plan) == []


def test_devices_without_slots_or_a_template_are_skipped():
    plan = NetworkPlan("p")
    plan.add_device(Device(name="plain", device_type=DeviceType.ROUTER))
    unknown = Device(name="gone", device_type=DeviceType.ROUTER, manufacturer="Cisco",
                     device_model="NO-SUCH-MODEL",
                     interfaces=[Interface(name="Cellular0/2/0", max_speed_mbps=None)])
    plan.add_device(unknown)
    no_slots = next(t for t in load_catalog() if not t.module_slots)
    plan.add_device(_device(no_slots.key, [], name="fixed"))
    assert _slot_issues(plan) == []


def test_no_catalog_module_is_flagged_in_a_slot_of_its_own_kind():
    """Every module the catalog lists, fitted in every slot of its kind on
    every host it fits, reads as in place: the check can't cry wolf."""
    checked = 0
    for host in load_catalog():
        for module in modules_for(host.manufacturer, host.model):
            for slot in host.module_slots:
                if slot.kind == module.kind:
                    ports = host.build_interfaces() + module.build_interfaces(slot.id)
                    assert misplaced_ports(host, ports) == [], (host.model, module.model, slot.id)
                    checked += 1
    assert checked > 100
