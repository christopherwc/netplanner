"""Build the conformance corpus: every case's input.netplan and expected.json.

    uv run python tests/conformance/generate.py

Each case below is a function that builds a plan from the domain
classes with literal ids, so the files it writes are the same on every
run and every machine. The plan is written with save_project, read back
with load_project, and the area's result is computed from what was read
back: that is what a port reading input.netplan sees. README.md in this
directory is the specification of the files.

Only synthetic data: names like sw-a, documentation-range addresses
(192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32) and
locally administered MACs.

This file imports only netplanner, never tests: run as a script, its
own directory is first on sys.path, not the repo root.
"""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path

from netplanner.app.validation import validate
from netplanner.domain.catalog import optics
from netplanner.domain.entities import (
    Component,
    Device,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Subnet,
    Transceiver,
    Vlan,
    VlanMode,
)
from netplanner.domain.model import NetworkPlan
from netplanner.export.vlans import plan_vlan_usage
from netplanner.persistence.project_file import load_project, save_project

INPUT = "input.netplan"
EXPECTED = "expected.json"


# ------------------------------------------------------------------ helpers
def port(port_id: str, name: str, **fields) -> Interface:
    return Interface(name=name, id=port_id, **fields)


def device(device_id: str, name: str, *ports: Interface, **fields) -> Device:
    return Device(name=name, id=device_id, interfaces=list(ports), **fields)


def link(link_id: str, a: Device, b: Device, a_port: str | None = None,
         b_port: str | None = None, **fields) -> Link:
    return Link(a_device_id=a.id, b_device_id=b.id, a_interface_id=a_port,
                b_interface_id=b_port, id=link_id, **fields)


def plan_of(plan_id: str, devices: Sequence[Device], links: Sequence[Link] = (),
            subnets: Sequence[Subnet] = (), vlans: Sequence[Vlan] = ()) -> NetworkPlan:
    plan = NetworkPlan(name=plan_id, plan_id=plan_id)
    for s in subnets:
        plan.add_subnet(s)
    for v in vlans:
        plan.add_vlan(v)
    for d in devices:
        plan.add_device(d)
    for lk in links:
        plan.add_link(lk)
    return plan


def module(standard: str) -> Transceiver:
    """The catalog's generic module for an IEEE type, as a fresh snapshot.
    The plan file carries the whole snapshot, so reading it back needs no
    catalog."""
    spec = optics.generic(standard) or optics.find_transceiver(standard)
    if spec is None:
        raise LookupError(f"no {standard} module in optics.json")
    return spec.build()


def pair(plan_id: str, a_ports: tuple[Interface, ...] = (), b_ports: tuple[Interface, ...] = (),
         a_fields: dict | None = None, b_fields: dict | None = None,
         **link_fields) -> NetworkPlan:
    """Two devices, sw-a and sw-b, joined by one link between their first
    ports (or device to device when either has none)."""
    a = device("dev-a", "sw-a", *a_ports, **(a_fields or {}))
    b = device("dev-b", "sw-b", *b_ports, **(b_fields or {}))
    lk = link("lnk-1", a, b, a_ports[0].id if a_ports else None,
              b_ports[0].id if b_ports else None, **link_fields)
    return plan_of(plan_id, [a, b], [lk])


def component(component_id: str, kind: str, model: str, quantity: int = 1,
              **fields) -> Component:
    return Component(kind=kind, model=model, quantity=quantity, id=component_id, **fields)


def chain(plan_id: str, devices: list[Device], **plan_fields) -> NetworkPlan:
    """Devices linked one to the next, device to device, so none is
    isolated and the case shows only the check it is about."""
    links = [link(f"lnk-{n}", a, b) for n, (a, b) in enumerate(pairwise(devices), 1)]
    return plan_of(plan_id, devices, links, **plan_fields)


SR630 = {"manufacturer": "Lenovo", "device_model": "ThinkSystem SR630 V4 (10x 2.5in)",
         "device_type": DeviceType.SERVER}


def sr630(device_id: str, name: str, *parts: Component) -> Device:
    return device(device_id, name, components=list(parts), **SR630)


def cpus(prefix: str, model: str, quantity: int) -> Component:
    return component(f"{prefix}-cpu", "cpu", model, quantity)


def dimms(prefix: str, quantity: int, size: int = 64) -> Component:
    return component(f"{prefix}-mem", "memory", f"{size} GB DDR5-6400 RDIMM", quantity,
                     capacity_gb=size)


