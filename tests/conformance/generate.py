"""Build the conformance corpus: every case's input.netplan and expected.json,
and each exports case's expected.png and expected.pdf.

    uv run python tests/conformance/generate.py

Most cases below are functions that build a plan from the domain
classes with literal ids, so the files written are the same on every
run and every machine; the plan is written with save_project. A few are
literal .netplan text, for plans save_project can't write. Either way
the input is read back with load_project, and the area's result is
computed from what was read back: that is what a port reading
input.netplan sees. README.md in this directory is the specification
of the files.

Only synthetic data: names like sw-a, documentation-range addresses
(192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24, 2001:db8::/32) and
locally administered MACs.

This file imports netplanner and reportlab's settings, never tests: run as a script, its
own directory is first on sys.path, not the repo root.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path

from reportlab import rl_config

from netplanner.app.validation import validate
from netplanner.domain.catalog import optics
from netplanner.domain.config_interfaces import (
    ParsedInterface,
    mirror_interfaces,
    parse_interfaces,
    sync_outcome,
)
from netplanner.domain.entities import (
    Component,
    ConfigFile,
    ConfigFormat,
    Device,
    DeviceStatus,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Site,
    Subnet,
    TextBox,
    Transceiver,
    Underlay,
    Vlan,
    VlanMode,
)
from netplanner.domain.model import NetworkPlan
from netplanner.export.pdf_exporter import export_pdf
from netplanner.export.png_exporter import export_png
from netplanner.export.vlans import plan_vlan_usage
from netplanner.persistence.project_file import load_project, save_project

INPUT = "input.netplan"
EXPECTED = "expected.json"
# The exports area's goldens, beside its input.netplan and expected.json.
EXPECTED_PNG = "expected.png"
EXPECTED_PDF = "expected.pdf"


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
    # Compared without case or surrounding spaces; a blank name clashes
    # with nothing. Two groups, interleaved: issues come group by group,
    # in the order each name first appears, then in plan order.
    return chain("validation-duplicate-device-names", [
        device("dev-a", "sw-a"), device("dev-b", "rtr-1"), device("dev-c", " SW-A"),
        device("dev-d", "RTR-1"), device("dev-e", "sw-c"), device("dev-f", "sw-a"),
        device("dev-g", ""), device("dev-h", ""),
    ])


def v_duplicate_device_names_normalised() -> NetworkPlan:
    # The name key is NFKC, then strip() (all Unicode whitespace), then
    # casefold. Fullwidth "sw-a" (written as escapes, so this source stays
    # ASCII) and a name padded with a no-break space and an em space all
    # key to "sw-a". Names that are only whitespace key to "" and are
    # skipped. The message quotes each name as stored.
    return chain("validation-duplicate-device-names-normalised", [
        device("dev-a", "SW-A"), device("dev-b", "sw-a"),
        device("dev-c", "\uff53\uff57-\uff41"), device("dev-d", "\u00a0sw-a\u2003"),
        device("dev-e", "   "), device("dev-f", "\u3000"),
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


def v_ip_address_forms() -> NetworkPlan:
    # Python's ip_interface: a netmask after the slash, no prefix at all,
    # and IPv6 in any spelling are readable; messages name the address
    # in its normalised form. A leading zero in an IPv4 octet is not.
    return pair("validation-ip-address-forms",
                (port("if-a1", "eth0", ip_address="192.0.2.5/255.255.255.0"),
                 port("if-a2", "eth1", ip_address="2001:DB8:0:0::1/64"),
                 port("if-a3", "eth2", ip_address="192.0.2.010/24")),
                (port("if-b1", "eth0", ip_address="192.0.2.5"),
                 port("if-b2", "eth1", ip_address="2001:db8::0:1")))


def v_unreadable_ip() -> NetworkPlan:
    return pair("validation-unreadable-ip",
                (port("if-a1", "eth0", ip_address="192.0.2.256/24"),),
                (port("if-b1", "eth0", ip_address="  192.0.2.2/24  "),))


def v_unreadable_loopback() -> NetworkPlan:
    return pair("validation-unreadable-loopback",
                a_fields={"loopback_ip": "203.0.113.300/32"},
                b_fields={"loopback_ip": " 203.0.113.2 "})


def v_duplicate_macs() -> NetworkPlan:
    # A readable MAC is compared by its digits, so one address written
    # two ways clashes; the message shows the later text stripped and
    # upper-cased. The all-zero placeholder is skipped in any form.
    return pair("validation-duplicate-macs",
                (port("if-a1", "eth0", mac_address="02:00:00:00:00:0a"),
                 port("if-a2", "eth1"),
                 port("if-a3", "eth2", mac_address="0200.0000.0b0b"),
                 port("if-a4", "eth3", mac_address="0000.0000.0000")),
                (port("if-b1", "eth0", mac_address=" 02-00-00-00-00-0A "),
                 port("if-b2", "eth1", mac_address="02:00:00:00:0b:0b"),
                 port("if-b3", "eth2", mac_address="00-00-00-00-00-00")))


def v_unreadable_macs() -> NetworkPlan:
    # An unreadable MAC is reported, and still compared by its text
    # (stripped, upper-cased): the same text twice is a duplicate too.
    return pair("validation-unreadable-macs",
                (port("if-a1", "eth0", mac_address="02:00:00:00:00"),),
                (port("if-b1", "eth0", mac_address="02:00:00:00:00 "),
                 port("if-b2", "eth1", mac_address="not-a-mac")))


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


def v_subnet_forms() -> NetworkPlan:
    # Python's IPv4Network reads a netmask or a hostmask after the slash,
    # and a bare address as a /32. An overlap names each subnet as typed.
    return chain("validation-subnet-forms",
                 [device("dev-a", "sw-a"), device("dev-b", "sw-b")],
                 subnets=[Subnet("198.51.100.0/255.255.255.0", id="sub-1"),
                          Subnet("198.51.100.0/0.0.0.127", id="sub-2"),
                          Subnet("198.51.100.200", id="sub-3"),
                          Subnet("203.0.113.0/24", id="sub-4")])


def v_subnets_invalid_and_overlapping() -> NetworkPlan:
    # Every invalid subnet is reported before any overlap, whatever the
    # plan order; overlaps are pairs of the valid ones, earlier first.
    return chain("validation-subnets-invalid-and-overlapping",
                 [device("dev-a", "sw-a"), device("dev-b", "sw-b")],
                 subnets=[Subnet("203.0.113.0/25", id="sub-1"),
                          Subnet("203.0.113.0/24", id="sub-2"),
                          Subnet("192.0.2.0/24x", id="sub-3"),
                          Subnet("203.0.113.128/25", id="sub-4"),
                          Subnet("192.0.02.0/24", id="sub-5")])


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


def v_cable_run_lengths() -> NetworkPlan:
    # Reach and length are written with Python's {:g}: at most six
    # significant digits, an exponent from 1e+06 up. The loader takes a
    # length up to 1,000,000 m.
    a = device("dev-a", "sw-a", *(_optic(f"if-a{n}", "10GBASE-SR", "SFP+", 10000)
                                  for n in range(1, 4)))
    b = device("dev-b", "sw-b", *(_optic(f"if-b{n}", "10GBASE-SR", "SFP+", 10000)
                                  for n in range(1, 4)))
    return plan_of("validation-cable-run-lengths", [a, b], [
        link(f"lnk-{n}", a, b, f"if-a{n}", f"if-b{n}", link_type=LinkType.FIBER,
             cable="om3", length_m=length)
        for n, length in enumerate((1000000, 123456.7, 300.25), 1)
    ])


def v_link_media_order() -> NetworkPlan:
    # Rule 10 runs link by link: each end's cable problems (A, then B),
    # then the ends compared, then the drawn line style.
    a = device("dev-a", "sw-a", _optic("if-te1", "10GBASE-SR", "SFP+", 10000),
               _optic("if-te2", "10GBASE-LR", "SFP+", 10000))
    b = device("dev-b", "sw-b", _optic("if-te3", "10GBASE-LR", "SFP+", 10000),
               _optic("if-te4", "1000BASE-SX", "SFP", 1000))
    return plan_of("validation-link-media-order", [a, b], [
        link("lnk-1", a, b, "if-te1", "if-te3", link_type=LinkType.FIBER, cable="cat6"),
        link("lnk-2", b, a, "if-te4", "if-te2", link_type=LinkType.ETHERNET, cable="om1",
             length_m=600),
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
        device("dev-srv7", "srv-7", components=[
            cpus("srv7", "Xeon 6 6503P", 2),
            component("srv7-mem", "memory", "32 GB DDR5-8800 MRDIMM", 32, capacity_gb=32)],
            manufacturer="Lenovo", device_model="ThinkSystem SR650 V4 (8x 3.5in)",
            device_type=DeviceType.SERVER),
        # This chassis states no memory speeds: the 2DPC note has no figures.
        device("dev-srv8", "srv-8", components=[cpus("srv8", "EPYC 9015", 2),
                                                dimms("srv8", 48)],
               manufacturer="Dell", device_model="PowerEdge R6725 (4x 3.5in)",
               device_type=DeviceType.SERVER),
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
    # Issues come enclosure by enclosure, in plan order, then node by
    # node: box-1's nodes come first in the plan, but enc-1 does.
    return chain("validation-enclosure-bays", [
        enc,
        device("dev-n6", "node-6", device_type=DeviceType.SERVER, enclosure_id="dev-box"),
        device("dev-n7", "node-7", device_type=DeviceType.SERVER, enclosure_id="dev-box"),
        device("dev-n1", "node-1", enclosure_bay="Bay 1", **node),
        device("dev-n2", "node-2", enclosure_bay="Bay 1", **node),
        device("dev-n3", "node-3", enclosure_bay="Bay 42", **node),
        device("dev-n4", "node-4", enclosure_bay="Bay 2", **lenovo),
        device("dev-n5", "node-5", **node),
        device("dev-n8", "node-8", enclosure_bay="Bay 42", **lenovo),
        bare,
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


# Hand-written inputs: plans save_project can't write. Each is literal
# JSON text, written out as it stands.

# Behaviour reference 1.6: devices A, B, C, and links listed in the file
# as B-C, A-B, B-C, C-A. Plan order is A-B, C-A, B-C, B-C, which is not
# the file's order. save_project always writes plan order, so this file
# is written by hand.
S_LINK_ORDER = """\
{
  "format": "netplan",
  "version": 1,
  "id": "speeds-link-order",
  "name": "speeds-link-order",
  "devices": [
    {"id": "dev-a", "name": "sw-a", "device_type": "switch", "interfaces": [
      {"id": "if-a1", "name": "a1", "max_speed_mbps": 1000},
      {"id": "if-a2", "name": "a2", "max_speed_mbps": 10000}]},
    {"id": "dev-b", "name": "sw-b", "device_type": "switch", "interfaces": [
      {"id": "if-b1", "name": "b1", "max_speed_mbps": 1000},
      {"id": "if-b2", "name": "b2", "max_speed_mbps": 100},
      {"id": "if-b3", "name": "b3", "max_speed_mbps": 10}]},
    {"id": "dev-c", "name": "sw-c", "device_type": "switch", "interfaces": [
      {"id": "if-c1", "name": "c1", "max_speed_mbps": 100},
      {"id": "if-c2", "name": "c2", "max_speed_mbps": 10},
      {"id": "if-c3", "name": "c3", "max_speed_mbps": 2500}]}
  ],
  "links": [
    {"id": "lnk-bc1", "a_device_id": "dev-b", "b_device_id": "dev-c",
     "a_interface_id": "if-b2", "b_interface_id": "if-c1", "bandwidth_auto": true},
    {"id": "lnk-ab", "a_device_id": "dev-a", "b_device_id": "dev-b",
     "a_interface_id": "if-a1", "b_interface_id": "if-b1", "bandwidth_auto": true},
    {"id": "lnk-bc2", "a_device_id": "dev-b", "b_device_id": "dev-c",
     "a_interface_id": "if-b3", "b_interface_id": "if-c2", "bandwidth_auto": true},
    {"id": "lnk-ca", "a_device_id": "dev-c", "b_device_id": "dev-a",
     "a_interface_id": "if-c3", "b_interface_id": "if-a2", "bandwidth_auto": true}
  ]
}
"""

# Behaviour reference 1.1: a port written before the rate was a field of
# its own has no max_speed_mbps. speed_mbps_override wins when present
# and not null; otherwise interface_type maps to a rate (default 1g).
# Each sw-a port is linked to a sw-b port of unknown rate, so each link's
# speed is the sw-a port's rate.
_LEGACY_PORTS = [
    ("if-a1", '"interface_type": "wireless"'),
    ("if-a2", '"interface_type": "1g"'),
    ("if-a3", '"interface_type": "10g"'),
    ("if-a4", '"interface_type": "25g"'),
    ("if-a5", '"interface_type": "100g"'),
    ("if-a6", '"interface_type": "40g"'),
    ("if-a7", '"ip_address": null'),
    ("if-a8", '"interface_type": "wireless", "speed_mbps_override": 200'),
    ("if-a9", '"interface_type": "10g", "speed_mbps_override": null'),
    ("if-a10", '"interface_type": "1g", "speed_mbps_override": 2.048'),
]


def _legacy_ports_text() -> str:
    a_ports = ",\n".join(f'      {{"id": "{pid}", "name": "{pid[3:]}", {fields}}}'
                         for pid, fields in _LEGACY_PORTS)
    b_ports = ",\n".join(f'      {{"id": "if-b{n}", "name": "b{n}", "max_speed_mbps": null}}'
                         for n in range(1, len(_LEGACY_PORTS) + 1))
    links = ",\n".join(
        f'    {{"id": "lnk-{n}", "a_device_id": "dev-a", "b_device_id": "dev-b", '
        f'"a_interface_id": "{pid}", "b_interface_id": "if-b{n}"}}'
        for n, (pid, _) in enumerate(_LEGACY_PORTS, 1))
    return f"""\
{{
  "format": "netplan",
  "version": 1,
  "id": "speeds-legacy-port-rates",
  "name": "speeds-legacy-port-rates",
  "devices": [
    {{"id": "dev-a", "name": "sw-a", "device_type": "switch", "interfaces": [
{a_ports}]}},
    {{"id": "dev-b", "name": "sw-b", "device_type": "switch", "interfaces": [
{b_ports}]}}
  ],
  "links": [
{links}
  ]
}}
"""


S_LEGACY_PORT_RATES = _legacy_ports_text()

# Behaviour reference 1.4, "Plan loaded": a link with no bandwidth_auto
# key tracks its ports when it has no figure, and keeps the figure when
# it has one.
S_MISSING_BANDWIDTH_AUTO = """\
{
  "format": "netplan",
  "version": 1,
  "id": "speeds-missing-bandwidth-auto",
  "name": "speeds-missing-bandwidth-auto",
  "devices": [
    {"id": "dev-a", "name": "sw-a", "device_type": "switch", "interfaces": [
      {"id": "if-a1", "name": "a1", "max_speed_mbps": 1000},
      {"id": "if-a2", "name": "a2", "max_speed_mbps": 1000},
      {"id": "if-a3", "name": "a3", "max_speed_mbps": 1000}]},
    {"id": "dev-b", "name": "sw-b", "device_type": "switch", "interfaces": [
      {"id": "if-b1", "name": "b1", "max_speed_mbps": 10000},
      {"id": "if-b2", "name": "b2", "max_speed_mbps": 10000},
      {"id": "if-b3", "name": "b3", "max_speed_mbps": 10000}]}
  ],
  "links": [
    {"id": "lnk-1", "a_device_id": "dev-a", "b_device_id": "dev-b",
     "a_interface_id": "if-a1", "b_interface_id": "if-b1", "bandwidth_mbps": null},
    {"id": "lnk-2", "a_device_id": "dev-a", "b_device_id": "dev-b",
     "a_interface_id": "if-a2", "b_interface_id": "if-b2", "bandwidth_mbps": 50},
    {"id": "lnk-3", "a_device_id": "dev-a", "b_device_id": "dev-b",
     "a_interface_id": "if-a3", "b_interface_id": "if-b3"}
  ]
}
"""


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
    # Two devices that share a name: each is listed, in both lists (#312).
    return plan_of("vlan-legend-same-name-devices", [
        device("dev-a", "sw-a", port("if-a1", "ge1", access_vlan=10)),
        device("dev-b", "sw-a", port("if-b1", "ge1", access_vlan=10)),
    ])


# -------------------------------------------------------------- config sync
# Each case is one device with one attached config, synced as the device
# properties dialog's Sync interfaces does it. The ports are ones the
# dialog's table gives back as they are: names without padding, readable
# IPs and MACs, no subnet, cage or module, and terminals with no IP, VLAN
# or rate. The configs are minimal and synthetic, in each vendor's own form.
def synced(plan_id: str, name: str, config_format: ConfigFormat, content: str,
           *ports: Interface, device_type: DeviceType = DeviceType.ROUTER) -> NetworkPlan:
    config = ConfigFile(filename=f"{name}.cfg", content=content,
                        config_format=config_format, id="cfg-1")
    return plan_of(plan_id, [device("dev-a", name, *ports, device_type=device_type,
                                    configs=[config])])


def terminal(port_id: str, name: str) -> Interface:
    return port(port_id, name, terminal=True, max_speed_mbps=None)


def trunk(port_id: str, name: str, *vlans: int, **fields) -> Interface:
    return port(port_id, name, vlan_mode=VlanMode.TRUNK, trunk_vlans=list(vlans), **fields)


CISCO_ADDRESSES = """\
hostname rtr-1
!
interface GigabitEthernet0/0
 description uplink to sw-a
 ip address 192.0.2.1 255.255.255.0
 ip address 192.0.2.254 255.255.255.0 secondary
 no shutdown
