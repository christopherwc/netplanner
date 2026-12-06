"""A module's ports left in a slot the catalog has since given another
kind (#319).

#109 made the C8300 2RU models' subslot 0/2, their PIM slot until then,
the second NIM slot, and moved the PIM to 0/3. A device saved before
keeps Cellular0/2/0, which free_slots reads as a module in NIM slot
0/2. Those models record "former_module_slots": ["0/2:pim"], and
Validate names the ports still there.
"""

from __future__ import annotations

import pytest

from netplanner.app.validation import Severity, validate
from netplanner.checks import CheckError
from netplanner.domain.catalog import (
    _check_former_slots,
    find_template,
    load_catalog,
    modules_for,
    stale_module_ports,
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


def _slot_issues(*devices: Device) -> list[str]:
    plan = NetworkPlan("p")
    for device in devices:
        plan.add_device(device)
    return [i.message for i in validate(plan) if " still has " in i.message]


def _port(name: str) -> Interface:
    return Interface(name=name, max_speed_mbps=None)


def test_the_2ru_models_record_their_old_pim_slot():
    for key in (TWO_RU, "Cisco/C8300-2N2S-4T2X"):
        host = find_template(key)
        assert [(s.id, s.kind) for s in host.former_module_slots] == [("0/2", "pim")]
    assert find_template("Cisco/C8300-1N1S-6T").former_module_slots == ()


def test_a_pim_left_in_the_old_slot_is_flagged_once():
    host = find_template(TWO_RU)
    stale = _module(host, "P-5GS6-GL").build_interfaces("0/2")  # where #109 moved it from
    plan = NetworkPlan("p")
    plan.add_device(_device(TWO_RU, stale))
    found = [i for i in validate(plan) if " still has " in i.message]
    assert [(i.severity, i.message) for i in found] == [(
        Severity.WARNING,
        "'edge1' still has PIM port 'Cellular0/2/0' in slot 0/2, which now takes NIM "
        "modules on the Cisco C8300-2N2S-6T: rename it to 'Cellular0/3/0', which keeps "
        "any cable, or remove it and fit the PIM again with Add module",
    )]


def test_a_port_spelled_another_way_still_counts():
    """Matched as config sync matches names: case doesn't hide it."""
    [message] = _slot_issues(_device(TWO_RU, [_port("cellular0/2/0")]))
    assert "'cellular0/2/0'" in message


def test_many_ports_are_listed_short_in_one_warning():
    ports = [_port(f"Cellular0/2/{n}") for n in range(5)]
    host = find_template(TWO_RU)
    with_keys = [p for p in ports if stale_module_ports(host, [p])]
    assert [p.name for p in with_keys] == ["Cellular0/2/0"]  # only the PIM's own port
    # Several matching ports, one warning naming three and counting the rest.
    many = [_port("Cellular0/2/0")] * 5
    [message] = _slot_issues(_device(TWO_RU, many))
    assert "PIM ports 'Cellular0/2/0', 'Cellular0/2/0', 'Cellular0/2/0' and 2 more" in message
    assert "rename them to slot 0/3" in message


def test_what_belongs_in_the_slot_now_is_left_alone():
    host = find_template(TWO_RU)
    fitted = (_module(host, "P-5GS6-GL").build_interfaces("0/3")
              + _module(host, "C-NIM-4X").build_interfaces("0/2"))
    typed = [_port("Tunnel0/2/9"), _port("GigabitEthernet0/2/0")]
    assert _slot_issues(_device(TWO_RU, fitted), _device(TWO_RU, typed, name="edge2")) == []


def test_only_models_with_a_former_slot_are_checked():
    """A PIM's port in a 1RU NIM slot may be a cellular NIM: no record
    says a PIM was ever there, so it isn't flagged."""
    plain = Device(name="plain", device_type=DeviceType.ROUTER)
    unknown = Device(name="gone", device_type=DeviceType.ROUTER, manufacturer="Cisco",
                     device_model="NO-SUCH-MODEL", interfaces=[_port("Cellular0/2/0")])
    one_ru = _device("Cisco/C8300-1N1S-6T", [_port("Cellular0/1/0")], name="small")
    assert _slot_issues(plain, unknown, one_ru) == []


def test_a_named_slot_counts_its_named_ports():
    from netplanner.domain.catalog import _in_slot

    assert _in_slot("ICM 1 Q1", "ICM 1")
    assert not _in_slot("ICM 10 Q1", "ICM 1")
    assert _in_slot("Cellular0/2/0", "0/2") and not _in_slot("Cellular0/20/0", "0/2")


def test_a_former_slot_must_be_a_slot_whose_kind_changed():
    slots = ["0/1:nim", "0/2:nim", "0/3:pim"]
    _check_former_slots({"former_module_slots": ["0/2:pim"]}, slots)
    with pytest.raises(CheckError, match="not one of the model's slots"):
        _check_former_slots({"former_module_slots": ["0/9:pim"]}, slots)
    with pytest.raises(CheckError, match="same kind as it is now"):
        _check_former_slots({"former_module_slots": ["0/2:nim"]}, slots)


def test_every_shipped_former_slot_names_ports_of_its_old_kind():
    """A former slot whose old kind no fitting module has would flag
    nothing: each one listed must be able to catch a stale module."""
    from netplanner.domain.catalog import _module_port_keys

    listed = 0
    for host in load_catalog():
        for former in host.former_module_slots:
            assert _module_port_keys(host.manufacturer, host.model, former.id, former.kind)
            listed += 1
    assert listed == 2


def test_a_slot_holding_anything_else_is_left_alone():
    """Review: a cellular NIM in 0/2 has Cellular0/2/0 and Cellular0/2/1;
    no PIM has the second, so the slot may well hold a NIM."""
    ports = [_port("Cellular0/2/0"), _port("Cellular0/2/1")]
    assert _slot_issues(_device(TWO_RU, ports)) == []


def test_with_the_new_slot_taken_it_only_says_remove():
    """Review: a PIM fitted in 0/3 since leaves no PIM slot to fit one in."""
    [message] = _slot_issues(_device(TWO_RU, [_port("Cellular0/2/0"), _port("Cellular0/3/0")]))
    assert message.endswith(
        "and no PIM slot is free: remove it, moving any cable to a port that stays")


def test_with_more_than_one_free_slot_it_says_fit_again():
    from dataclasses import replace

    from netplanner.app.validation import _stale_slot_message
    from netplanner.domain.catalog import Slot

    host = find_template(TWO_RU)
    roomy = replace(host, module_slots=(*host.module_slots, Slot("0/4", "pim")))
    device = _device(TWO_RU, [_port("Cellular0/2/0")])
    [(former, ports)] = stale_module_ports(roomy, device.interfaces)
    message = _stale_slot_message(device, roomy, former, ports)
    assert message.endswith(
        "remove it and fit the PIM again with Add module, moving any cable to the new port")


def test_renumbering_moves_only_the_slot_part():
    from netplanner.domain.catalog import renumbered

    assert renumbered("Cellular0/2/0", "0/2", "0/3") == "Cellular0/3/0"
    assert renumbered("GigabitEthernet0/2/11", "0/2", "0/3") == "GigabitEthernet0/3/11"
    assert renumbered("ICM 1 Q1", "ICM 1", "ICM 2") == "ICM 2 Q1"


def test_a_former_slot_listed_twice_is_refused():
    with pytest.raises(CheckError, match="listed twice"):
        _check_former_slots({"former_module_slots": ["0/2:pim", "0/2:pim"]},
                            ["0/1:nim", "0/2:nim", "0/3:pim"])
