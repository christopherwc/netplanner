"""#285: a device's loopback counts in Validate's duplicate-IP check."""

from __future__ import annotations

from netplanner.app.validation import Severity, validate
from netplanner.domain.entities import Device, DeviceType, Interface
from netplanner.domain.model import NetworkPlan


def _router(name: str, loopback: str | None = None, *ips: str) -> Device:
    return Device(
        name=name,
        device_type=DeviceType.ROUTER,
        loopback_ip=loopback,
        interfaces=[Interface(name=f"Gig0/{n}", ip_address=ip) for n, ip in enumerate(ips)],
    )


def _duplicates(*devices: Device) -> list[tuple[Severity, str]]:
    plan = NetworkPlan()
    for device in devices:
        plan.add_device(device)
    return [(i.severity, i.message) for i in validate(plan)
            if i.message.startswith("Duplicate IP")]


def test_two_routers_sharing_a_loopback_get_a_warning():
    """Anycast loopbacks are sometimes shared on purpose, so this warns
    rather than fails (review, #285)."""
    assert _duplicates(_router("r1", "10.255.0.1/32"), _router("r2", "10.255.0.1")) == [
        (Severity.WARNING,
         "Duplicate IP 10.255.0.1 on the loopback of 'r2' (also on the loopback of 'r1'); "
         "fine if it is an anycast address shared on purpose")]


def test_a_loopback_that_is_another_devices_port_address_clashes():
    assert _duplicates(_router("r1", None, "10.0.0.1/24"), _router("r2", " 10.0.0.1/32 ")) == [
        (Severity.ERROR, "Duplicate IP 10.0.0.1 on the loopback of 'r2' (also on 'r1')")]


def test_a_port_after_a_loopback_names_the_loopback():
    assert _duplicates(_router("r1", "10.0.0.1/32"), _router("r2", None, "10.0.0.1/24")) == [
        (Severity.ERROR, "Duplicate IP 10.0.0.1 on 'r2' (also on the loopback of 'r1')")]


def test_a_loopback_repeating_its_own_loopback_port_is_fine():
    """A Loopback0 port synced from a config holds the same address as
    the loopback field: one address described twice (review, #285)."""
    assert _duplicates(_router("r1", "10.255.0.1/32", "10.255.0.1/32")) == []


def test_two_ports_of_one_device_still_clash():
    assert _duplicates(_router("r1", None, "10.0.0.1/24", "10.0.0.1/24")) == [
        (Severity.ERROR, "Duplicate IP 10.0.0.1 on 'r1' (also on 'r1')")]


def test_a_port_ip_with_spaces_is_read_like_the_loopback():
    assert _duplicates(_router("r4", None, " 10.0.0.9/24 "), _router("r5", "10.0.0.9")) == [
        (Severity.ERROR, "Duplicate IP 10.0.0.9 on the loopback of 'r5' (also on 'r4')")]


def test_distinct_loopbacks_and_no_loopback_are_fine():
    assert _duplicates(_router("r1", "10.255.0.1/32"), _router("r2", "10.255.0.2/32"),
                       _router("r3"), _router("r4", "   "), _router("r5", None, "  ")) == []


def test_an_unreadable_loopback_is_left_to_its_own_rule():
    plan = NetworkPlan()
    plan.add_device(_router("r1", "not-an-ip"))
    plan.add_device(_router("r2", "not-an-ip"))
    messages = [i.message for i in validate(plan)]
    assert not any(m.startswith("Duplicate IP") for m in messages)
    assert sum(m.startswith("Loopback IP on") for m in messages) == 2