!
interface GigabitEthernet0/1
 ip address 198.51.100.1 255.255.255.252
 ip address 198.51.100.9 0.0.0.3
 ip address 198.51.100.0 255.255.255.0
 ip address 198.51.100.010 255.255.255.0
 ip address 198.51.100.3 255.255.255.252
 shutdown
!
interface GigabitEthernet0/2
 ip address 203.0.113.1 255.255.255.0
 ip address 203.0.113.65 255.255.255.192
 mtu 9000
 speed 1000
 duplex full
!
interface GigabitEthernet0/3
 no ip address
 ip address dhcp
!
interface TenGigE0/0/0/0
 ipv4 address 192.0.2.129/25
 ipv4 address 192.0.2.255/25
!
interface TenGigE0/0/0/1
 ipv4 address 198.51.100.17 255.255.255.240
!
end
"""


def c_addresses() -> NetworkPlan:
    return synced(
        "config-sync-cisco-addresses", "rtr-1", ConfigFormat.CISCO_IOS, CISCO_ADDRESSES,
        port("if-1", "Gig0/0", mac_address="02:00:00:00:00:01"),
        port("if-2", "Gig0/1", ip_address="198.51.100.5/30"),
        port("if-3", "Gig0/2"),
        port("if-4", "Gig0/3", ip_address="203.0.113.200/24", max_speed_mbps=100),
        port("if-5", "Te0/0/0/0", max_speed_mbps=10_000),
        port("if-6", "Te0/0/0/1", max_speed_mbps=10_000),
    )


CISCO_VLANS = """\
hostname sw-a
!
interface GigabitEthernet1/0/1
 switchport mode access
 switchport access vlan 10