# --------------------------------------------------------------- validation
def v_clean() -> NetworkPlan:
    a = device("dev-a", "rtr-1",
               port("if-a1", "ge-0/0/0", ip_address="192.0.2.1/30",
                    mac_address="02:00:00:00:00:01"),
               port("if-a2", "ge-0/0/1"),  # the zero placeholder MAC is never a clash
               loopback_ip="203.0.113.1/32", device_type=DeviceType.ROUTER)
    b = device("dev-b", "rtr-2",
               port("if-b1", "ge-0/0/0", ip_address="192.0.2.2/30",
                    mac_address="02:00:00:00:00:02"),
               port("if-b2", "ge-0/0/1", vlan_mode=VlanMode.TRUNK, trunk_vlans=[10, 20]),
               loopback_ip="203.0.113.2", device_type=DeviceType.ROUTER)
    return plan_of("validation-clean", [a, b], [link("lnk-1", a, b, "if-a1", "if-b1")],
                   subnets=[Subnet("192.0.2.0/30", name="p2p", id="sub-1"),
                            Subnet("198.51.100.0/24", name="lan", id="sub-2")])


def v_duplicate_device_names() -> NetworkPlan:
    # Compared without case or surrounding spaces; a blank name clashes with nothing.
    return chain("validation-duplicate-device-names", [
        device("dev-a", "sw-a"), device("dev-b", " SW-A"), device("dev-c", "sw-c"),
        device("dev-d", ""), device("dev-e", ""),
    ])


def v_duplicate_ip_ports() -> NetworkPlan:
    # Same address, different prefix lengths: the address is what clashes.
    return pair("validation-duplicate-ip-ports",
                (port("if-a1", "eth0", ip_address="192.0.2.10/24"),),
                (port("if-b1", "eth0", ip_address="192.0.2.10/25"),))


def v_duplicate_ip_loopback_and_port() -> NetworkPlan:
    return pair("validation-duplicate-ip-loopback-and-port",
                (port("if-a1", "eth0", ip_address="198.51.100.1/24"),),
                (port("if-b1", "eth0", ip_address="198.51.100.2/24"),),
                b_fields={"loopback_ip": "198.51.100.1/32"})


def v_duplicate_ip_shared_loopbacks() -> NetworkPlan:
    return pair("validation-duplicate-ip-shared-loopbacks",
                a_fields={"loopback_ip": "203.0.113.53/32"},
                b_fields={"loopback_ip": "203.0.113.53/32"})


def v_loopback_repeats_own_port() -> NetworkPlan:
    # A Loopback0 port and the device's loopback field: one address, no issue.
    return pair("validation-loopback-repeats-own-port",
                (port("if-a1", "eth0", ip_address="192.0.2.1/24"),
                 port("if-a2", "Loopback0", ip_address="203.0.113.7/32")),
                (port("if-b1", "eth0", ip_address="192.0.2.2/24"),),
                a_fields={"loopback_ip": "203.0.113.7/32"})


def v_unreadable_ip() -> NetworkPlan:
    return pair("validation-unreadable-ip",
                (port("if-a1", "eth0", ip_address="192.0.2.256/24"),),
                (port("if-b1", "eth0", ip_address="  192.0.2.2/24  "),))


def v_unreadable_loopback() -> NetworkPlan:
    return pair("validation-unreadable-loopback",
                a_fields={"loopback_ip": "203.0.113.300/32"},
                b_fields={"loopback_ip": " 203.0.113.2 "})


def v_duplicate_macs() -> NetworkPlan:
    # Compared without case; the all-zero placeholder is skipped.
    return pair("validation-duplicate-macs",
                (port("if-a1", "eth0", mac_address="02:00:00:00:00:0a"),
                 port("if-a2", "eth1")),
                (port("if-b1", "eth0", mac_address="02:00:00:00:00:0A"),
                 port("if-b2", "eth1")))


def v_isolated_device() -> NetworkPlan:
    a, b, c = device("dev-a", "sw-a"), device("dev-b", "sw-b"), device("dev-c", "ap-1")
    return plan_of("validation-isolated-device", [a, b, c], [link("lnk-1", a, b)])


def v_overlapping_subnets() -> NetworkPlan:
    return chain("validation-overlapping-subnets",
                 [device("dev-a", "sw-a"), device("dev-b", "sw-b")],
                 subnets=[Subnet("198.51.100.0/25", id="sub-1"),
                          Subnet("198.51.100.0/24", id="sub-2"),
                          Subnet("198.51.100.64/26", id="sub-3"),
                          Subnet("203.0.113.0/24", id="sub-4"),
                          Subnet("198.51.100.0/24", id="sub-5")])


