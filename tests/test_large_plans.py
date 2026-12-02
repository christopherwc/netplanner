"""Large plans: work that should grow with the plan, not with its square.

Each test counts the calls a slow path would make, rather than timing
anything, so a return to a pairwise scan fails here without the test
being at the mercy of a busy machine.
"""

from __future__ import annotations

import random
from ipaddress import IPv4Network
from unittest.mock import patch

from netplanner.app.validation import (
    Issue,
    Severity,
    _check_enclosure_bays,
    _check_overlapping_subnets,
)
from netplanner.domain.catalog import find_template, nodes_for
from netplanner.domain.entities import Device, DeviceType, Interface, Subnet
from netplanner.domain.model import NetworkPlan
from netplanner.export.vlans import plan_vlan_usage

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
    rnd = random.Random(seed)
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
    """A device name that counts how often it is compared for equality."""

    compared = 0

    def __eq__(self, other):
        _Name.compared += 1
        return str.__eq__(self, other)

    __hash__ = str.__hash__


def test_vlan_legend_lists_devices_without_rescanning_the_list():
    """3000 devices on one VLAN: checking each against the names listed
    so far compares 4.5 million pairs."""
    plan = NetworkPlan()
    for i in range(3000):
        plan.add_device(Device(name=_Name(f"d{i}"), interfaces=[Interface(name="e0")]))
    plan.add_device(Device(name=_Name("d0"), interfaces=[Interface(name="e0")]))
    _Name.compared = 0
    (usage,) = plan_vlan_usage(plan)
    assert _Name.compared < 10_000
    assert usage.device_names == [f"d{i}" for i in range(3000)]
    assert usage.native_on == [*(f"d{i}" for i in range(3000)), "d0"]
    assert (usage.access_interfaces, usage.device_count) == (3001, 3000)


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