!
interface GigabitEthernet1/0/2
 switchport trunk allowed vlan 30,10,20-22,10,15-11
 switchport mode trunk
!
interface GigabitEthernet1/0/3
 switchport trunk allowed vlan 40,30
 switchport trunk allowed vlan add 10-11
 switchport trunk allowed vlan remove 30
 switchport mode trunk
!
interface GigabitEthernet1/0/4
 switchport mode trunk
!
interface GigabitEthernet1/0/5
 switchport trunk allowed vlan all
 switchport mode trunk
!
interface GigabitEthernet1/0/6
 switchport trunk allowed vlan none
 switchport mode trunk
!
interface GigabitEthernet1/0/7
 switchport trunk allowed vlan except 1002-1005
 switchport mode trunk
!
interface GigabitEthernet1/0/8
 switchport trunk allowed vlan add 50
 switchport mode trunk
!
interface GigabitEthernet1/0/9
 switchport access vlan 4095
!
interface GigabitEthernet1/0/10
 switchport trunk allowed vlan 10,20
 switchport trunk allowed vlan abc
 switchport mode trunk
!
interface GigabitEthernet1/0/11
 switchport access vlan 20
 switchport mode trunk
 switchport trunk allowed vlan 0-2,4094-5000
!
interface GigabitEthernet1/0/12
 switchport mode access
!
interface GigabitEthernet1/0/13
 switchport trunk allowed vlan 30,10
 switchport trunk allowed vlan add
 switchport mode trunk
!
interface GigabitEthernet1/0/14
 switchport trunk allowed vlan
!
end
"""


def c_vlans() -> NetworkPlan:
    return synced(
        "config-sync-cisco-vlans", "sw-a", ConfigFormat.CISCO_IOS, CISCO_VLANS,
        trunk("if-1", "Gi1/0/1", 5),
        port("if-2", "Gi1/0/2", access_vlan=7),
        port("if-3", "Gi1/0/3"),
        trunk("if-4", "Gi1/0/4", 100, 200),
        trunk("if-5", "Gi1/0/5", 100, 200),
        trunk("if-6", "Gi1/0/6", 100, 200),
        trunk("if-7", "Gi1/0/7", 100, 200),
        trunk("if-8", "Gi1/0/8", 100, 200),
        trunk("if-9", "Gi1/0/9", 100, access_vlan=5),
        port("if-10", "Gi1/0/10"),
        port("if-11", "Gi1/0/11", access_vlan=7),
        trunk("if-12", "Gi1/0/12", 300),
        port("if-13", "Gi1/0/13"),
        port("if-14", "Gi1/0/14", access_vlan=7),
        device_type=DeviceType.SWITCH,
    )


CISCO_NAME_FORMS = """\
hostname rtr-1
!
interface GigabitEthernet0/0
 ip address 192.0.2.1 255.255.255.252
!
int Gi 0/1
 ip address 192.0.2.5 255.255.255.252
!
interface gigabitethernet0/2
 ip address 192.0.2.9 255.255.255.252
!
interface TenGigabitEthernet1/1
 ip address 192.0.2.13 255.255.255.252
!
interface TenGigE0/0/0/1
 ipv4 address 198.51.100.1 255.255.255.252
!
interface HundredGigE0/0/0/2
 ipv4 address 198.51.100.5 255.255.255.252
!
interface preconfigure TwentyFiveGigE0/0/0/3
 ipv4 address 198.51.100.9 255.255.255.252
!
interface Bundle-Ether10
 ipv4 address 198.51.100.13 255.255.255.252
!
interface MgmtEth0/RP0/CPU0/0
 ipv4 address 203.0.113.10 255.255.255.0
!
interface FiftyGigE0/0/0/4
 ipv4 address 198.51.100.17 255.255.255.252
!
interface Vlan 10
 ip address 203.0.113.129 255.255.255.128
!
interface FastEthernet0/0
 ip address 203.0.113.1 255.255.255.252
!
interface Port-channel1
 ip address 203.0.113.5 255.255.255.252
!
interface FortyGigE1/1
 ip address 203.0.113.9 255.255.255.252
!
interface TwoHundredGigE0/0/0/5
 ipv4 address 203.0.113.13 255.255.255.252
!
interface FourHundredGigE0/0/0/6
 ipv4 address 203.0.113.17 255.255.255.252
!
interface FiveGigabitEthernet1/0/1
 ip address 203.0.113.21 255.255.255.252
!
interface Ethernet1/1
 ip address 203.0.113.25 255.255.255.252
!
interface Loopback0
 ip address 203.0.113.33 255.255.255.255
!
interface Tunnel0
 ip address 203.0.113.37 255.255.255.252
!
interface TwentyFiveGigabitEthernet1/0/2
 ip address 203.0.113.41 255.255.255.252
!
interface Gigabit0/9
 ip address 203.0.113.45 255.255.255.252
!
interface TwoGigabitEthernet1/0/3
 ip address 203.0.113.49 255.255.255.252
!
interface FiftyGigabitEthernet1/0/4
 ip address 203.0.113.53 255.255.255.252