def v_invalid_subnets() -> NetworkPlan:
    # The message carries Python's ipaddress error text (see README).
    # Subnets are IPv4 only until Phase 2 adds IPv6.
    return chain("validation-invalid-subnets",
                 [device("dev-a", "sw-a"), device("dev-b", "sw-b")],
                 subnets=[Subnet("192.0.2.1/24", id="sub-1"),
                          Subnet("192.0.2.0/33", id="sub-2"),
                          Subnet("2001:db8::/64", id="sub-3")])


def v_empty_trunk() -> NetworkPlan:
    return pair("validation-empty-trunk",
                (port("if-a1", "uplink", vlan_mode=VlanMode.TRUNK),),
                (port("if-b1", "uplink", vlan_mode=VlanMode.TRUNK, trunk_vlans=[10]),))


def v_module_fit() -> NetworkPlan:
    # An SFP+ cage takes SFP+ and SFP; an unstated cage takes anything.
    return pair("validation-module-fit",
                (port("if-a1", "te1", cage="SFP+", max_speed_mbps=10000,
                      transceiver=module("100GBASE-SR4")),
                 port("if-a2", "te2", cage="SFP+", max_speed_mbps=10000,
                      transceiver=module("1000BASE-SX")),
                 port("if-a3", "te3", transceiver=module("40GBASE-SR4"))),
                (port("if-b1", "hu1", cage="QSFP28", max_speed_mbps=100000,
                      transceiver=module("100GBASE-SR4")),))


def v_link_ports() -> NetworkPlan:
    # lnk-1 names a port sw-a doesn't have; lnk-2 names sw-b's port on sw-a's end.
    a = device("dev-a", "sw-a", port("if-a1", "eth0"))
    b = device("dev-b", "sw-b", port("if-b1", "eth0"), port("if-b2", "eth1"))
    return plan_of("validation-link-ports", [a, b], [
        link("lnk-1", a, b, "if-gone", "if-b1"),
        link("lnk-2", a, b, "if-b2", None),
    ])


def _optic(port_id: str, standard: str, cage: str, rate: int) -> Interface:
    return port(port_id, port_id[3:], cage=cage, max_speed_mbps=rate,
                transceiver=module(standard))


def v_cable_wrong_media() -> NetworkPlan:
    return pair("validation-cable-wrong-media",
                (_optic("if-te1", "10GBASE-SR", "SFP+", 10000),),
                (_optic("if-te2", "10GBASE-SR", "SFP+", 10000),),
                link_type=LinkType.FIBER, cable="cat6a")


def v_cable_not_rated() -> NetworkPlan:
    # 25GBASE-SR states no reach on OM1 or OM2.
    return pair("validation-cable-not-rated",
                (_optic("if-tw1", "25GBASE-SR", "SFP28", 25000),),
                (_optic("if-tw2", "25GBASE-SR", "SFP28", 25000),),
                link_type=LinkType.FIBER, cable="om2")


def v_cable_too_long() -> NetworkPlan:
    # 10GBASE-SR reaches 400 m on OM4. The B end's RJ45 1G port is a
    # 1000BASE-T PHY: copper, so the OM4 cable is wrong for it too.
    return pair("validation-cable-too-long",
                (_optic("if-te1", "10GBASE-SR", "SFP+", 10000),),
                (port("if-ge1", "ge1", cage="RJ45", max_speed_mbps=1000),),
                link_type=LinkType.FIBER, cable="om4", length_m=450.5)


def v_cable_rated_on_a_lower_grade() -> NetworkPlan:
    # This part states reach on OM3 and OM4 only, so over OM5 it is held
    # to its OM4 figure, 100 m: lnk-1 fits, lnk-2 is too long.
    sr8 = "Cisco/QDD-400G-SR8-S"
    a = device("dev-a", "sw-a", _optic("if-fo1", sr8, "QSFP-DD", 400000),
               _optic("if-fo2", sr8, "QSFP-DD", 400000))
    b = device("dev-b", "sw-b", _optic("if-fo3", sr8, "QSFP-DD", 400000),
               _optic("if-fo4", sr8, "QSFP-DD", 400000))
    return plan_of("validation-cable-rated-on-a-lower-grade", [a, b], [
        link("lnk-1", a, b, "if-fo1", "if-fo3", link_type=LinkType.FIBER, cable="om5",
             length_m=100),
        link("lnk-2", a, b, "if-fo2", "if-fo4", link_type=LinkType.FIBER, cable="om5",
             length_m=120),
    ])


def v_ends_different_media() -> NetworkPlan:
    return pair("validation-ends-different-media",
                (_optic("if-te1", "10GBASE-SR", "SFP+", 10000),),
                (_optic("if-te2", "10GBASE-LR", "SFP+", 10000),),
                link_type=LinkType.FIBER)


def v_ends_different_standards() -> NetworkPlan:
    return pair("validation-ends-different-standards",
                (_optic("if-te1", "10GBASE-SR", "SFP+", 10000),),
                (_optic("if-gi1", "1000BASE-SX", "SFP", 1000),),
                link_type=LinkType.FIBER, cable="om3", length_m=100)


def v_copper_ends_different_rates() -> NetworkPlan:
    # BASE-T ends of different rates negotiate down: no issue.
    return pair("validation-copper-ends-different-rates",
                (port("if-a1", "ge1", cage="RJ45", max_speed_mbps=1000),),
                (port("if-b1", "xe1", cage="RJ45", max_speed_mbps=10000),),
                cable="cat6a", length_m=40)


def v_drawn_media() -> NetworkPlan:
    # Only Ethernet and Fiber line styles are compared with the cable.
    a, b = device("dev-a", "sw-a"), device("dev-b", "sw-b")
    return plan_of("validation-drawn-media", [a, b], [
        link("lnk-1", a, b, link_type=LinkType.ETHERNET, cable="om4"),
        link("lnk-2", b, a, link_type=LinkType.FIBER, cable="cat6"),
        link("lnk-3", a, b, link_type=LinkType.WAN, cable="os2"),
        link("lnk-4", a, b, link_type=LinkType.FIBER, cable="os2"),
        link("lnk-5", a, b, link_type=LinkType.ETHERNET, cable="dac"),
    ])


def v_server_mixed_parts() -> NetworkPlan:
    srv = sr630("dev-srv", "srv-1",
                component("srv-cpu1", "cpu", "Xeon 6 6503P"),
                component("srv-cpu2", "cpu", "Xeon 6 6505P"),
                component("srv-mem1", "memory", "32 GB DDR5-6400 RDIMM", 8, capacity_gb=32),
                component("srv-mem2", "memory", "64 GB DDR5-6400 RDIMM", 8, capacity_gb=64),
                component("srv-psu1", "psu", "PSU-A"),
                component("srv-psu2", "psu", "PSU-B"))
    return chain("validation-server-mixed-parts", [srv, device("dev-sw", "sw-a")])


def v_server_cpu_limits() -> NetworkPlan:
    one_socket = sr630("dev-srv1", "srv-1", cpus("srv1", "Xeon 6 6511P", 2), dimms("srv1", 16))
    hot = device("dev-srv2", "srv-2", components=[cpus("srv2", "Xeon Gold 6530", 1)],
                 manufacturer="Dell", device_model="PowerEdge T560 (8x 3.5in)",
                 device_type=DeviceType.SERVER)
    # No template behind it: nothing to check against.
    custom = device("dev-srv3", "srv-3", components=[cpus("srv3", "Xeon 6 6511P", 2)],
                    device_model="custom build", device_type=DeviceType.SERVER)
    return chain("validation-server-cpu-limits", [one_socket, hot, custom])


def v_server_memory_population() -> NetworkPlan:
    return chain("validation-server-memory-population", [
        sr630("dev-srv1", "srv-1", dimms("srv1", 8)),
        sr630("dev-srv2", "srv-2", cpus("srv2", "Xeon 6 6503P", 1), dimms("srv2", 24)),
        sr630("dev-srv3", "srv-3", cpus("srv3", "Xeon 6 6503P", 2), dimms("srv3", 9)),
        sr630("dev-srv4", "srv-4", cpus("srv4", "Xeon 6 6503P", 2), dimms("srv4", 12)),
        sr630("dev-srv5", "srv-5", cpus("srv5", "Xeon 6 6503P", 2), dimms("srv5", 32)),
        sr630("dev-srv6", "srv-6", cpus("srv6", "Xeon 6 6503P", 2), dimms("srv6", 16)),
    ])