!
end
"""


def c_name_forms() -> NetworkPlan:
    return synced(
        "config-sync-cisco-name-forms", "rtr-1", ConfigFormat.CISCO_IOS, CISCO_NAME_FORMS,
        port("if-1", "Gig0/0"),
        port("if-2", "Gi0/1"),
        port("if-3", "GigabitEthernet0/2"),
        port("if-4", "Te1/1", max_speed_mbps=10_000),
        port("if-5", "Te0/0/0/1", max_speed_mbps=10_000),
        port("if-6", "Hu0/0/0/2", max_speed_mbps=100_000),
        port("if-7", "TF0/0/0/3", max_speed_mbps=25_000),
        port("if-8", "BE10"),
        port("if-9", "Mg0/RP0/CPU0/0"),
        # IOS-XR's own short name for FiftyGigE; the key reads Fi as
        # IOS-XE's FiveGigabitEthernet, so the config's port is added.
        port("if-10", "Fi0/0/0/4", max_speed_mbps=50_000),
        port("if-11", "Vl10"),
        port("if-12", "Fa0/0", max_speed_mbps=100),
        port("if-13", "Po1"),
        port("if-14", "Fo1/1", max_speed_mbps=40_000),
        port("if-15", "TH0/0/0/5", max_speed_mbps=200_000),
        port("if-16", "FH0/0/0/6", max_speed_mbps=400_000),
        port("if-17", "Fi1/0/1", max_speed_mbps=5_000),
        port("if-18", "Eth1/1"),
        port("if-19", "Lo0"),
        port("if-20", "Tu0"),
        # Tw is TwoGigabitEthernet, not TwentyFive: the config's port is added.
        port("if-21", "Tw1/0/2", max_speed_mbps=2_500),
        # The config's Gigabit0/9 isn't a Gi name: a letter follows "gig".
        port("if-22", "Gi0/9"),
        port("if-23", "Tw1/0/3", max_speed_mbps=2_500),
        port("if-24", "Fif1/0/4", max_speed_mbps=50_000),
    )


CISCO_SHARED_KEYS = """\
hostname rtr-1
!
interface GigabitEthernet0/1
 ip address 192.0.2.1 255.255.255.252
!
interface GigabitEthernet0/2
 ip address 192.0.2.5 255.255.255.252
!
interface GigabitEthernet0/3
 ip address 192.0.2.9 255.255.255.252
!
interface GigabitEthernet0/4
 ip address 192.0.2.13 255.255.255.252
!
interface Gi0/5
 ip address 192.0.2.17 255.255.255.252
!
interface Gi0/6
 ip address 192.0.2.25 255.255.255.252
!
interface GigabitEthernet0/8
 ip address 192.0.2.29 255.255.255.252
!
interface Gi0/10
 ip address 192.0.2.33 255.255.255.252
!
interface GigabitEthernet0/1
 ip address 192.0.2.21 255.255.255.252
!
end
"""


def c_shared_keys() -> NetworkPlan:
    return synced(
        "config-sync-cisco-shared-keys", "rtr-1", ConfigFormat.CISCO_IOS, CISCO_SHARED_KEYS,
        # Neither is named as the config names it: ambiguous, listed once
        # though the config names it twice.
        port("if-1", "Gi0/1"), port("if-2", "Gig0/1"),
        # One is named exactly so: that one.
        port("if-3", "Gi0/2"), port("if-4", "GigabitEthernet0/2"),
        # Neither is named so, and only one isn't a terminal: that one.
        terminal("if-5", "Gi0/3"), port("if-6", "Gig0/3"),
        # Both are terminals: the first stands for them.
        terminal("if-7", "Gi0/4"), terminal("if-8", "Gig0/4"),
        # Two are named so, ignoring case: ambiguous between those two.
        port("if-9", "Gi0/5"), port("if-10", "GI0/5"), port("if-11", "Gig0/5"),
        # Two are named so, and only one of those isn't a terminal: that one.
        port("if-12", "Gig0/6"), terminal("if-13", "Gi0/6"), port("if-14", "GI0/6"),
        # None is named so, and two of three aren't terminals: ambiguous
        # between those two; the terminal isn't listed.
        terminal("if-15", "Gi0/8"), port("if-16", "Gig0/8"), port("if-17", "GigE0/8"),
        # Three are named so, ignoring case, one a terminal: ambiguous
        # between the other two; the terminal and Gig0/10 aren't listed.
        port("if-18", "Gig0/10"), terminal("if-19", "Gi0/10"), port("if-20", "GI0/10"),
        port("if-21", "gi0/10"),
    )


CISCO_EXACT_NAMES_ALL_TERMINALS = """\
hostname rtr-1
!
interface Gi0/7
 ip address 192.0.2.1 255.255.255.252
!
end
"""


def c_exact_names_all_terminals() -> NetworkPlan:
    # Two ports are named as the config names it, both terminals, and a
    # third shares their key.
    return synced(
        "config-sync-cisco-exact-names-all-terminals", "rtr-1", ConfigFormat.CISCO_IOS,
        CISCO_EXACT_NAMES_ALL_TERMINALS,
        port("if-1", "Gig0/7"), terminal("if-2", "Gi0/7"), terminal("if-3", "GI0/7"),
    )


CISCO_TERMINALS = """\
hostname rtr-1
!
interface Serial0/0/0
 ip address 192.0.2.1 255.255.255.252
!
interface GigabitEthernet0/0
 switchport access vlan 10
!
interface Serial0/0/0
 ip address 192.0.2.5 255.255.255.252
!
interface GigabitEthernet0/1
 ip address 192.0.2.9 255.255.255.252
!
end
"""


def c_terminals() -> NetworkPlan:
    return synced(
        "config-sync-cisco-terminals", "rtr-1", ConfigFormat.CISCO_IOS, CISCO_TERMINALS,
        terminal("if-1", "Se0/0/0"),
        terminal("if-2", "Gig0/0"),
        port("if-3", "Gig0/1"),
    )


CISCO_NEW_PORTS = """\
hostname rtr-1
!
interface Loopback0
 ip address 192.0.2.255 255.255.255.255
!
interface GigabitEthernet0/0
 ip address 198.51.100.1 255.255.255.0
!
interface GigabitEthernet0/0.10
 encapsulation dot1Q 10
 ip address 203.0.113.1 255.255.255.0
!
interface Vlan 20
 ip address 203.0.113.129 255.255.255.128
!
interface Tunnel0
 ip address 192.0.2.9 255.255.255.252
!
interface GigabitEthernet0/9
 switchport trunk allowed vlan 30,40
!
interface Loopback0
 ip address 192.0.2.254 255.255.255.255
!
end
"""


def c_new_ports() -> NetworkPlan:
    return synced(
        "config-sync-cisco-new-ports", "rtr-1", ConfigFormat.CISCO_IOS, CISCO_NEW_PORTS,
        port("if-1", "Gig0/0"),
    )


CISCO_SKIPPED_LINES = """\
version 15.2
hostname sw-a
 ip address 192.0.2.99 255.255.255.0
!
interface range GigabitEthernet1/0/1 - 4
 switchport access vlan 30
!
int ran Gi1/0/5 - 6
 switchport access vlan 31
!
interface Ethernet1/1, Ethernet1/3
 switchport access vlan 32
!
interface Ethernet1/2-4
 switchport access vlan 33
!
interface GigabitEthernet1/0/7
 description to host-1
 ip address 192.0.2.7 255.255.255.0
!
 ip address 192.0.2.77 255.255.255.0
interface GigabitEthernet1/0/8
 ethernet cfm
  mep domain d1
 !
 ipv4 address 192.0.2.8 255.255.255.0
 ip  address 192.0.2.80 255.255.255.0
 switchport  mode trunk
 shutdown
!
interface
 ip address 192.0.2.90 255.255.255.0