def v_server_drives() -> NetworkPlan:
    srv = sr630("dev-srv1", "srv-1",
                component("srv1-d1", "drive", "Drive-E1", form="E1.S"),
                component("srv1-d2", "drive", "Drive-NoForm"),
                component("srv1-d3", "drive", "Drive-OK", form="2.5in"))
    nvme = device("dev-srv2", "srv-2",
                  components=[component("srv2-d1", "drive", "SATA SSD", form="2.5in",
                                        detail="960 GB SATA"),
                              component("srv2-d2", "drive", "Fast SSD", form="2.5in",
                                        detail="3.84 TB NVMe")],
                  manufacturer="HPE", device_model="Synergy 480 Gen12 (4 SFF NVMe)",
                  device_type=DeviceType.SERVER)
    diskless = device("dev-srv3", "srv-3",
                      components=[component("srv3-d1", "drive", "Boot SSD", form="2.5in")],
                      manufacturer="HPE", device_model="Synergy 480 Gen12 (drive-less)",
                      device_type=DeviceType.SERVER)
    return chain("validation-server-drives", [srv, nvme, diskless])


def v_enclosure_bays() -> NetworkPlan:
    enc = device("dev-enc", "enc-1", manufacturer="Supermicro", device_model="SBE-610J",
                 device_type=DeviceType.ENCLOSURE)
    node = {"manufacturer": "Supermicro", "device_model": "SBI-612B-1C2N",
            "device_type": DeviceType.SERVER, "enclosure_id": "dev-enc"}
    lenovo = {"manufacturer": "Lenovo",
              "device_model": "ThinkSystem SD535 V3 (Standard Air Cooled)",
              "device_type": DeviceType.SERVER, "enclosure_id": "dev-enc"}
    bare = device("dev-box", "box-1", device_type=DeviceType.ENCLOSURE)
    return chain("validation-enclosure-bays", [
        enc,
        device("dev-n1", "node-1", enclosure_bay="Bay 1", **node),
        device("dev-n2", "node-2", enclosure_bay="Bay 1", **node),
        device("dev-n3", "node-3", enclosure_bay="Bay 42", **node),
        device("dev-n4", "node-4", enclosure_bay="Bay 2", **lenovo),
        device("dev-n5", "node-5", **node),
        bare,
        device("dev-n6", "node-6", device_type=DeviceType.SERVER, enclosure_id="dev-box"),
        device("dev-n7", "node-7", device_type=DeviceType.SERVER, enclosure_id="dev-box"),
    ])


# ------------------------------------------------------------------- speeds
def _rate(port_id: str, rate: float | None, **fields) -> Interface:
    return port(port_id, port_id[3:], max_speed_mbps=rate, **fields)


def _speed_pairs(plan_id: str, *rates: tuple[float | None, float | None],
                 **link_fields) -> NetworkPlan:
    """One link per pair of rates, each between its own two devices."""
    devices, links = [], []
    for n, (a_rate, b_rate) in enumerate(rates, 1):
        a = device(f"dev-{n}a", f"sw-{n}a", _rate(f"if-{n}a", a_rate))
        b = device(f"dev-{n}b", f"sw-{n}b", _rate(f"if-{n}b", b_rate))
        devices += [a, b]
        links.append(link(f"lnk-{n}", a, b, f"if-{n}a", f"if-{n}b", **link_fields))
    return plan_of(plan_id, devices, links)


def s_equal_rates() -> NetworkPlan:
    return _speed_pairs("speeds-equal-rates", (1000, 1000), (10000, 10000), (100, 100))


def s_slower_end_wins() -> NetworkPlan:
    return _speed_pairs("speeds-slower-end-wins", (10000, 1000), (100, 25000),
                        (400000, 100000))


def s_fractional_rates() -> NetworkPlan:
    # A T1 is 1.544 Mbps, an E1 2.048.
    return _speed_pairs("speeds-fractional-rates", (1.544, 1.544), (2.048, 1000),
                        (1.544, 2.048), (0.064, 1.544))


def s_one_end_unknown() -> NetworkPlan:
    # A radio whose rate nobody measured: ignored, not treated as 0.
    return _speed_pairs("speeds-one-end-unknown", (None, 1000), (450, None))


def s_both_ends_unknown() -> NetworkPlan:
    return _speed_pairs("speeds-both-ends-unknown", (None, None))


def s_zero_rate() -> NetworkPlan:
    # 0 is a rate, not "unset".
    return _speed_pairs("speeds-zero-rate", (0, 1000), (0, None))


def s_modules() -> NetworkPlan:
    a = device("dev-a", "sw-a",
               # A 1G module in a 10G cage caps the port at 1G.
               _rate("if-a1", 10000, cage="SFP+", transceiver=module("1000BASE-SX")),
               # A faster module never raises the port.
               _rate("if-a2", 1000, cage="SFP+", transceiver=module("10GBASE-SR")),
               # A port with no rate of its own takes the module's.
               _rate("if-a3", None, cage="QSFP28", transceiver=module("100GBASE-SR4")))
    b = device("dev-b", "sw-b", _rate("if-b1", 10000, cage="SFP+",
                                      transceiver=module("10GBASE-SR")),
               _rate("if-b2", 10000, cage="SFP+", transceiver=module("10GBASE-SR")),
               _rate("if-b3", None))
    return plan_of("speeds-modules", [a, b], [
        link("lnk-1", a, b, "if-a1", "if-b1", link_type=LinkType.FIBER),
        link("lnk-2", a, b, "if-a2", "if-b2", link_type=LinkType.FIBER),
        link("lnk-3", a, b, "if-a3", "if-b3", link_type=LinkType.FIBER),
    ])


def s_unresolved_ends() -> NetworkPlan:
    # No port ids (None, or ""), a port that is gone, and a port id
    # that exists only on the other device: each such end is unknown.
    a = device("dev-a", "sw-a", _rate("if-a1", 1000))
    b = device("dev-b", "sw-b", _rate("if-b1", 100))
    return plan_of("speeds-unresolved-ends", [a, b], [
        link("lnk-1", a, b),
        link("lnk-2", a, b, "", ""),
        link("lnk-3", a, b, "if-gone", "if-b1"),
        link("lnk-4", a, b, "if-b1", None),
        link("lnk-5", a, b, "if-a1", "if-a1"),
    ])


def s_stored_figures() -> NetworkPlan:
    # Auto links take the derived speed; hand-set figures stay as stored.
    a = device("dev-a", "sw-a", _rate("if-a1", 1000), _rate("if-a2", 1000),
               _rate("if-a3", 1000), _rate("if-a4", None))
    b = device("dev-b", "sw-b", _rate("if-b1", 1000), _rate("if-b2", 1000),
               _rate("if-b3", 1000), _rate("if-b4", None))
    return plan_of("speeds-stored-figures", [a, b], [
        link("lnk-1", a, b, "if-a1", "if-b1", bandwidth_mbps=50, bandwidth_auto=False),
        link("lnk-2", a, b, "if-a2", "if-b2", bandwidth_mbps=None, bandwidth_auto=False),
        link("lnk-3", a, b, "if-a3", "if-b3", bandwidth_mbps=10000, bandwidth_auto=True),
        link("lnk-4", a, b, "if-a4", "if-b4", bandwidth_mbps=1.544, bandwidth_auto=True),
        link("lnk-5", a, b, "if-a4", "if-b4", bandwidth_mbps=1.544, bandwidth_auto=False),
    ])


def s_terminal_with_rate() -> NetworkPlan:
    # The terminal flag is not consulted: a terminal with a rate negotiates with it.
    a = device("dev-a", "panel-1", port("if-a1", "rs485", terminal=True, max_speed_mbps=None),
               port("if-a2", "console", terminal=True, max_speed_mbps=0.0096))
    b = device("dev-b", "sw-b", _rate("if-b1", 1000), _rate("if-b2", 1000))
    return plan_of("speeds-terminal-with-rate", [a, b], [
        link("lnk-1", a, b, "if-a1", "if-b1", link_type=LinkType.SERIAL),
        link("lnk-2", a, b, "if-a2", "if-b2", link_type=LinkType.SERIAL),
    ])


def s_link_order() -> NetworkPlan:
    # Behaviour reference 1.6: devices A, B, C; links B-C, A-B, B-C, C-A
    # are listed A-B, C-A, B-C, B-C.
    a = device("dev-a", "sw-a", _rate("if-a1", 1000), _rate("if-a2", 10000))
    b = device("dev-b", "sw-b", _rate("if-b1", 1000), _rate("if-b2", 100), _rate("if-b3", 10))
    c = device("dev-c", "sw-c", _rate("if-c1", 100), _rate("if-c2", 10), _rate("if-c3", 2500))
    plan = plan_of("speeds-link-order", [a, b, c])
    for lk in (link("lnk-bc1", b, c, "if-b2", "if-c1"), link("lnk-ab", a, b, "if-a1", "if-b1"),
               link("lnk-bc2", b, c, "if-b3", "if-c2"), link("lnk-ca", c, a, "if-c3", "if-a2")):
        plan.add_link(lk)
    return plan