!
end
"""


def c_skipped_lines() -> NetworkPlan:
    return synced(
        "config-sync-cisco-skipped-lines", "sw-a", ConfigFormat.CISCO_IOS, CISCO_SKIPPED_LINES,
        *(port(f"if-{n}", f"Gi1/0/{n}") for n in range(1, 9)),
        port("if-9", "Eth1/1"), port("if-10", "Eth1/2"),
        device_type=DeviceType.SWITCH,
    )


def c_nothing_recognised() -> NetworkPlan:
    # A config with no interface block: the dialog says so and syncs nothing.
    return synced(
        "config-sync-cisco-nothing-recognised", "rtr-1", ConfigFormat.CISCO_IOS,
        "hostname rtr-1\n!\nip route 0.0.0.0 0.0.0.0 192.0.2.1\n!\nend\n",
        port("if-1", "Gig0/0", ip_address="192.0.2.2/30"),
    )


UBIQUITI_SET_FORM = """\
set interfaces ethernet eth0 address '192.0.2.1/24'
set interfaces ethernet eth0 address '192.0.2.2/24'
set interfaces ethernet eth0 description 'uplink to sw-a'
set interfaces ethernet eth1 address dhcp
set interfaces ethernet eth1 address '2001:db8::1/64'
set interfaces ethernet eth1 address 198.51.100.0/24
set interfaces ethernet eth1 address 198.51.100.1/255.255.255.0
set interfaces ethernet eth1 address 198.51.100.1/24
set interfaces ethernet eth1 vif 10 address '203.0.113.1/24'
set interfaces ethernet eth2 address '192.0.2.9/24
set interfaces ethernet eth2 disable
set interfaces ethernet eth2 mtu 9000
set interfaces ethernet eth2 speed 1000
set interfaces loopback lo address '192.0.2.250/32'
set interfaces Ethernet eth2 address '192.0.2.10/24'
set interfaces openvpn vtun0 local-address 198.51.100.5 subnet-mask 255.255.255.252
set interfaces openvpn vtun1 local-address 198.51.100.13
set interfaces openvpn vtun2 local-address 198.51.100.17 subnet-mask 0.0.0.3
set interfaces openvpn vtun3 mode server
set interfaces openvpn vtun3 server subnet 198.51.100.32/27
set system host-name rtr-1
"""


def u_set_form() -> NetworkPlan:
    return synced(
        "config-sync-ubiquiti-set-form", "rtr-1", ConfigFormat.UBIQUITI, UBIQUITI_SET_FORM,
        trunk("if-1", "eth0", 10, 20, access_vlan=5),
        port("if-2", "eth1", access_vlan=30),
        port("if-3", "eth2", ip_address="192.0.2.66/24"),
        port("if-4", "vtun0", max_speed_mbps=None),
        port("if-5", "vtun1", max_speed_mbps=None),
        port("if-6", "vtun2", max_speed_mbps=None),
        port("if-7", "vtun3", max_speed_mbps=None),
    )


UBIQUITI_BRACE_FORM = """\
firewall {
    all-ping enable
    name WAN_IN {
}
interfaces {
    ethernet eth0 {
        vif-s 100 {
            address 203.0.113.250/24
        }
        address 192.0.2.1/24
        description "to sw-a"
        duplex auto
        speed auto
        dhcpv6-pd {
            pd 0 {
                interface eth1 {
                    address 1
                }
            }
        }
        vif 20 {
            vif 30 {
                address 203.0.113.129/25
            }
            address 203.0.113.1/24
        }
    }
    ethernet eth1 {
        address dhcp
        disable
        mtu 9000
    }
    ethernet eth2 {
        address '198.51.100.1/24'
        address 198.51.100.2/24
    }
    ethernet eth4 {
        address 192.0.2.40/24;
    }
    loopback lo {
    }
    openvpn vtun0 {
        address 203.0.113.200/24
        local-address 198.51.100.9 {
            subnet-mask 255.255.255.252
        }
        mode site-to-site
    }
}
service {
    ethernet eth3 {
        address 192.0.2.99/24
    }
}
system {
    host-name rtr-1
}
"""


def u_brace_form() -> NetworkPlan:
    return synced(
        "config-sync-ubiquiti-brace-form", "rtr-1", ConfigFormat.UBIQUITI,
        UBIQUITI_BRACE_FORM,
        port("if-1", "eth0"), port("if-2", "eth1", ip_address="192.0.2.66/24"),
        port("if-3", "eth2"), port("if-4", "eth3"), port("if-5", "eth4"),
    )


UBIQUITI_MIXED_FORMS = """\
set interfaces ethernet eth2 address dhcp
set interfaces ethernet eth0 address '192.0.2.1/24'
interfaces {
    ethernet eth0 {
        address 192.0.2.2/24
    }
    ethernet eth1 {
        address 198.51.100.1/24
    }
}
set interfaces ethernet eth1 address '198.51.100.2/24'
set interfaces ethernet eth2 address '203.0.113.5/24'
"""


def u_mixed_forms() -> NetworkPlan:
    # Set lines and brace blocks in one file: the first address in the
    # file wins, whichever form it is in. eth2 is parsed last: names are
    # in the order each first keeps an address, and dhcp keeps none.
    return synced(
        "config-sync-ubiquiti-mixed-forms", "rtr-1", ConfigFormat.UBIQUITI,
        UBIQUITI_MIXED_FORMS, port("if-1", "eth0"), port("if-2", "eth1"),
        port("if-3", "eth2"),
    )


UBIQUITI_NAME_MATCHING = """\
set interfaces ethernet eth0 address '192.0.2.1/30'
set interfaces ethernet eth1 address '192.0.2.5/30'
set interfaces ethernet eth2 address '192.0.2.9/30'
set interfaces ethernet eth3 address '192.0.2.13/30'
set interfaces ethernet eth4 address '192.0.2.17/30'
set interfaces ethernet eth5 address '192.0.2.21/30'
set interfaces bonding bond0 address '198.51.100.1/24'
set interfaces wireguard wg0 address '203.0.113.1/24'
"""


def u_name_matching() -> NetworkPlan:
    return synced(
        "config-sync-ubiquiti-name-matching", "rtr-1", ConfigFormat.UBIQUITI,
        UBIQUITI_NAME_MATCHING,
        port("if-1", "eth0"),
        port("if-2", "ETH1"),
        terminal("if-3", "eth2"),
        # Both share eth3's key; one is named so.
        port("if-4", "eth3"), port("if-5", "Ethernet3"),
        # Both share eth4's key (the space after the type is dropped), and
        # neither is named so: ambiguous.
        port("if-6", "Ethernet4"), port("if-7", "Eth 4"),
        port("if-8", "bond0"),
    )


MIKROTIK_ADDRESSES = """\
# 2026-01-01 00:00:00 by RouterOS 7.12
# model = RB5009
/interface ethernet
set [ find default-name=ether1 ] comment=uplink
set [ find default-name=ether6 ] disabled=yes mtu=9000
/ip address
add address=192.0.2.1/24 interface=ether1 network=192.0.2.0
add address=192.0.2.2/24 interface=ether1 network=192.0.2.0
add address=198.51.100.1/24 disabled=yes interface=ether2
add address=198.51.100.0/24 interface=ether2
add address=198.51.100.2/255.255.255.0 interface=ether2
add address=198.51.100.3/24 comment="lab \\
    segment" interface=ether2
set [ find interface=ether12 ] address=192.0.2.9/24
remove [ find address=192.0.2.80/24 interface=ether7 ]
add address=192.0.2.81/24 disabled=true interface=ether7
addx address=192.0.2.90/24 interface=ether8
add address=192.0.2.100/24 comment=x\\\\
    interface=ether9
add address=192.0.2.110/24 \\
# continued by a comment
    interface=ether10
add address=192.0.2.120/24 \\

    interface=ether11
add address=203.0.113.1/24 interface=\\
    ether3
/ip/address/add address=203.0.113.129/25 interface=ether4
add address=192.0.2.200/24 interface=ether5
/ip address add address=192.0.2.60/24 interface=ether6; /ip address print

    /ip address add address=192.0.2.70/24 interface=ether6
add address="192.0.2.50/24" interface="ether6"
/ip route
add gateway=192.0.2.254
"""


def m_addresses() -> NetworkPlan:
    return synced(
        "config-sync-mikrotik-addresses", "rtr-1", ConfigFormat.MIKROTIK, MIKROTIK_ADDRESSES,
        *(port(f"if-{n}", f"ether{n}") for n in range(1, 13)),
    )


MIKROTIK_VLANS = """\
/interface bridge
add name=bridge1 vlan-filtering=yes
/interface vlan
add interface=ether8 name=vlan100 vlan-id=100
add interface=ether8 name=vlan4095 vlan-id=4095
add interface=ether9 name=vlan-x vlan-id=x
/interface bridge port
add bridge=bridge1 interface=ether2 pvid=10
add bridge=bridge1 interface=ether3 pvid=20
add bridge=bridge1 interface=ether4
add bridge=bridge1 interface=ether5 pvid=0
add bridge=bridge1 interface=ether6 pvid=30
add bridge=bridge1 interface=ether7 pvid=abc
add bridge=bridge1 interface=ether10
set [ find interface=ether10 ] pvid=70
/interface bridge vlan
add bridge=bridge1 tagged=bridge1,ether1 vlan-ids=10,20-22
add bridge=bridge1 tagged=ether1 untagged=ether6 vlan-ids=40,41
add bridge=bridge1 tagged=ether3 vlan-ids=99
add bridge=bridge1 tagged=ether1 vlan-ids=4090-5000
"""


def m_vlans() -> NetworkPlan:
    return synced(
        "config-sync-mikrotik-vlans", "sw-a", ConfigFormat.MIKROTIK, MIKROTIK_VLANS,
        port("if-1", "ether1", access_vlan=5),
        trunk("if-2", "ether2", 300),
        port("if-3", "ether3"),
        trunk("if-4", "ether4", 300, access_vlan=5),
        port("if-5", "ether5", access_vlan=5),
        port("if-6", "ether6"),
        port("if-7", "ether7", access_vlan=5),
        port("if-8", "ether8"),
        port("if-9", "ether9", access_vlan=5),
        port("if-10", "ether10"),
        device_type=DeviceType.SWITCH,
    )


MIKROTIK_NAME_MATCHING = """\
/ip address
add address=192.0.2.1/30 interface=ether1
add address=192.0.2.5/30 interface=ether2
add address=192.0.2.9/30 interface=ether3
add address=192.0.2.13/30 interface=ether4
add address=192.0.2.17/30 interface=sfp-sfpplus1
"""


def m_name_matching() -> NetworkPlan:
    return synced(
        "config-sync-mikrotik-name-matching", "rtr-1", ConfigFormat.MIKROTIK,
        MIKROTIK_NAME_MATCHING,
        port("if-1", "ether1"),
        port("if-2", "Ether2"),
        terminal("if-3", "ether3"),
        # Both are named as the config names it, ignoring case: ambiguous.
        port("if-4", "ether4"), port("if-5", "ETHER4"),
        # ether1 isn't a Cisco name: "eth" is followed by a letter.
        port("if-6", "Ethernet1"),
    )


MIKROTIK_DISABLED_ENTRIES = """\
/interface bridge port
add bridge=bridge1 disabled=yes interface=ether1 pvid=10
add bridge=bridge1 disabled=no interface=ether6 pvid=60
add bridge=bridge1 comment="a \\"b\\" disabled=yes" interface=ether7 pvid=70
/interface bridge vlan
add bridge=bridge1 disabled=yes tagged=ether2 vlan-ids=20
add bridge=bridge1 disabled=true untagged=ether3 vlan-ids=30
add bridge=bridge1 tagged=ether6 vlan-ids=61
/interface vlan
add disabled=yes interface=ether4 name=vlan40 vlan-id=40
/ip address
add address=192.0.2.1/24 disabled=yes interface=ether5
add address=192.0.2.9/24 interface=ether8
"""


def m_disabled_entries() -> NetworkPlan:
    # A disabled entry on every path the parser reads changes no port
    # (#249, #316); enabled neighbours, disabled=no and a comment with an
    # escaped quote still do.
    return synced(
        "config-sync-mikrotik-disabled-entries", "sw-a", ConfigFormat.MIKROTIK,
        MIKROTIK_DISABLED_ENTRIES,
        *(port(f"if-{n}", f"ether{n}") for n in range(1, 9)),
        device_type=DeviceType.SWITCH,
    )


MIKROTIK_ENTRY_STATE = """\
/interface bridge port
add bridge=bridge1 disabled=yes interface=ether1 pvid=10
add bridge=bridge1 interface=ether2 pvid=20
add bridge=bridge1 interface=ether3 pvid=30
add bridge=bridge1 interface=ether4 pvid=40
/interface bridge vlan
add bridge=bridge1 tagged=ether2,ether3 vlan-ids=50
/interface bridge port
set [ find interface=ether1 ] disabled=no
disable [ find interface=ether2 ]
set [ find interface=ether3 ] disabled=yes
enable [ find interface=ether3 ]
set [ find disabled=no interface=ether4 ] pvid=44
set [ find disabled=yes interface=ether4 ] pvid=45
add bridge=bridge1 interface=ether5 pvid=50
set [ find interface=ether5 ] interface=ether6
add bridge=bridge1 interface=ether7 pvid=70
remove [ find interface=ether7 ]
set [ find comment="a]" interface=ether1 ] pvid=12
set [ find bridge="bridge1" interface=ether1 ] pvid=11
/interface vlan
add interface=ether2 name=vlan60 vlan-id=60
"""


def m_entry_state() -> NetworkPlan:
    # Later set, enable, disable and remove lines change a bridge port,
    # and the last one counts (#322): ether1 is enabled, and its pvid is
    # changed by a selector its bridge matches, not by one filtering on a
    # comment (holding a quoted "]"), which is left alone; ether2 leaves the
    # bridge but keeps its VLAN interface; ether3 is back in it; ether4's
    # selector filters let only the matching set through; ether5's entry
    # moves to ether6; ether7's is removed.
    return synced(
        "config-sync-mikrotik-entry-state", "sw-a", ConfigFormat.MIKROTIK,
        MIKROTIK_ENTRY_STATE,
        *(port(f"if-{n}", f"ether{n}") for n in range(1, 8)),
        device_type=DeviceType.SWITCH,
    )


def t_plain_text() -> NetworkPlan:
    # A Cisco config attached as plain text: nothing is parsed.
    return synced(
        "config-sync-text", "rtr-1", ConfigFormat.PLAIN_TEXT,
        "interface GigabitEthernet0/0\n ip address 192.0.2.1 255.255.255.0\n!\n",
        port("if-1", "Gig0/0"),
    )


# ------------------------------------------------------------------ exports
# A 16x12 PNG of three flat blocks, as a literal: encoding it here with
# Pillow would tie input.netplan's bytes to Pillow's zlib.
UNDERLAY_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAMCAIAAADkharWAAAAJ0lEQVR4nGOctmofAzZgpKuBVZwJqygeMBw0"
    "sOCSUOZ6Th0bhoMGAPhaA7M4CXLJAAAAAElFTkSuQmCC"
)


def e_cards_and_links() -> NetworkPlan:
    """Every card section and every link style: a model line, notes, a
    loopback, a config line, server hardware, an enclosure and its node,
    planned and broken stripes, a terminal, more ports than a card shows,
    and two parallel pairs."""
    rtr = device(
        "dev-rtr", "rtr-1",
        port("if-r1", "Gig0/0", ip_address="192.0.2.1/24", mac_address="02:00:00:00:00:01"),
        port("if-r2", "Gig0/1", ip_address="192.0.2.5/30"),
        port("if-r3", "Serial0/1/0"),
        port("if-r4", "Gig0/2"),
        device_type=DeviceType.ROUTER, x=0, y=0, manufacturer="Example",
        device_model="ER-4000", loopback_ip="198.51.100.1/32",
        notes="Edge router for the exports corpus; the notes wrap onto a second line "
              "and are cut with an ellipsis after the third line of the card.",
        configs=[ConfigFile(filename="rtr-1.cfg", content="hostname rtr-1\n", id="cfg-1")],
    )
    sw = device(
        "dev-sw", "sw-a",
        trunk("if-s1", "Gi1/0/1", 10, 20, 30),
        trunk("if-s2", "Gi1/0/2", 10, 20),
        port("if-s3", "Gi1/0/3", access_vlan=10),
        port("if-s4", "Gi1/0/4", access_vlan=20),
        port("if-s5", "Gi1/0/5"), port("if-s6", "Gi1/0/6"), port("if-s7", "Gi1/0/7"),
        port("if-s8", "Gi1/0/8"), port("if-s9", "Gi1/0/9"),
        device_type=DeviceType.SWITCH, x=420, y=0, status=DeviceStatus.PLANNED,
        native_vlan=10,
    )
    fw = device(
        "dev-fw", "fw-1",
        port("if-f1", "eth0", ip_address="203.0.113.1/29"), terminal("if-f2", "console"),
        device_type=DeviceType.FIREWALL, x=0, y=420, status=DeviceStatus.BROKEN,
    )
    enc = device("dev-enc", "enc-1", device_type=DeviceType.ENCLOSURE, x=420, y=420)
    srv = device(
        "dev-srv", "srv-1", port("if-v1", "eno1", ip_address="192.0.2.20/24"),
        device_type=DeviceType.SERVER, x=800, y=420, enclosure_id="dev-enc",
        enclosure_bay="Bay 2",
        components=[component("srv-cpu", "cpu", "Example CPU 32C", 2, cores=32),
                    component("srv-mem", "memory", "64 GB DDR5 RDIMM", 8, capacity_gb=64)],
    )
    links = [
        link("lnk-1", rtr, sw, "if-r1", "if-s1", label="uplink"),
        link("lnk-2", rtr, sw, "if-r2", "if-s2", link_type=LinkType.FIBER),
        link("lnk-3", rtr, fw, "if-r3", "if-f1", link_type=LinkType.SERIAL),
        link("lnk-4", rtr, fw, "if-r4", None, link_type=LinkType.WAN, label="backup"),
        link("lnk-5", sw, srv, "if-s3", "if-v1", link_type=LinkType.WIRELESS),
        link("lnk-6", enc, srv),
    ]
    return plan_of("exports-cards-and-links", [rtr, sw, fw, enc, srv], links)


def e_sites_text_and_underlay() -> NetworkPlan:
    """Two sites, one with notes, three text boxes and a faded underlay
    reaching past the devices, so it sets the page's edge."""
    a = device("dev-a", "sw-a", port("if-a1", "Gi0/1"), device_type=DeviceType.SWITCH,
               x=150, y=180, site_id="site-1")
    b = device("dev-b", "ap-1", port("if-b1", "eth0"), device_type=DeviceType.ACCESS_POINT,
               x=560, y=180, site_id="site-2")
    plan = plan_of("exports-sites-text-and-underlay", [a, b],
                   [link("lnk-1", a, b, "if-a1", "if-b1", link_type=LinkType.FIBER)])
    plan.add_underlay(Underlay(name="floor.png", x=-40, y=-20, width=820, height=420,
                               opacity=0.35, image_png_b64=UNDERLAY_PNG, id="ul-1"))
    plan.add_site(Site(name="Building A", x=0, y=40, width=320, height=300,
                       color="#1a73e8", notes="Ground floor comms room.\nRack 1.",
                       id="site-1"))
    plan.add_site(Site(name="Building B", x=420, y=40, width=300, height=300,
                       color="#137333", id="site-2"))
    plan.add_textbox(TextBox(text="Exports corpus", x=20, y=360, width=240,
                             font_size=16, bold=True, color="#c5221f", id="tb-1"))
    plan.add_textbox(TextBox(text="A plain note that wraps over more than one line, "
                                  "then a break.\nSecond paragraph.",
                             x=440, y=360, width=200, id="tb-2"))
    plan.add_textbox(TextBox(text="", x=300, y=0, id="tb-3"))
    return plan


def e_vlan_filter() -> NetworkPlan:
    """VLANs 10, 20 and 30 over access and trunk ports; the case exports
    it filtered to VLAN 10, so the rest is drawn muted."""
    core = device(
        "dev-core", "sw-core", trunk("if-c1", "Gi1/0/1", 10, 20, 30),
        trunk("if-c2", "Gi1/0/2", 20, 30), port("if-c3", "Gi1/0/3", access_vlan=10),
        device_type=DeviceType.SWITCH, x=300, y=0, native_vlan=10,
    )
    acc = device("dev-acc", "sw-a", trunk("if-a1", "Gi0/1", 10, 20, 30),
                 port("if-a2", "Gi0/2", access_vlan=30), device_type=DeviceType.SWITCH,
                 x=0, y=300, native_vlan=30)
    srv = device("dev-srv", "srv-1", port("if-v1", "eno1", ip_address="192.0.2.10/24",
                                          access_vlan=10),
                 device_type=DeviceType.SERVER, x=600, y=300)
    ap = device("dev-ap", "ap-1", port("if-p1", "eth0", access_vlan=30),
                device_type=DeviceType.ACCESS_POINT, x=0, y=600, native_vlan=30)
    links = [link("lnk-1", core, acc, "if-c1", "if-a1"),
             link("lnk-2", core, srv, "if-c3", "if-v1"),
             link("lnk-3", acc, ap, "if-a2", "if-p1")]
    vlans = [Vlan(10, "Servers", id="vlan-10"), Vlan(20, "Voice", id="vlan-20"),
             Vlan(30, "Guest", id="vlan-30")]
    return plan_of("exports-vlan-filter", [core, acc, srv, ap], links, vlans=vlans)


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


def _parsed_entry(p: ParsedInterface) -> dict:
    return {"name": p.name, "ip_address": p.ip_address,
            "vlan_mode": p.vlan_mode.value if p.vlan_mode else None,
            "access_vlan": p.access_vlan, "trunk_vlans": list(p.trunk_vlans),
            "trunk_vlans_stated": p.trunk_vlans_stated}


def _port_entry(iface: Interface, ids: set[str]) -> dict:
    entry = asdict(iface)
    entry["vlan_mode"] = iface.vlan_mode.value
    # A port the sync added has an id made up for it on the spot.
    entry["id"] = iface.id if iface.id in ids else None
    return entry


def config_sync_result(plan: NetworkPlan) -> dict:
    """What Sync interfaces in the device properties dialog does with the
    plan's one config: parse it, and when that yields anything, run
    sync_outcome and mirror_interfaces on the device's ports, as
    _InterfacesTab.apply_parsed_interfaces does. A parse that yields
    nothing stops the dialog before it touches a port."""
    (dev,) = plan.devices
    (config,) = dev.configs
    parsed = parse_interfaces(config.content, config.config_format)
    outcome, ports = None, dev.interfaces
    if parsed:
        found = sync_outcome(dev.interfaces, parsed)
        outcome = {"applied": found.applied, "terminals": list(found.terminals),
                   "ambiguous": [{"name": name, "ports": list(names)}
                                 for name, names in found.ambiguous]}
        ports = mirror_interfaces(dev.interfaces, parsed)
    ids = {iface.id for iface in dev.interfaces}
    return {"parsed": [_parsed_entry(p) for p in parsed], "outcome": outcome,
            "interfaces": [_port_entry(iface, ids) for iface in ports]}


@dataclass(frozen=True)
class Known:
    """A case whose recorded result is a quirk tracked by a GitHub issue:
    it may change, in both implementations at once. The result recorded
    is still today's, and a port still matches it."""

    case: Source
    issue: int
    note: str


@dataclass(frozen=True)
class Exported:
    """An exports case: its plan, and the VLANs the export is filtered
    to (None for no filter). expected.json records the filter; the
    goldens are the PNG and PDF the exporters write."""

    case: Source
    vlan_filter: tuple[int, ...] | None = None

    def __post_init__(self) -> None:
        # An empty filter exports as no filter; None says that one way.
        if self.vlan_filter == ():
            raise ValueError("an empty vlan_filter: use None for no filter")


# A case's input: a function that builds the plan, written with
# save_project, or literal .netplan text for a plan save_project can't
# write (an older file, links out of plan order).
Source = Callable[[], NetworkPlan] | str
Case = Source | Known | Exported


def export_options(case: Exported) -> dict:
    """An exports case's expected.json: the options it is exported with."""
    return {"vlan_filter": None if case.vlan_filter is None else list(case.vlan_filter)}


# Each area's result for a plan; None for exports, whose result is files.
AREAS: dict[str, tuple[Callable[[NetworkPlan], dict] | None, dict[str, Case]]] = {
    "validation": (validation_result, {
        "clean": v_clean,
        "duplicate_device_names": v_duplicate_device_names,
        "duplicate_device_names_normalised": v_duplicate_device_names_normalised,
        "duplicate_ip_ports": v_duplicate_ip_ports,
        "duplicate_ip_loopback_and_port": v_duplicate_ip_loopback_and_port,
        "duplicate_ip_shared_loopbacks": v_duplicate_ip_shared_loopbacks,
        "loopback_repeats_own_port": v_loopback_repeats_own_port,
        "ip_address_forms": v_ip_address_forms,
        "unreadable_ip": v_unreadable_ip,
        "unreadable_loopback": v_unreadable_loopback,
        "duplicate_macs": v_duplicate_macs,
        "unreadable_macs": v_unreadable_macs,
        "isolated_device": v_isolated_device,
        "overlapping_subnets": v_overlapping_subnets,
        "invalid_subnets": v_invalid_subnets,
        "subnet_forms": v_subnet_forms,
        "subnets_invalid_and_overlapping": v_subnets_invalid_and_overlapping,
        "empty_trunk": v_empty_trunk,
        "module_fit": v_module_fit,
        "link_ports": v_link_ports,
        "cable_wrong_media": v_cable_wrong_media,
        "cable_not_rated": v_cable_not_rated,
        "cable_too_long": v_cable_too_long,
        "cable_rated_on_a_lower_grade": v_cable_rated_on_a_lower_grade,
        "cable_run_lengths": v_cable_run_lengths,
        "link_media_order": v_link_media_order,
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
        "link_order": S_LINK_ORDER,
        "legacy_port_rates": S_LEGACY_PORT_RATES,
        "missing_bandwidth_auto": S_MISSING_BANDWIDTH_AUTO,
    }),
    "vlan_legend": (vlan_legend_result, {
        "access_and_trunk": l_access_and_trunk,
        "native_vlans": l_native_vlans,
        "catalog_names": l_catalog_names,
        "terminals": l_terminals,
        "off_network_devices": l_off_network_devices,
        "device_listed_once": l_device_listed_once,
        "same_name_devices": l_same_name_devices,
    }),
    "config_sync": (config_sync_result, {
        "cisco_addresses": c_addresses,
        "cisco_vlans": c_vlans,
        "cisco_name_forms": c_name_forms,
        "cisco_shared_keys": c_shared_keys,
        "cisco_exact_names_all_terminals": c_exact_names_all_terminals,
        "cisco_terminals": c_terminals,
        "cisco_new_ports": c_new_ports,
        "cisco_skipped_lines": c_skipped_lines,
        "cisco_nothing_recognised": c_nothing_recognised,
        "ubiquiti_set_form": u_set_form,
        "ubiquiti_brace_form": u_brace_form,
        "ubiquiti_mixed_forms": u_mixed_forms,
        "ubiquiti_name_matching": u_name_matching,
        "mikrotik_addresses": m_addresses,
        "mikrotik_vlans": m_vlans,
        "mikrotik_name_matching": m_name_matching,
        "mikrotik_disabled_entries": m_disabled_entries,
        "mikrotik_entry_state": m_entry_state,
        "text": t_plain_text,
    }),
    "exports": (None, {
        "cards_and_links": Exported(e_cards_and_links),
        "sites_text_and_underlay": Exported(e_sites_text_and_underlay),
        "vlan_filter": Exported(e_vlan_filter, (10,)),
    }),
}


def expected_text(result: dict) -> str:
    """How every expected.json is written: sorted keys, indent 2, a final newline."""
    return json.dumps(result, sort_keys=True, indent=2) + "\n"


def write_lf(path: Path, text: str) -> None:
    """Write UTF-8 text with \\n line ends on every platform."""
    path.write_text(text, encoding="utf-8", newline="\n")


def source_of(case: Case) -> Source:
    return case.case if isinstance(case, Known | Exported) else case


def hand_written(area: str, name: str) -> bool:
    """Whether a case's input is literal text rather than save_project's."""
    return isinstance(source_of(AREAS[area][1][name]), str)


@contextmanager
def pdf_invariant() -> Iterator[None]:
    """reportlab's invariant mode for the PDFs written inside: a fixed
    creation date and document id, so two exports of one plan are the
    same bytes. The setting before is restored afterwards."""
    before = rl_config.invariant
    rl_config.invariant = 1
    try:
        yield
    finally:
        rl_config.invariant = before


def export_case(plan: NetworkPlan, directory: Path, vlan_filter: list[int] | None) -> None:
    """Write a plan's expected.png and expected.pdf into `directory`."""
    chosen = None if vlan_filter is None else set(vlan_filter)
    export_png(plan, directory / EXPECTED_PNG, chosen)
    with pdf_invariant():
        export_pdf(plan, directory / EXPECTED_PDF, chosen)


def build(root: Path) -> None:
    """Write every case under `root`, as <area>/<case>/{input.netplan,expected.json},
    and for an exports case expected.png and expected.pdf too."""
    for area, (compute, cases) in AREAS.items():
        for name, case in cases.items():
            directory = root / area / name
            directory.mkdir(parents=True, exist_ok=True)
            source, path = source_of(case), directory / INPUT
            if isinstance(source, str):
                write_lf(path, source)
            else:
                save_project(source(), path)
                # save_project writes in text mode, so \r\n on Windows: read
                # it back (any line end) and write \n, as git stores it.
                write_lf(path, path.read_text(encoding="utf-8"))
            if isinstance(case, Exported):
                options = export_options(case)
                export_case(load_project(path), directory, options["vlan_filter"])
                write_lf(directory / EXPECTED, expected_text(options))
                continue
            assert compute is not None, area
            result = compute(load_project(path))
            if isinstance(case, Known):
                result["known_difference"] = case.note
                result["issue"] = case.issue
            write_lf(directory / EXPECTED, expected_text(result))


# ------------------------------------------------------- validation messages
# Every validation message, as a template: {placeholders} stand for the
# variable parts (README.md says how each is written), everything else is
# literal. tests/test_conformance.py checks that each recorded message
# matches one of these, that each is matched by some case, and that the
# README's table lists each one.
MESSAGE_TEMPLATES: tuple[tuple[int, str], ...] = (
    (1, "Device name {name} is shared by {count} devices"),
    (2, "Duplicate IP {ip} on {where} (also on {where})"),
    (2, "Duplicate IP {ip} on {where} (also on {where}); "
        "fine if it is an anycast address shared on purpose"),
    (2, "Interface {port} on {name} has an unreadable IP address: {value}"),
    (3, "Loopback IP on {name} is unreadable: {value}"),
    (4, "Interface {port} on {name} has an unreadable MAC address: {value}"),
    (4, "Duplicate MAC {mac} on {name} (also on {name})"),
    (5, "Device {name} has no links"),
    (6, "Subnet {value} is not a valid network: {error}"),
    (6, "Subnets {cidr} and {cidr} overlap"),
    (7, "Interface {port} on {name} is a trunk with no VLANs assigned"),
    (8, "Interface {port} on {name} is a {cage} port, but has a {form} module fitted "
        "({module})"),
    (9, "The link between {name} and {name} is plugged into a port {name} no longer has; "
        "delete the link and draw it again to a port"),
    (10, "Interface {port} on {name} is {module}, which needs {media_class}, "
         "but the cable is {cable}"),
    (10, "Interface {port} on {name} is {module}, which is not rated for {cable}"),
    (10, "Interface {port} on {name} is {module}, rated for {reach} m over {cable}, "
         "but the run is {length} m"),
    (10, "The link between {port} on {name} and {port} on {name} joins a {module} end "
         "to a {module} end, which drive different media"),
    (10, "The link between {port} on {name} and {port} on {name} has {standard} at one "
         "end and {standard} at the other, which may not interoperate"),
    (10, "A link from {name} is drawn as {link_type} but its cable is {cable}"),
    (11, "Server {name}: processors differ; every socket needs the same CPU model"),
    (11, "Server {name}: DIMMs differ; mixing memory types or sizes is unsupported "
         "or slower"),
    (11, "Server {name}: power supplies differ; redundant PSUs must be the same model"),
    (11, "Server {name}: {part} is a 1-socket-only processor; fit just one"),
    (11, "Server {name}: {part} is {tdp} W; this configuration cools at most {max_tdp} W"),
    (11, "Server {name}: {part} is a drive; this chassis has no drive bays"),
    (11, "Server {name}: {part} is a {form} drive; this chassis has no {form} bay"),
    (11, "Server {name}: {part} isn't an NVMe drive; this chassis's {form} bays take "
         "NVMe only"),
    (11, "Server {name}: {part} has no drive form, so it isn't counted against the "
         "{forms} bays; remove it and add the drive from the catalog"),
    (11, "Server {name}: memory is fitted but no processor; DIMMs need a CPU to work"),
    (11, "Server {name}: {dimms} DIMMs but only {usable} slots work with {cpus} "
         "CPU{plural} fitted"),
    (11, "Server {name}: {dimms} DIMMs don't divide evenly over {cpus} processors"),
    (11, "Server {name}: {per_cpu} DIMMs per CPU over {channels} memory channels is "
         "unbalanced; fit {channels} or {double} per CPU for full bandwidth"),
    (11, "Server {name}: MRDIMMs run at one DIMM per channel only; fit at most "
         "{channels} per CPU"),
    (11, "Server {name}: two DIMMs per channel: memory runs slower than with one "
         "({mts_2dpc} MT/s instead of {mts_1dpc})"),
    (11, "Server {name}: two DIMMs per channel: memory runs slower than with one"),
    (12, "{node} in {bay} of {enclosure} shares the bay with {node}"),
    (12, "{node} in {bay} of {enclosure}: the {template} has no such bay"),
    (12, "{node} in {bay} of {enclosure}: the {template} isn't listed for this enclosure"),
)


def main() -> None:
    root = Path(__file__).resolve().parent
    # Build everything first, beside the areas so the moves stay on one
    # file system. Only once the whole build has succeeded is each area
    # replaced, so a failing case leaves the committed files as they
    # were, and a case removed from AREAS leaves no files behind.
    with tempfile.TemporaryDirectory(dir=root, prefix=".build-") as tmp:
        build(Path(tmp))
        for area in AREAS:
            if (root / area).exists():
                shutil.rmtree(root / area)
            (Path(tmp) / area).replace(root / area)
    count = sum(len(cases) for _, cases in AREAS.values())
    sys.stdout.write(f"Wrote {count} cases under {root.name}/\n")


if __name__ == "__main__":
    main()