# -------------------------------------------------------------- VLAN legend
def l_access_and_trunk() -> NetworkPlan:
    sw = device("dev-sw", "sw-a",
                port("if-1", "ge1", access_vlan=10), port("if-2", "ge2", access_vlan=20),
                port("if-3", "ge3", access_vlan=10),
                port("if-4", "xe1", vlan_mode=VlanMode.TRUNK, trunk_vlans=[30, 10, 20]),
                device_type=DeviceType.SWITCH)
    host = device("dev-h", "host-1", port("if-5", "eth0", access_vlan=30),
                  # Trunk fields are ignored on an access port, and the reverse.
                  port("if-6", "eth1", access_vlan=40, trunk_vlans=[50]),
                  port("if-7", "eth2", vlan_mode=VlanMode.TRUNK, access_vlan=60),
                  device_type=DeviceType.SERVER)
    return plan_of("vlan-legend-access-and-trunk", [sw, host])


def l_native_vlans() -> NetworkPlan:
    return plan_of("vlan-legend-native-vlans", [
        device("dev-a", "sw-a", port("if-a1", "ge1", access_vlan=99), native_vlan=99),
        device("dev-b", "sw-b", port("if-b1", "ge1", access_vlan=10), native_vlan=99),
        device("dev-c", "rtr-1", port("if-c1", "ge1", access_vlan=10)),
    ])


def l_catalog_names() -> NetworkPlan:
    # A named VLAN in use, and one named in the catalog but on no port.
    return plan_of("vlan-legend-catalog-names", [
        device("dev-a", "sw-a", port("if-a1", "ge1", access_vlan=10)),
    ], vlans=[Vlan(10, "Servers", id="vlan-10"), Vlan(4000, "Spare", id="vlan-4000"),
              Vlan(1, "Default", id="vlan-1")])


def l_terminals() -> NetworkPlan:
    # Terminals carry no VLAN, whatever their fields hold.
    panel = device("dev-p", "panel-1",
                   port("if-p1", "eth0", access_vlan=30),
                   port("if-p2", "reader-1", terminal=True, max_speed_mbps=None,
                        access_vlan=77),
                   port("if-p3", "input-1", terminal=True, max_speed_mbps=None,
                        vlan_mode=VlanMode.TRUNK, trunk_vlans=[78]),
                   native_vlan=30, device_type=DeviceType.ACCESS_CONTROL_PANEL)
    return plan_of("vlan-legend-terminals", [panel])


def l_off_network_devices() -> NetworkPlan:
    # A device with only terminals is off the network: its native VLAN
    # is left out. A device with no ports at all still counts as on it.
    reader = device("dev-r", "reader-1",
                    port("if-r1", "wiegand", terminal=True, max_speed_mbps=None),
                    native_vlan=88, device_type=DeviceType.CARD_READER)
    bare = device("dev-x", "box-1", native_vlan=89)
    return plan_of("vlan-legend-off-network-devices", [reader, bare])


def l_device_listed_once() -> NetworkPlan:
    # Two ports and the native VLAN on one device: one device name.
    return plan_of("vlan-legend-device-listed-once", [
        device("dev-a", "sw-a", port("if-a1", "ge1", access_vlan=5),
               port("if-a2", "ge2", vlan_mode=VlanMode.TRUNK, trunk_vlans=[5]), native_vlan=5),
        device("dev-b", "sw-b", port("if-b1", "ge1", access_vlan=5)),
    ])


def l_same_name_devices() -> NetworkPlan:
    # Two devices that share a name.
    return plan_of("vlan-legend-same-name-devices", [
        device("dev-a", "sw-a", port("if-a1", "ge1", access_vlan=10)),
        device("dev-b", "sw-a", port("if-b1", "ge1", access_vlan=10)),
    ])


SAME_NAME_DEVICES = (
    "device_names lists each name once, so two devices that share a name "
    "count as one device, while native_on lists both: VLAN 1 reads as one "
    "device with the native VLAN on two. A port should count devices, not "
    "names."
)


# -------------------------------------------------------------------- areas
def validation_result(plan: NetworkPlan) -> dict:
    return {"issues": [{"severity": i.severity.value, "message": i.message,
                        "device_id": i.device_id} for i in validate(plan)]}


def speeds_result(plan: NetworkPlan) -> dict:
    derived = {lk.id: plan.derived_link_speed(lk) for lk in plan.links}
    plan.recompute_auto_link_speeds()
    return {"links": [{"id": lk.id, "derived_mbps": derived[lk.id],
                       "bandwidth_mbps": lk.bandwidth_mbps,
                       "bandwidth_auto": lk.bandwidth_auto} for lk in plan.links]}


def vlan_legend_result(plan: NetworkPlan) -> dict:
    return {"vlans": [asdict(usage) for usage in plan_vlan_usage(plan)]}


# Each area: how a result is computed, and its cases. A case is a plan
# builder, or (builder, known_difference text) for a recorded result
# that is a known bug a port must not reproduce.
Case = Callable[[], NetworkPlan] | tuple[Callable[[], NetworkPlan], str]

AREAS: dict[str, tuple[Callable[[NetworkPlan], dict], dict[str, Case]]] = {
    "validation": (validation_result, {
        "clean": v_clean,
        "duplicate_device_names": v_duplicate_device_names,
        "duplicate_ip_ports": v_duplicate_ip_ports,
        "duplicate_ip_loopback_and_port": v_duplicate_ip_loopback_and_port,
        "duplicate_ip_shared_loopbacks": v_duplicate_ip_shared_loopbacks,
        "loopback_repeats_own_port": v_loopback_repeats_own_port,
        "unreadable_ip": v_unreadable_ip,
        "unreadable_loopback": v_unreadable_loopback,
        "duplicate_macs": v_duplicate_macs,
        "isolated_device": v_isolated_device,
        "overlapping_subnets": v_overlapping_subnets,
        "invalid_subnets": v_invalid_subnets,
        "empty_trunk": v_empty_trunk,
        "module_fit": v_module_fit,
        "link_ports": v_link_ports,
        "cable_wrong_media": v_cable_wrong_media,
        "cable_not_rated": v_cable_not_rated,
        "cable_too_long": v_cable_too_long,
        "cable_rated_on_a_lower_grade": v_cable_rated_on_a_lower_grade,
        "ends_different_media": v_ends_different_media,
        "ends_different_standards": v_ends_different_standards,
        "copper_ends_different_rates": v_copper_ends_different_rates,
        "drawn_media": v_drawn_media,
        "server_mixed_parts": v_server_mixed_parts,
        "server_cpu_limits": v_server_cpu_limits,
        "server_memory_population": v_server_memory_population,
        "server_drives": v_server_drives,
        "enclosure_bays": v_enclosure_bays,
    }),
    "speeds": (speeds_result, {
        "equal_rates": s_equal_rates,
        "slower_end_wins": s_slower_end_wins,
        "fractional_rates": s_fractional_rates,
        "one_end_unknown": s_one_end_unknown,
        "both_ends_unknown": s_both_ends_unknown,
        "zero_rate": s_zero_rate,
        "modules": s_modules,
        "unresolved_ends": s_unresolved_ends,
        "stored_figures": s_stored_figures,
        "terminal_with_rate": s_terminal_with_rate,
        "link_order": s_link_order,
    }),
    "vlan_legend": (vlan_legend_result, {
        "access_and_trunk": l_access_and_trunk,
        "native_vlans": l_native_vlans,
        "catalog_names": l_catalog_names,
        "terminals": l_terminals,
        "off_network_devices": l_off_network_devices,
        "device_listed_once": l_device_listed_once,
        "same_name_devices": (l_same_name_devices, SAME_NAME_DEVICES),
    }),
}


def expected_text(result: dict) -> str:
    """How every expected.json is written: sorted keys, indent 2, a final newline."""
    return json.dumps(result, sort_keys=True, indent=2) + "\n"


def build(root: Path) -> None:
    """Write every case under `root`, as <area>/<case>/{input.netplan,expected.json}."""
    for area, (compute, cases) in AREAS.items():
        for name, case in cases.items():
            builder, note = case if isinstance(case, tuple) else (case, None)
            directory = root / area / name
            directory.mkdir(parents=True, exist_ok=True)
            save_project(builder(), directory / INPUT)
            result = compute(load_project(directory / INPUT))
            if note is not None:
                result["known_difference"] = note
            (directory / EXPECTED).write_text(expected_text(result), encoding="utf-8")


def main() -> None:
    root = Path(__file__).resolve().parent
    # Start each area afresh, so a case removed from AREAS leaves no files behind.
    for area in AREAS:
        shutil.rmtree(root / area, ignore_errors=True)
    build(root)
    count = sum(len(cases) for _, cases in AREAS.values())
    sys.stdout.write(f"Wrote {count} cases under {root.name}/\n")


if __name__ == "__main__":
    main()
