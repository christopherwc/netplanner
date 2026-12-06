"""Tests for config_interfaces: parsing interface config out of an
attached device config, and mirroring it onto a device's interfaces.

No PyQt6 import here — this module is pure domain logic and runs in
the same environment as test_entities.py.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from netplanner.domain.config_interfaces import (
    ParsedInterface,
    interface_match_key,
    mirror_interfaces,
    parse_interfaces,
)
from netplanner.domain.entities import ConfigFormat, Interface, VlanMode


# ------------------------------------------------------------------ plain text
def test_plain_text_has_nothing_to_parse():
    assert parse_interfaces("interface Gig0/1\nip address 10.0.0.1", ConfigFormat.PLAIN_TEXT) == []


def test_empty_content_parses_to_nothing_for_every_format():
    for fmt in ConfigFormat:
        assert parse_interfaces("", fmt) == []


# ------------------------------------------------------------------- Cisco IOS
CISCO_CONFIG = """
version 15.2
service timestamps debug datetime msec
hostname core-sw
!
interface GigabitEthernet0/1
 description Uplink to core
 switchport mode trunk
 switchport trunk allowed vlan 10,20,30
!
interface GigabitEthernet0/2
 switchport access vlan 10
!
interface TenGigabitEthernet0/1
 ip address 172.16.0.1 255.255.255.252
!
interface Vlan10
 ip address 10.0.10.1 255.255.255.0
!
interface Loopback0
 ip address 10.255.0.1 255.255.255.255
!
end
"""


def test_cisco_parses_every_interface_block():
    parsed = parse_interfaces(CISCO_CONFIG, ConfigFormat.CISCO_IOS)
    names = [p.name for p in parsed]
    assert names == [
        "GigabitEthernet0/1", "GigabitEthernet0/2", "TenGigabitEthernet0/1",
        "Vlan10", "Loopback0",
    ]


def test_cisco_trunk_mode_and_vlan_list():
    parsed = parse_interfaces(CISCO_CONFIG, ConfigFormat.CISCO_IOS)
    gi1 = next(p for p in parsed if p.name == "GigabitEthernet0/1")
    assert gi1.vlan_mode is VlanMode.TRUNK
    assert gi1.trunk_vlans == (10, 20, 30)
    assert gi1.access_vlan is None
    assert gi1.ip_address is None


def test_cisco_access_vlan():
    parsed = parse_interfaces(CISCO_CONFIG, ConfigFormat.CISCO_IOS)
    gi2 = next(p for p in parsed if p.name == "GigabitEthernet0/2")
    assert gi2.vlan_mode is VlanMode.ACCESS
    assert gi2.access_vlan == 10
    assert gi2.trunk_vlans == ()


def test_cisco_ip_address_converts_netmask_to_cidr():
    parsed = parse_interfaces(CISCO_CONFIG, ConfigFormat.CISCO_IOS)
    te1 = next(p for p in parsed if p.name == "TenGigabitEthernet0/1")
    assert te1.ip_address == "172.16.0.1/30"
    lo0 = next(p for p in parsed if p.name == "Loopback0")
    assert lo0.ip_address == "10.255.0.1/32"
    assert lo0.vlan_mode is None


def test_cisco_trunk_vlan_range_syntax():
    config = """
interface Gi0/1
 switchport mode trunk
 switchport trunk allowed vlan 10-12,20
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == (10, 11, 12, 20)


def test_cisco_trunk_vlan_add_merges_with_the_base_list():
    """Regression: `add` used to replace trunk_vlans outright instead of
    merging, and the unstripped "add" keyword made the whole line fail
    to parse as VLAN ids and get silently dropped."""
    config = """
interface Gi0/1
 switchport mode trunk
 switchport trunk allowed vlan 10,20,30
 switchport trunk allowed vlan add 40,50
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == (10, 20, 30, 40, 50)


def test_cisco_trunk_vlan_remove_subtracts_from_the_base_list():
    config = """
interface Gi0/1
 switchport mode trunk
 switchport trunk allowed vlan 10,20,30
 switchport trunk allowed vlan remove 20
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == (10, 30)


def test_cisco_trunk_vlan_except_does_not_corrupt_the_base_list():
    """"except" means "allow everything but these", which has no finite
    representation here: it replaces the list, as on the device, leaving
    none stated rather than a wrong one (#189)."""
    config = """
interface Gi0/1
 switchport mode trunk
 switchport trunk allowed vlan 10,20,30
 switchport trunk allowed vlan except 20
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == ()
    assert parsed[0].trunk_vlans_stated is False


def test_cisco_trunk_vlan_add_with_no_prior_base_line_states_no_list():
    """With no list stated, a trunk allows every VLAN, and every VLAN plus
    a few is still every VLAN: no finite list (#189)."""
    config = """
interface Gi0/1
 switchport mode trunk
 switchport trunk allowed vlan add 40,50
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == ()
    assert parsed[0].trunk_vlans_stated is False


def test_cisco_malformed_netmask_is_skipped_not_fatal():
    config = """
interface Gi0/1
 ip address 10.0.0.1 not-a-netmask
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].ip_address is None


def test_cisco_trunk_vlan_list_with_non_numeric_junk_is_skipped():
    config = """
interface Gi0/1
 switchport mode trunk
 switchport trunk allowed vlan 10,abc,20
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == (10, 20)


def test_cisco_reversed_vlan_range_is_dropped():
    config = "interface Gi0/1\n switchport trunk allowed vlan 20-10\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == ()


def test_cisco_interface_with_no_recognized_lines_still_appears():
    """An interface block whose lines are all things we don't parse
    (e.g. "no shutdown") still yields a ParsedInterface, with every
    field at its default — the mere existence of the interface in the
    config isn't information we throw away."""
    config = "interface Gi0/3\n no shutdown\n description spare\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed == [ParsedInterface(name="Gi0/3")]


def test_cisco_lines_before_any_interface_are_ignored():
    config = "hostname sw1\nip address 1.2.3.4 255.255.255.0\ninterface Gi0/1\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed == [ParsedInterface(name="Gi0/1")]


def test_cisco_indented_lines_mentioning_interface_are_not_new_blocks():
    """A real running-config only ever starts an interface declaration
    at column 0; anything indented — including a route-map's "match
    interface Loopback0" — is a sub-command of whatever block is
    already open, not a new interface."""
    config = """
interface GigabitEthernet0/1
 description uplink interface to core
 ip address 10.0.0.1 255.255.255.0
!
route-map SET-INTERFACE permit 10
 match interface Loopback0
!
"""
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed == [ParsedInterface(name="GigabitEthernet0/1", ip_address="10.0.0.1/24")]


def test_cisco_last_interface_without_trailing_bang_still_flushes():
    config = "interface Gi0/1\n ip address 10.0.0.1 255.255.255.0"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed == [ParsedInterface(name="Gi0/1", ip_address="10.0.0.1/24")]


# -------------------------------------------------------------------- MikroTik
MIKROTIK_CONFIG = """
# 2024-01-01 00:00:00 by RouterOS 7.10
/interface ethernet
set [ find default-name=ether1 ] name=ether1-wan
/interface bridge
add name=bridge1
/ip address
add address=192.168.1.1/24 interface=ether1-wan network=192.168.1.0
add address=10.0.0.1/24 interface=bridge1
/ip firewall filter
add chain=input action=accept
"""


def test_mikrotik_extracts_ip_address_lines_only_from_ip_address_path():
    parsed = parse_interfaces(MIKROTIK_CONFIG, ConfigFormat.MIKROTIK)
    by_name = {p.name: p for p in parsed}
    assert by_name["ether1-wan"].ip_address == "192.168.1.1/24"
    assert by_name["bridge1"].ip_address == "10.0.0.1/24"
    assert len(parsed) == 2  # the firewall filter line contributes nothing


def test_mikrotik_set_form_is_recognized_too():
    """`set` lines are read on /interface bridge vlan; on /ip address
    only `add` lines are (#246). A positional bridge port set changes an
    entry the parser can't identify, so it is left alone (#322)."""
    config = ("/interface bridge port\nset 0 interface=ether2 pvid=20\n"
              "/interface bridge vlan\nset 0 tagged=ether3 vlan-ids=30\n")
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.trunk_vlans) for p in parsed] == [("ether3", (30,))]


def test_mikrotik_address_line_without_a_current_path_is_ignored():
    config = "add address=10.0.0.1/24 interface=ether1\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == []


def test_mikrotik_comments_and_blank_lines_are_skipped():
    config = "/ip address\n# a comment\n\nadd address=10.0.0.1/24 interface=ether1\n"
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert parsed == [ParsedInterface(name="ether1", ip_address="10.0.0.1/24")]


def test_mikrotik_missing_interface_field_contributes_nothing():
    config = "/ip address\nadd address=10.0.0.1/24\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == []


def test_mikrotik_repeated_interface_keeps_the_first_address():
    config = (
        "/ip address\n"
        "add address=10.0.0.1/24 interface=ether1\n"
        "add address=10.0.0.2/24 interface=ether1\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert parsed == [ParsedInterface(name="ether1", ip_address="10.0.0.1/24")]


# ------------------------------------------------- MikroTik: VLAN membership
MIKROTIK_BRIDGE_VLAN_CONFIG = """
# 2024-01-01 00:00:00 by RouterOS 7.10
/interface bridge
add name=bridge1 vlan-filtering=yes
/interface bridge port
add bridge=bridge1 interface=ether1 pvid=10
add bridge=bridge1 interface=ether2
add bridge=bridge1 interface=ether3
/interface bridge vlan
add bridge=bridge1 tagged=ether2,ether3 vlan-ids=10
add bridge=bridge1 tagged=ether2,ether3 vlan-ids=20
add bridge=bridge1 untagged=ether1 vlan-ids=10
/ip address
add address=192.168.1.1/24 interface=ether1
"""


def test_mikrotik_bridge_vlan_tagged_ports_become_trunk():
    parsed = {
        p.name: p for p in parse_interfaces(MIKROTIK_BRIDGE_VLAN_CONFIG, ConfigFormat.MIKROTIK)
    }
    assert parsed["ether2"].vlan_mode is VlanMode.TRUNK
    assert parsed["ether2"].trunk_vlans == (10, 20)
    assert parsed["ether3"].trunk_vlans == (10, 20)


def test_mikrotik_bridge_vlan_untagged_port_becomes_access():
    parsed = {
        p.name: p for p in parse_interfaces(MIKROTIK_BRIDGE_VLAN_CONFIG, ConfigFormat.MIKROTIK)
    }
    assert parsed["ether1"].vlan_mode is VlanMode.ACCESS
    assert parsed["ether1"].access_vlan == 10


def test_mikrotik_ip_address_and_vlan_membership_merge_on_the_same_port():
    """ether1 gets both its IP (from /ip address) and its VLAN
    membership (from /interface bridge vlan) on the same
    ParsedInterface, even though those come from unrelated sections."""
    parsed = {
        p.name: p for p in parse_interfaces(MIKROTIK_BRIDGE_VLAN_CONFIG, ConfigFormat.MIKROTIK)
    }
    assert parsed["ether1"].ip_address == "192.168.1.1/24"
    assert parsed["ether1"].access_vlan == 10


def test_mikrotik_pvid_without_bridge_vlan_block_is_a_fallback_access_vlan():
    """A simple config that sets pvid but never defines /interface
    bridge vlan at all still yields an access VLAN — not every RouterOS
    config uses full VLAN filtering."""
    config = "/interface bridge port\nadd bridge=bridge1 interface=ether5 pvid=30\n"
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert parsed == [ParsedInterface(name="ether5", vlan_mode=VlanMode.ACCESS, access_vlan=30)]


def test_mikrotik_bridge_vlan_untagged_overrides_a_different_pvid():
    """/interface bridge vlan's untagged= is the more specific,
    authoritative source; a bare pvid is only a fallback for ports it
    doesn't cover."""
    config = (
        "/interface bridge port\n"
        "add bridge=bridge1 interface=ether1 pvid=99\n"
        "/interface bridge vlan\n"
        "add bridge=bridge1 untagged=ether1 vlan-ids=10\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert parsed == [ParsedInterface(name="ether1", vlan_mode=VlanMode.ACCESS, access_vlan=10)]


def test_mikrotik_bridge_vlan_ids_accepts_range_syntax():
    config = "/interface bridge vlan\nadd bridge=bridge1 tagged=ether2 vlan-ids=10-12\n"
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert parsed == [
        ParsedInterface(name="ether2", vlan_mode=VlanMode.TRUNK, trunk_vlans=(10, 11, 12))
    ]


def test_mikrotik_vlan_subinterface_marks_its_parent_as_trunk():
    """/interface vlan creates a new interface for tagged traffic on
    one VLAN over a parent port — which makes the parent itself a
    trunk member for that VLAN, even though nothing in the config
    literally says "trunk"."""
    config = (
        "/interface vlan\n"
        "add name=vlan10-ether1 vlan-id=10 interface=ether1\n"
        "add name=vlan20-ether1 vlan-id=20 interface=ether1\n"
        "/ip address\n"
        "add address=10.0.10.1/24 interface=vlan10-ether1\n"
        "add address=10.0.20.1/24 interface=vlan20-ether1\n"
    )
    parsed = {p.name: p for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed["ether1"].vlan_mode is VlanMode.TRUNK
    assert parsed["ether1"].trunk_vlans == (10, 20)
    assert parsed["ether1"].ip_address is None
    # the VLAN sub-interfaces themselves are separate named interfaces
    # with their own IPs, and no VLAN membership of their own
    assert parsed["vlan10-ether1"].ip_address == "10.0.10.1/24"
    assert parsed["vlan10-ether1"].vlan_mode is None


def test_mikrotik_bridge_port_without_pvid_or_vlan_membership_has_no_vlan_info():
    config = "/interface bridge port\nadd bridge=bridge1 interface=ether9\n"
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert parsed == [ParsedInterface(name="ether9")]


def test_mikrotik_non_numeric_pvid_is_ignored():
    """"default" (RouterOS's actual literal value when pvid is left at
    its default) isn't a VLAN number, but the port itself is still
    recorded as seen — same as any other bridge port with no pvid."""
    config = "/interface bridge port\nadd bridge=bridge1 interface=ether1 pvid=default\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == [ParsedInterface(name="ether1")]


def test_mikrotik_vlan_ids_field_missing_on_a_tagged_line_tags_nothing():
    config = "/interface bridge vlan\nadd bridge=bridge1 tagged=ether2\n"
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    # the port is still "seen" (order-tracked) but carries no VLAN info
    assert parsed == [ParsedInterface(name="ether2")]


def test_mirror_mikrotik_vlan_membership_onto_existing_interfaces():
    """End-to-end: a bridge-VLAN-filtering config mirrored onto a
    device's default MikroTik-style ports."""
    existing = [Interface(name="ether1"), Interface(name="ether2"), Interface(name="ether3")]
    parsed = parse_interfaces(MIKROTIK_BRIDGE_VLAN_CONFIG, ConfigFormat.MIKROTIK)
    result = {i.name: i for i in mirror_interfaces(existing, parsed)}
    assert result["ether1"].vlan_mode is VlanMode.ACCESS
    assert result["ether1"].access_vlan == 10
    assert result["ether1"].ip_address == "192.168.1.1/24"
    assert result["ether2"].vlan_mode is VlanMode.TRUNK
    assert result["ether2"].trunk_vlans == [10, 20]


def test_mikrotik_non_add_set_command_under_a_path_is_ignored():
    config = "/interface bridge port\nremove [find interface=ether9]\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == []


def test_mikrotik_bridge_port_line_without_an_interface_field_is_ignored():
    config = "/interface bridge port\nadd bridge=bridge1 pvid=10\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == []


def test_mikrotik_untagged_without_vlan_ids_still_records_the_port():
    """untagged= names a port but the line carries no vlan-ids= to
    assign — the port is still seen, just with no access VLAN."""
    config = "/interface bridge vlan\nadd bridge=bridge1 untagged=ether1\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == [ParsedInterface(name="ether1")]


def test_mikrotik_vlan_subinterface_without_a_numeric_vlan_id_is_ignored():
    config = "/interface vlan\nadd name=vlan-x interface=ether1 vlan-id=not-a-number\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == []


# ------------------------------------------------------------------- Ubiquiti
def test_ubiquiti_set_style_flat_commands():
    config = (
        "set interfaces ethernet eth0 address 192.168.1.1/24\n"
        "set interfaces ethernet eth1 vif 10 address 10.0.10.1/24\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    by_name = {p.name: p for p in parsed}
    assert by_name["eth0"].ip_address == "192.168.1.1/24"
    assert by_name["eth1.10"].ip_address == "10.0.10.1/24"


def test_ubiquiti_set_commands_with_quoted_values():
    """VyOS's "show configuration commands" quotes every value (#165)."""
    config = (
        "set interfaces ethernet eth0 address '203.0.113.2/30'\n"
        "set interfaces ethernet eth1 vif 20 address '10.0.20.1/24'\n"
        'set interfaces bridge br0 address "10.10.0.1/24"\n'
        "set system host-name 'vyos-test'\n"
    )
    by_name = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.UBIQUITI)}
    assert by_name == {
        "eth0": "203.0.113.2/30",
        "eth1.20": "10.0.20.1/24",
        "br0": "10.10.0.1/24",
    }


@pytest.mark.parametrize(
    "line",
    [
        "set interfaces ethernet eth0 address '203.0.113.2/30\"",  # mismatched quotes
        "set interfaces ethernet eth0 address '203.0.113.2/30",  # unterminated
        "set interfaces ethernet eth0 address 203.0.113.2/30x",  # trailing junk
        "set interfaces ethernet eth0 address 'dhcp'",  # not a static address
    ],
)
def test_ubiquiti_set_command_rejects_malformed_addresses(line):
    assert parse_interfaces(line, ConfigFormat.UBIQUITI) == []


def test_ubiquiti_brace_style_accepts_either_quote():
    config = (
        "interfaces {\n    ethernet eth0 {\n        address '192.0.2.1/24'\n    }\n"
        '    ethernet eth1 {\n        address "198.51.100.1/24";\n    }\n'
        "    ethernet eth2 {\n        address '192.0.2.9/24\"\n    }\n"
        '    ethernet eth3 {\n        address "192.0.2.17/24\n    }\n}\n'
    )
    by_name = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.UBIQUITI)}
    assert by_name == {"eth0": "192.0.2.1/24", "eth1": "198.51.100.1/24"}


def test_ubiquiti_brace_style_nested_blocks():
    config = """
interfaces {
    ethernet eth0 {
        address 192.168.1.1/24
        description "WAN"
    }
    ethernet eth1 {
        vif 10 {
            address 10.0.10.1/24
        }
    }
    bridge br0 {
        address 10.10.0.1/24
    }
}
"""
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    by_name = {p.name: p for p in parsed}
    assert by_name["eth0"].ip_address == "192.168.1.1/24"
    assert by_name["eth1.10"].ip_address == "10.0.10.1/24"
    assert by_name["br0"].ip_address == "10.10.0.1/24"


def test_ubiquiti_quoted_address_is_unquoted():
    config = 'interfaces {\n    ethernet eth0 {\n        address "192.168.1.1/24"\n    }\n}\n'
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert parsed == [ParsedInterface(name="eth0", ip_address="192.168.1.1/24")]


def test_ubiquiti_address_line_outside_any_interface_block_is_ignored():
    config = "interfaces {\n    address 10.0.0.1/24\n}\n"
    assert parse_interfaces(config, ConfigFormat.UBIQUITI) == []


def test_ubiquiti_unmatched_closing_brace_does_not_raise():
    config = "}\n}\nethernet eth0 {\n    address 10.0.0.1/24\n}\n"
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert parsed == [ParsedInterface(name="eth0", ip_address="10.0.0.1/24")]


def test_ubiquiti_vif_closes_back_to_parent_interface():
    """After a vif block closes, an address line belongs to the parent
    interface again, not the vif."""
    config = (
        "ethernet eth0 {\n"
        "    vif 10 {\n"
        "        address 10.0.10.1/24\n"
        "    }\n"
        "    address 192.168.1.1/24\n"
        "}\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    by_name = {p.name: p for p in parsed}
    assert by_name["eth0"].ip_address == "192.168.1.1/24"
    assert by_name["eth0.10"].ip_address == "10.0.10.1/24"


# ------------------------------------------------------------- interface_match_key
def test_interface_match_key_unifies_cisco_name_variants():
    variants = ["GigabitEthernet0/1", "Gig0/1", "gig0/1", "Gi0/1", "gi0/1"]
    keys = {interface_match_key(v) for v in variants}
    assert keys == {"gi0/1"}


def test_interface_match_key_unifies_ten_gig_variants():
    variants = ["TenGigabitEthernet0/1", "Ten0/1", "Te0/1"]
    assert len({interface_match_key(v) for v in variants}) == 1


@pytest.mark.parametrize("long, short", [
    ("GigE0/1", "Gi0/1"),
    ("TenGigE0/0/0/1", "Te0/0/0/1"),
    ("FortyGigE1/0/1", "Fo1/0/1"),
    ("FiveGigE1/0/1", "Fi1/0/1"),
    ("TwoGigE1/0/1", "Tw1/0/1"),
    ("HundredGigE0/0/0/0", "Hu0/0/0/0"),
    ("TwentyFiveGigE1/0/1", "Twe1/0/1"),
    ("FiftyGigE1/0/1", "Fif1/0/1"),
    ("HundredGig1/0/1", "Hu1/0/1"),
    ("FortyGig1/1", "Fo1/1"),
    ("TwentyFiveGig1/0/1", "Twe1/0/1"),
    ("Gi 0/1", "Gi0/1"),
    ("Ten  1/1/1", "Te1/1/1"),
])
def test_interface_match_key_unifies_gige_spellings(long, short):
    """IOS-XR's "...GigE" long forms match their short forms (#186)."""
    assert interface_match_key(long) == interface_match_key(short)


@pytest.mark.parametrize("long, short", [
    ("TwentyFiveGigE0/0/0/1", "TF0/0/0/1"),
    ("TwoHundredGigE0/0/0/1", "TH0/0/0/1"),
    ("FourHundredGigE0/0/0/1", "FH0/0/0/1"),
    ("Bundle-Ether10", "BE10"),
    ("MgmtEth0/RP0/CPU0/0", "Mg0/RP0/CPU0/0"),
])
def test_interface_match_key_reads_ios_xr_short_names(long, short):
    """IOS-XR's own short names, as its help text lists them (#280)."""
    assert interface_match_key(long) == interface_match_key(short)


@pytest.mark.parametrize("name, key", [
    ("TF0/0/0/1", "twe0/0/0/1"),
    ("TH0/0/0/1", "th0/0/0/1"),
    ("TwoHundred0/0/0/1", "th0/0/0/1"),
    ("FH0/0/0/1", "fou0/0/0/1"),
    ("FourHundredGig1/0/1", "fou1/0/1"),
    ("BE10", "be10"),
    ("Mg0/RP0/CPU0/0", "mg0/rp0/cpu0/0"),
    ("mgmt0", "mgmt0"),  # NX-OS: a letter follows "mg"
    ("Fi0/0/0/1", "fi0/0/0/1"),  # IOS-XE's FiveGigabitEthernet, not XR's FiftyGigE
    ("FiftyGigE0/0/0/1", "fif0/0/0/1"),
])
def test_interface_match_key_ios_xr_keys(name, key):
    """The keys IOS-XR names give, pinned, Fi's limit included (#280)."""
    assert interface_match_key(name) == key


@pytest.mark.parametrize("name", ["tenant1", "gigport1", "lobby0", "vlanif10", "ether1"])
def test_interface_match_key_needs_the_type_to_end(name):
    """A variant followed by more letters isn't that type: the name is
    only lowercased (#186)."""
    assert interface_match_key(name.upper()) == name


def test_interface_match_key_distinguishes_different_ports():
    assert interface_match_key("Gig0/1") != interface_match_key("Gig0/2")
    assert interface_match_key("Gig0/1") != interface_match_key("Ten0/1")


def test_interface_match_key_is_case_insensitive_for_non_cisco_names():
    assert interface_match_key("Ether1") == interface_match_key("ether1")
    assert interface_match_key("ETH0") == interface_match_key("eth0")


def test_interface_match_key_strips_surrounding_whitespace():
    assert interface_match_key("  Gig0/1  ") == interface_match_key("Gig0/1")


def test_interface_match_key_falls_through_unchanged_for_unrecognized_prefixes():
    """A name matching none of the known Cisco families (RouterOS's
    "bridge1", say) is just lowercased, not mangled."""
    assert interface_match_key("Bridge1") == "bridge1"
    assert interface_match_key("wlan0") == "wlan0"


# ---------------------------------------------------------- vlan-range parsing
def test_cisco_trunk_vlan_list_tolerates_double_commas():
    config = "interface Gi0/1\n switchport trunk allowed vlan 10,,20\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == (10, 20)


def test_cisco_trunk_vlan_range_with_non_numeric_bound_is_dropped():
    config = "interface Gi0/1\n switchport trunk allowed vlan 10-abc,20\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].trunk_vlans == (20,)


def test_cisco_invalid_netmask_shape_is_skipped():
    """"255.255.255.3" matches the dotted-quad regex but is not a
    contiguous netmask, so ipaddress rejects it — that must not raise
    out of the parser."""
    config = "interface Gi0/1\n ip address 10.0.0.1 255.255.255.3\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert parsed[0].ip_address is None


def test_ubiquiti_bare_opening_brace_does_not_raise():
    config = "{\n    address 10.0.0.1/24\n}\n"
    assert parse_interfaces(config, ConfigFormat.UBIQUITI) == []


def test_mirror_access_mode_with_no_vlan_number_leaves_access_vlan_alone():
    """A ParsedInterface can state ACCESS mode without a VLAN number
    (config_interfaces' own contract, even though _parse_cisco never
    produces this combination itself) — the existing access_vlan must
    survive untouched rather than being reset."""
    existing = [Interface(name="Gig0/1", vlan_mode=VlanMode.TRUNK, access_vlan=7)]
    parsed = [ParsedInterface(name="Gig0/1", vlan_mode=VlanMode.ACCESS, access_vlan=None)]
    result = mirror_interfaces(existing, parsed)
    assert result[0].vlan_mode is VlanMode.ACCESS
    assert result[0].access_vlan == 7


# ------------------------------------------------------------------ mirroring
def test_mirror_updates_ip_on_a_matched_interface():
    existing = [Interface(name="Gig0/1")]
    parsed = [ParsedInterface(name="GigabitEthernet0/1", ip_address="10.0.0.1/24")]
    result = mirror_interfaces(existing, parsed)
    assert len(result) == 1
    assert result[0].name == "Gig0/1"  # existing name is not renamed
    assert result[0].ip_address == "10.0.0.1/24"


def test_mirror_preserves_id_mac_and_speed_on_a_matched_interface():
    original = Interface(
        name="Gig0/1", mac_address="aa:bb:cc:dd:ee:ff", max_speed_mbps=2500
    )
    result = mirror_interfaces(
        [original], [ParsedInterface(name="Gig0/1", ip_address="10.0.0.1/24")]
    )
    assert result[0].id == original.id
    assert result[0].mac_address == "aa:bb:cc:dd:ee:ff"
    assert result[0].max_speed_mbps == 2500


def test_mirror_appends_a_new_interface_for_no_match():
    existing = [Interface(name="Gig0/1")]
    parsed = [ParsedInterface(name="Vlan10", ip_address="10.0.10.1/24")]
    result = mirror_interfaces(existing, parsed)
    assert [i.name for i in result] == ["Gig0/1", "Vlan10"]
    assert result[1].ip_address == "10.0.10.1/24"
    assert result[1].id != existing[0].id


def test_mirror_leaves_interfaces_the_config_never_mentions_untouched():
    existing = [Interface(name="Gig0/1", ip_address="1.1.1.1/32"), Interface(name="Gig0/2")]
    result = mirror_interfaces(existing, [ParsedInterface(name="Gig0/1", ip_address="2.2.2.2/32")])
    untouched = next(i for i in result if i.name == "Gig0/2")
    assert untouched.ip_address is None
    assert untouched.id == existing[1].id


def test_mirror_with_no_parsed_interfaces_is_a_pure_copy():
    existing = [Interface(name="Gig0/1", ip_address="1.1.1.1/32")]
    result = mirror_interfaces(existing, [])
    assert len(result) == 1
    assert result[0].id == existing[0].id
    assert result[0].ip_address == "1.1.1.1/32"
    assert result[0] is not existing[0]  # a copy, not the same object


def test_mirror_does_not_mutate_the_original_interfaces():
    original = Interface(name="Gig0/1", ip_address="1.1.1.1/32")
    existing = [original]
    mirror_interfaces(existing, [ParsedInterface(name="Gig0/1", ip_address="9.9.9.9/32")])
    assert original.ip_address == "1.1.1.1/32"  # untouched


def test_mirror_trunk_replaces_rather_than_appends_to_existing_trunk_vlans():
    existing = [Interface(name="Gig0/1", vlan_mode=VlanMode.TRUNK, trunk_vlans=[1, 2, 3])]
    parsed = [ParsedInterface(name="Gig0/1", vlan_mode=VlanMode.TRUNK, trunk_vlans=(10, 20))]
    result = mirror_interfaces(existing, parsed)
    assert result[0].trunk_vlans == [10, 20]


def test_mirror_access_vlan_of_none_in_parsed_leaves_existing_access_vlan():
    """A TRUNK ParsedInterface never carries an access_vlan, so
    switching a previously-access port to trunk must not silently reset
    access_vlan away from whatever it already was — it's simply
    irrelevant once the port is a trunk."""
    existing = [Interface(name="Gig0/1", vlan_mode=VlanMode.ACCESS, access_vlan=99)]
    parsed = [ParsedInterface(name="Gig0/1", vlan_mode=VlanMode.TRUNK, trunk_vlans=(10,))]
    result = mirror_interfaces(existing, parsed)
    assert result[0].vlan_mode is VlanMode.TRUNK
    assert result[0].access_vlan == 99  # untouched, and meaningless now anyway


def test_mirror_a_parsed_interface_with_no_fields_set_is_a_no_op_on_match():
    existing = [Interface(name="Gig0/1", ip_address="1.1.1.1/32", access_vlan=5)]
    result = mirror_interfaces(existing, [ParsedInterface(name="Gig0/1")])
    assert result[0].ip_address == "1.1.1.1/32"
    assert result[0].access_vlan == 5


def test_mirror_matches_multiple_existing_interfaces_independently():
    existing = [Interface(name="Gig0/1"), Interface(name="Gig0/2"), Interface(name="Gig0/3")]
    parsed = [
        ParsedInterface(name="GigabitEthernet0/1", ip_address="10.0.0.1/24"),
        ParsedInterface(name="GigabitEthernet0/3", ip_address="10.0.0.3/24"),
    ]
    result = mirror_interfaces(existing, parsed)
    by_name = {i.name: i for i in result}
    assert by_name["Gig0/1"].ip_address == "10.0.0.1/24"
    assert by_name["Gig0/2"].ip_address is None
    assert by_name["Gig0/3"].ip_address == "10.0.0.3/24"


def test_end_to_end_cisco_config_mirrors_onto_default_router_ports():
    """The scenario the feature exists for: a real running-config
    synced onto the default interfaces a new router starts with."""
    from netplanner.domain.entities import DeviceType
    from netplanner.domain.interfaces import default_interfaces

    existing = default_interfaces(DeviceType.ROUTER)  # Gig0/0..Gig0/3
    parsed = parse_interfaces(CISCO_CONFIG, ConfigFormat.CISCO_IOS)
    result = mirror_interfaces(existing, parsed)

    names = [i.name for i in result]
    # Original router ports kept their own (abbreviated) names...
    assert "Gig0/0" in names and "Gig0/1" in names
    # ...GigabitEthernet0/1 from the config matched Gig0/1 rather than
    # being appended as a duplicate under its full config-stated name.
    assert "GigabitEthernet0/1" not in names
    gi1 = next(i for i in result if i.name == "Gig0/1")
    assert gi1.vlan_mode is VlanMode.TRUNK
    assert gi1.trunk_vlans == [10, 20, 30]
    # Interfaces the config never mentioned (Gig0/2, Gig0/3 - only
    # 0/1 and 0/2 appear in CISCO_CONFIG, and this router template
    # only goes up to Gig0/3) round-trip untouched.
    gi0 = next(i for i in result if i.name == "Gig0/0")
    assert gi0.ip_address is None
    # Interfaces with no router-port counterpart (Vlan10, Loopback0,
    # TenGigabitEthernet0/1) were appended under their config names.
    assert "Vlan10" in names and "Loopback0" in names


# --------------------------------------------------------- undo/redo integration
def test_syncing_through_the_real_controller_is_a_single_undoable_step():
    """The path canvas.py actually drives: DevicePropertiesDialog
    merges parsed config data into its in-memory interfaces, then
    edit_device_properties commits everything (model, notes, VLAN,
    status, interfaces) as one push onto the real CommandStack. This
    exercises that whole chain without going through Qt at all — the
    merge itself needs no GUI, only the dialog wiring in
    test_coverage_dialogs.py does."""
    from unittest.mock import MagicMock

    from netplanner.app.controller import AppController
    from netplanner.domain.entities import DeviceStatus, DeviceType

    controller = AppController(repository=MagicMock())
    device = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    before_ids = [i.id for i in device.interfaces]
    before_ips = [i.ip_address for i in device.interfaces]

    parsed = parse_interfaces(CISCO_CONFIG, ConfigFormat.CISCO_IOS)
    mirrored = mirror_interfaces(device.interfaces, parsed)

    controller.edit_device_properties(
        device.id,
        device.device_model,
        device.loopback_ip,
        device.notes,
        device.native_vlan,
        DeviceStatus.ACTIVE,
        mirrored,
    )

    after = controller.plan.get_device(device.id)
    assert after is not None
    gi1 = next(i for i in after.interfaces if i.name == "Gig0/1")
    assert gi1.vlan_mode is VlanMode.TRUNK
    assert gi1.trunk_vlans == [10, 20, 30]
    assert any(i.name == "Vlan10" for i in after.interfaces)  # newly appended

    controller.undo()
    reverted = controller.plan.get_device(device.id)
    assert reverted is not None
    assert [i.id for i in reverted.interfaces] == before_ids
    assert [i.ip_address for i in reverted.interfaces] == before_ips
    assert not any(i.name == "Vlan10" for i in reverted.interfaces)

    controller.redo()
    redone = controller.plan.get_device(device.id)
    assert redone is not None
    assert any(i.name == "Vlan10" for i in redone.interfaces)


# ------------------------------------------------------- VLAN IDs in range
def test_vlan_ids_outside_802_1q_are_dropped():
    """0 and 4095 are reserved, and a plan holding one wouldn't load, so
    an imported config's out-of-range IDs never reach a port. A range
    is clipped, which also stops "1-999999999" building a huge list."""
    cisco = """
interface GigabitEthernet0/1
 switchport mode trunk
 switchport trunk allowed vlan 0-3,4093-4095,5000,abc,7
interface GigabitEthernet0/2
 switchport access vlan 4095
interface GigabitEthernet0/3
 switchport trunk allowed vlan 1-999999999
"""
    parsed = {p.name: p for p in parse_interfaces(cisco, ConfigFormat.CISCO_IOS)}
    assert parsed["GigabitEthernet0/1"].trunk_vlans == (1, 2, 3, 4093, 4094, 7)
    assert parsed["GigabitEthernet0/2"].access_vlan is None
    assert len(parsed["GigabitEthernet0/3"].trunk_vlans) == 4094

    mikrotik = """
/interface bridge port
add bridge=bridge1 interface=ether1 pvid=4095
/interface vlan
add interface=ether2 name=v0 vlan-id=0
add interface=ether2 name=v30 vlan-id=30
"""
    parsed = {p.name: p for p in parse_interfaces(mikrotik, ConfigFormat.MIKROTIK)}
    assert parsed["ether1"].access_vlan is None
    assert parsed["ether2"].trunk_vlans == (30,)


def test_numbers_that_do_not_convert_are_ignored_like_other_bad_values():
    """A VLAN field can look numeric without int() taking it (a
    digit-like character, or more digits than it reads); such a value is
    ignored like any other unusable one, keeping the module's promise
    that nothing here raises on malformed input."""
    long_number = "9" * 5000
    cisco = f"interface Gi0/1\n switchport access vlan {long_number}\n"
    (port,) = parse_interfaces(cisco, ConfigFormat.CISCO_IOS)
    assert port.vlan_mode is VlanMode.ACCESS and port.access_vlan is None

    mikrotik = (
        "/interface bridge port\n"
        "add bridge=br1 interface=ether1 pvid=\u00b2\n"
        f"add bridge=br1 interface=ether2 pvid={long_number}\n"
        "/interface vlan\n"
        "add interface=ether3 name=v1 vlan-id=\u00b2\n"
    )
    ports = parse_interfaces(mikrotik, ConfigFormat.MIKROTIK)
    assert all(p.access_vlan is None for p in ports)
    assert all(not p.trunk_vlans for p in ports)


@settings(max_examples=300, deadline=None)
@given(st.text(), st.sampled_from(list(ConfigFormat)))
def test_no_config_text_makes_a_parser_raise(content, config_format):
    parse_interfaces(content, config_format)


# Values the parsers must take or ignore without raising: plain numbers,
# lists and ranges, digit-like characters, very long digit strings.
VALUES = st.one_of(
    st.from_regex(r"\A[0-9]{1,5}\Z"),
    st.from_regex(r"\A[0-9]{1,4}(-[0-9]{1,5})?(,[0-9]{1,4}(-[0-9]{1,5})?){0,4}\Z"),
    st.sampled_from(["\u00b2", "\u0661\u0660", "\u2082", "\uff11", "9" * 5000,
                     "+5", " 5", "1_0", "1-4094", "0-0", "", "x"]),
    st.text(max_size=6),
)
# Per format: the headers it recognises, and line starts awaiting a value.
SHAPES = {
    ConfigFormat.CISCO_IOS: (
        ["interface Gi0/1", "interface Te1/0/2"],
        [" switchport access vlan ", " switchport trunk allowed vlan ",
         " switchport trunk allowed vlan add ", " switchport trunk allowed vlan remove ",
         " ip address 10.0.0.1 ", " switchport mode trunk"],
    ),
    ConfigFormat.MIKROTIK: (
        ["/interface bridge port", "/interface vlan", "/interface bridge vlan", "/ip address"],
        ["add bridge=br1 interface=ether1 pvid=", "add interface=ether1 name=v1 vlan-id=",
         "add bridge=br1 tagged=ether1 vlan-ids=", "add bridge=br1 untagged=ether2 vlan-ids=",
         "add address=10.0.0.1/24 interface="],
    ),
    ConfigFormat.UBIQUITI: (
        ["interfaces {", "ethernet eth0 {", "}"],
        ["address ", "vif ", "set interfaces ethernet eth0 vif ",
         "set interfaces ethernet eth0 address "],
    ),
}


@st.composite
def shaped_configs(draw):
    """A config in one format: its headers kept whole, and value lines
    under them ending in awkward values, so the fuzzing reaches the value
    handling rather than stopping at the first unrecognised line."""
    config_format = draw(st.sampled_from(sorted(SHAPES, key=lambda f: f.value)))
    headers, starts = SHAPES[config_format]
    lines = []
    for _ in range(draw(st.integers(1, 6))):
        lines.append(draw(st.sampled_from(headers)))
        for _ in range(draw(st.integers(1, 4))):
            lines.append(draw(st.sampled_from(starts)) + draw(VALUES))
    return "\n".join(lines), config_format


@settings(max_examples=300, deadline=None)
@given(shaped_configs())
def test_config_shaped_text_makes_no_parser_raise(config):
    content, config_format = config
    parse_interfaces(content, config_format)


def test_a_vlan_list_lists_each_id_once_in_first_seen_order():
    """Repeats and overlapping ranges add nothing, so a list never holds
    more than the 4094 usable IDs, and the order written is kept (the
    first ID still decides a MikroTik untagged port's VLAN)."""
    config = ("interface Gi0/1\n switchport trunk allowed vlan "
              "20,10-12,11,20,1-4094," + ",".join(["5-9"] * 1000) + "\n")
    (port,) = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert port.trunk_vlans[:5] == (20, 10, 11, 12, 1)
    assert sorted(port.trunk_vlans) == list(range(1, 4095))

    mikrotik = ("/interface bridge vlan\n"
                "add bridge=br1 untagged=ether1 vlan-ids=20,10,20\n")
    (port,) = parse_interfaces(mikrotik, ConfigFormat.MIKROTIK)
    assert port.access_vlan == 20


def test_long_lines_parse_quickly():
    """Lines far longer than any real config's parse in well under a
    second; the patterns scan each character a bounded number of times."""
    import time

    long_lines = [
        ("interface Gi0/1\n switchport trunk allowed vlan " + " " * 200_000 + "10",
         ConfigFormat.CISCO_IOS),
        ("/interface bridge port\nadd " + "a" * 200_000, ConfigFormat.MIKROTIK),
        ("interface Gi0/1\n switchport trunk allowed vlan " + ",".join(["1-2000"] * 50_000),
         ConfigFormat.CISCO_IOS),
    ]
    for content, config_format in long_lines:
        started = time.perf_counter()
        parse_interfaces(content, config_format)
        # Linear work takes well under a second; the quadratic kind this
        # guards against took minutes, so the bound has room for slow CI.
        assert time.perf_counter() - started < 10.0, content[:60]


def test_a_config_yields_at_most_max_interfaces():
    """Far more interfaces than any device has are cut at the cap, in
    every format, keeping the first ones."""
    from netplanner.domain.config_interfaces import MAX_INTERFACES

    n = MAX_INTERFACES + 10
    configs = [
        ("\n".join(f"interface Gi0/{i}" for i in range(n)), ConfigFormat.CISCO_IOS),
        ("/interface bridge port\n"
         + "\n".join(f"add bridge=br1 interface=e{i}" for i in range(n)), ConfigFormat.MIKROTIK),
        ("\n".join(f"set interfaces ethernet eth{i} address 10.0.0.1/24" for i in range(n)),
         ConfigFormat.UBIQUITI),
    ]
    for content, config_format in configs:
        ports = parse_interfaces(content, config_format)
        assert len(ports) == MAX_INTERFACES, config_format
        assert ports[0].name.endswith("0")


def test_trunk_memberships_stop_at_the_budget():
    """VLAN lists are counted across interfaces: past the budget no more
    trunk VLANs are taken, so a config can't ask for unbounded memory."""
    from netplanner.domain.config_interfaces import MAX_TRUNK_MEMBERSHIPS

    full = MAX_TRUNK_MEMBERSHIPS // 4094
    cisco = "\n".join(f"interface Gi0/{i}\n switchport trunk allowed vlan 1-4094"
                      for i in range(full + 5))
    ports = parse_interfaces(cisco, ConfigFormat.CISCO_IOS)
    assert len(ports) == full
    assert sum(len(p.trunk_vlans) for p in ports) <= MAX_TRUNK_MEMBERSHIPS

    tagged = ",".join(f"e{i}" for i in range(full + 5))
    mikrotik = f"/interface bridge vlan\nadd bridge=br1 tagged={tagged} vlan-ids=1-4094\n"
    ports = parse_interfaces(mikrotik, ConfigFormat.MIKROTIK)
    assert sum(len(p.trunk_vlans) for p in ports) <= MAX_TRUNK_MEMBERSHIPS
    assert sum(1 for p in ports if p.trunk_vlans) == full


def test_only_addresses_directly_in_an_interface_or_vif_block_count():
    """The name is carried by each open block: an unrelated block closed
    before a vif changes nothing, a vif adds its number, an address
    inside any other block is ignored, and closing a block restores the
    name outside it."""
    config = "\n".join([
        "interfaces {", "    ethernet eth1 {", "        description {", "        }",
        "        vif 20 {", "            firewall {",
        "                address 10.0.21.1/24", "            }",
        "            address 10.0.20.1/24", "        }",
        "        address 10.0.1.2/24", "    }", "}", "address 10.9.9.9/24",
    ])
    ports = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.UBIQUITI)}
    assert ports == {"eth1": "10.0.1.2/24", "eth1.20": "10.0.20.1/24"}


def test_ubiquiti_address_in_a_dhcpv6_pd_block_is_not_the_interfaces():
    """A prefix-delegation `address` (a host suffix, under
    dhcpv6-options/pd/interface) belongs to neither the WAN interface
    around it nor the LAN interface it names."""
    config = "\n".join([
        "interfaces {", "    ethernet eth0 {", "        address 203.0.113.2/30",
        "        dhcpv6-options {", "            pd 0 {", "                interface eth1 {",
        "                    address 1", "                }", "            }", "        }",
        "    }", "}",
    ])
    ports = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.UBIQUITI)}
    assert ports == {"eth0": "203.0.113.2/30"}


def test_ubiquiti_qinq_vif_s_vif_c_address_does_not_overwrite_the_parent():
    """vif-s / vif-c (QinQ) blocks aren't synced, so their address
    leaves the parent interface's own one in place."""
    config = "\n".join([
        "interfaces {", "    ethernet eth0 {", "        address 192.0.2.1/24",
        "        vif-s 100 {", "            vif-c 20 {", "                address 10.0.20.1/24",
        "            }", "            address 10.0.100.1/24", "        }", "    }", "}",
    ])
    ports = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.UBIQUITI)}
    assert ports == {"eth0": "192.0.2.1/24"}


def test_ubiquiti_vif_counts_only_directly_inside_an_interface():
    """A `vif N` block names a sub-interface only as a child of the
    interface block itself, not inside another vif or an unrelated
    block."""
    config = "\n".join([
        "interfaces {", "    ethernet eth0 {", "        vif 10 {", "            vif 20 {",
        "                address 10.0.20.1/24", "            }", "            address 10.0.10.1/24",
        "        }", "        firewall {", "            vif 30 {",
        "                address 10.0.30.1/24", "            }", "        }", "    }",
        "    vif 40 {", "        address 10.0.40.1/24", "    }", "}",
    ])
    ports = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.UBIQUITI)}
    assert ports == {"eth0.10": "10.0.10.1/24"}


def test_vlan_lists_stop_expanding_once_a_config_has_spent_its_budget():
    """Each list expands at most the 4094 usable IDs, and all of one
    config's lists together at most MAX_EXPANDED_VLANS: past that, later
    lists add none, so many long lists can't make a sync crawl."""
    from netplanner.domain.config_interfaces import MAX_EXPANDED_VLANS

    lines = MAX_EXPANDED_VLANS // 4094 + 3
    config = ("interface Gi0/1\n"
              + "\n".join(" switchport trunk allowed vlan 1-4094" for _ in range(lines))
              + "\ninterface Gi0/2\n switchport trunk allowed vlan 10"
              + "\ninterface Gi0/3\n switchport trunk allowed vlan 4000-4094,5\n")
    first, second, third = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    # The lines past the budget add nothing, and don't wipe what came before.
    assert len(first.trunk_vlans) == 4094
    assert second.trunk_vlans == () and third.trunk_vlans == ()

    # A list the budget runs out partway through adds nothing either.
    almost = MAX_EXPANDED_VLANS // 4094
    config = ("interface Gi0/1\n"
              + "\n".join(" switchport trunk allowed vlan 1-4093" for _ in range(almost))
              + "\ninterface Gi0/2\n switchport trunk allowed vlan 1-4094\n")
    *_, last = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert last.trunk_vlans == ()

    mikrotik = ("/interface bridge vlan\n"
                + "\n".join("add bridge=br1 vlan-ids=1-4094" for _ in range(lines))
                + "\nadd bridge=br1 tagged=ether1 vlan-ids=10\n")
    assert parse_interfaces(mikrotik, ConfigFormat.MIKROTIK) == []  # the line adds nothing


@pytest.mark.parametrize("tail, expected", [
    ("   ", (10, 20)),  # a bare list naming no VLAN is rejected: no change
    ("add  ", (10, 20)),  # an empty add or remove adds nothing
    ("remove ", (10, 20)),
    ("except", ()),  # except replaces the list with "all but": none stated
    ("addfoo", (10, 20)),  # not a keyword: a list that holds no IDs
    ("none", ()),  # an explicit empty list
])
def test_an_empty_trunk_list_keeps_its_meaning(tail, expected):
    config = ("interface Gi0/1\n switchport trunk allowed vlan 10,20\n"
              f" switchport trunk allowed vlan {tail}\n")
    (port,) = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert port.vlan_mode is VlanMode.TRUNK
    assert port.trunk_vlans == expected


@pytest.mark.parametrize("chunk", [1, 2, 3, 7])
@settings(max_examples=200, deadline=None)
@given(st.text(alphabet="ab \t\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029{}", max_size=30))
def test_config_lines_split_exactly_as_splitlines(chunk, text):
    """Lines are read a chunk at a time; at any chunk size they are the
    same lines str.splitlines() gives, every kind of break included."""
    from netplanner.domain import config_interfaces

    original = config_interfaces._LINES_CHUNK
    config_interfaces._LINES_CHUNK = chunk
    try:
        assert list(config_interfaces._lines(text)) == text.splitlines()
    finally:
        config_interfaces._LINES_CHUNK = original


def test_ubiquiti_blocks_past_the_depth_limit_are_counted_not_kept():
    """Real configs nest a few levels; an address in blocks deeper than
    the limit is ignored, and closing them returns to the name outside."""
    from netplanner.domain.config_interfaces import _UBIQUITI_MAX_DEPTH

    deep = _UBIQUITI_MAX_DEPTH + 5
    config = "\n".join(
        ["interfaces {", "ethernet eth1 {"] + ["x {"] * deep
        + ["address 10.0.0.1/24"] + ["}"] * deep + ["address 10.0.0.2/24", "}", "}"])
    ports = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.UBIQUITI)}
    assert ports == {"eth1": "10.0.0.2/24"}


def test_ubiquiti_interface_block_nested_in_other_blocks_names_nothing():
    """#220: an interface-type block counts only directly inside the
    top-level interfaces block (or at a fragment's top level), at any
    depth past that it is some other block."""
    from netplanner.domain.config_interfaces import _UBIQUITI_MAX_DEPTH

    config = "\n".join(
        ["x {"] * (_UBIQUITI_MAX_DEPTH - 1)
        + ["ethernet eth2 {", "address 10.0.2.1/24", "}"]
        + ["}"] * (_UBIQUITI_MAX_DEPTH - 1))
    assert parse_interfaces(config, ConfigFormat.UBIQUITI) == []


def test_ubiquiti_interface_blocks_outside_interfaces_do_not_override_it():
    """#220: an `ethernet eth0` block under `service` doesn't replace the
    real interface's address, and an IPsec peer's `tunnel 1` names no
    interface "1"."""
    config = (
        "interfaces {\n"
        "    ethernet eth0 {\n"
        "        address 10.0.0.1/24\n"
        "    }\n"
        "}\n"
        "service {\n"
        "    ethernet eth0 {\n"
        "        address 10.0.0.9/32\n"
        "    }\n"
        "}\n"
        "vpn {\n"
        "    ipsec {\n"
        "        site-to-site {\n"
        "            peer 192.0.2.7 {\n"
        "                tunnel 1 {\n"
        "                    address 198.51.100.1/30\n"
        "                    vif 5 {\n"
        "                        address 198.51.100.5/30\n"
        "                    }\n"
        "                }\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [("eth0", "10.0.0.1/24")]


def test_ubiquiti_fragment_interface_block_at_top_level_still_counts():
    """A fragment with no interfaces wrapper keeps working, vif and all;
    an interfaces block nested in another block is no wrapper."""
    fragment = (
        "ethernet eth3 {\n    address 10.0.3.1/24\n"
        "    vif 7 {\n        address 10.0.7.1/24\n    }\n}\n"
    )
    parsed = parse_interfaces(fragment, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [
        ("eth3", "10.0.3.1/24"), ("eth3.7", "10.0.7.1/24")]
    nested = (
        "x {\n    interfaces {\n        ethernet eth4 {\n"
        "            address 10.0.4.1/24\n        }\n    }\n}\n"
    )
    assert parse_interfaces(nested, ConfigFormat.UBIQUITI) == []


def test_ubiquiti_vifs_of_an_interface_with_a_dot_in_its_name_still_count():
    """A dot in an interface's own name doesn't make it a vif: the brace
    form names eth0.5's vif 7 eth0.5.7, as the set form does."""
    config = (
        "interfaces {\n"
        "    ethernet eth0.5 {\n"
        "        vif 7 {\n"
        "            address 10.5.7.1/24\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [("eth0.5.7", "10.5.7.1/24")]


@pytest.mark.parametrize("kind, name", [
    ("bonding", "bond0"), ("wireguard", "wg0"), ("tunnel", "tun0"), ("vti", "vti1"),
    ("dummy", "dum0"), ("pseudo-ethernet", "peth0"), ("ipv6-tunnel", "v6tun0"),
    ("vxlan", "vxlan10"),
])
def test_ubiquiti_reads_every_vyos_interface_type(kind, name):
    """#179: addresses on bonding, wireguard, tunnel and the other VyOS
    interface types sync, in the set form and the brace form alike."""
    set_form = f"set interfaces {kind} {name} address '10.0.0.1/24'\n"
    brace_form = (
        "interfaces {\n"
        f"    {kind} {name} {{\n"
        "        address 10.0.0.1/24\n"
        "    }\n"
        "}\n"
    )
    for config in (set_form, brace_form):
        parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
        assert [(p.name, p.ip_address) for p in parsed] == [(name, "10.0.0.1/24")]


def test_ubiquiti_bonding_vifs_sync():
    """A bond's tagged sub-interfaces are named like an ethernet's."""
    config = "set interfaces bonding bond0 vif 20 address '10.0.20.1/24'\n"
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [("bond0.20", "10.0.20.1/24")]


def test_ubiquiti_edgeos_pppoe_block_names_no_interface():
    """EdgeOS nests `pppoe 0 {` inside an ethernet block; it names no
    interface "0", and the ethernet keeps its own address."""
    config = (
        "interfaces {\n"
        "    ethernet eth0 {\n"
        "        address 192.0.2.1/24\n"
        "        pppoe 0 {\n"
        "            address 198.51.100.9/32\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [("eth0", "192.0.2.1/24")]


def test_ubiquiti_stray_unclosed_block_does_not_hide_the_interfaces():
    """A line ending in "{" that never closes (a hand-edited value, say)
    doesn't push the top-level interfaces block down a level: an
    "interfaces {" line at column 0 starts again from the top."""
    config = (
        "firewall {\n"
        "    name WAN {\n"
        "        description foo{\n"
        "    }\n"
        "}\n"
        "interfaces {\n"
        "    ethernet eth0 {\n"
        "        address 10.0.0.1/24\n"
        "    }\n"
        "}\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [("eth0", "10.0.0.1/24")]


@pytest.mark.parametrize("value", [
    # Not an address ipaddress reads.
    "10.0.0/24", "10.0.0.1/33", "300.0.0.1/24", "10.0.0.1/", "1", "10..0.1/24", "10.0.0.1/24/8",
    # Forms ipaddress reads but VyOS and EdgeOS never write.
    "10.0.0.1/255.255.255.0", "10.0.0.1/0.0.0.255", "10.0.0.1/024", "10.0.0.1/0",
    # Not a host address an interface can carry.
    "10.0.0.0/24", "10.0.0.255/24", "127.0.0.1/8", "224.0.0.1/24",
    "240.0.0.1/24", "255.255.255.255",
    "0.0.0.0",  # noqa: S104 - an address string under test, nothing binds to it
])
def test_ubiquiti_values_that_are_no_interface_address_are_skipped(value):
    """#180: a digits-dots-slashes value that isn't an IPv4 host address
    in A.B.C.D or A.B.C.D/N form doesn't sync, in set or brace form, and
    doesn't replace a good address already read for the interface."""
    set_form = (
        "set interfaces ethernet eth0 address '192.0.2.1/24'\n"
        f"set interfaces ethernet eth0 address '{value}'\n"
    )
    brace_form = (
        "interfaces {\n    ethernet eth0 {\n        address 192.0.2.1/24\n"
        f"        address {value}\n    }}\n}}\n"
    )
    for config in (set_form, brace_form):
        parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
        assert [(p.name, p.ip_address) for p in parsed] == [("eth0", "192.0.2.1/24")]


@pytest.mark.parametrize("value", [
    "192.0.2.1", "192.0.2.1/24", "10.0.0.0/31", "10.0.0.1/31", "10.255.255.1/32",
])
def test_ubiquiti_host_addresses_are_kept(value):
    """A bare address, a /24 host, both ends of a /31 point-to-point link
    and a /32 loopback are all kept as written."""
    parsed = parse_interfaces(f"set interfaces ethernet eth0 address {value}\n",
                              ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [("eth0", value)]


def test_ubiquiti_interface_with_several_addresses_keeps_the_first():
    """#181: a later address on the same interface doesn't replace the
    first one in the file, in set or brace form (here in the sorted order
    a VyOS export lists them)."""
    set_form = (
        "set interfaces ethernet eth1 address '10.0.0.1/24'\n"
        "set interfaces ethernet eth1 address '192.0.2.1/24'\n"
    )
    brace_form = (
        "interfaces {\n    ethernet eth1 {\n        address 10.0.0.1/24\n"
        "        address 192.0.2.1/24\n    }\n}\n"
    )
    for config in (set_form, brace_form):
        parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
        assert [(p.name, p.ip_address) for p in parsed] == [("eth1", "10.0.0.1/24")]


def test_ubiquiti_first_is_first_in_the_file_across_both_forms():
    """With set lines and brace blocks mixed, the address earlier in the
    file wins, whichever form it is in."""
    brace_then_set = (
        "interfaces {\n    ethernet eth1 {\n        address 192.0.2.1/24\n    }\n}\n"
        "set interfaces ethernet eth1 address '10.0.0.1/24'\n"
    )
    set_then_brace = (
        "set interfaces ethernet eth1 address '10.0.0.1/24'\n"
        "interfaces {\n    ethernet eth1 {\n        address 192.0.2.1/24\n    }\n}\n"
    )
    for config, first in ((brace_then_set, "192.0.2.1/24"), (set_then_brace, "10.0.0.1/24")):
        parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
        assert [(p.name, p.ip_address) for p in parsed] == [("eth1", first)]


@pytest.mark.parametrize("bad", ["10.0.0/24", "10.0.0.0/24", "10.0.0.1/255.255.255.0"])
def test_ubiquiti_skipped_value_neither_syncs_nor_blocks_a_later_one(bad):
    """#180 with #181: a value that is no interface address is skipped
    even when it comes first, so the valid address after it is kept, and
    on its own it syncs nothing."""
    set_line = "set interfaces ethernet eth1 address '{}'\n"
    brace = "interfaces {{\n    ethernet eth1 {{\n{}    }}\n}}\n"
    brace_line = "        address {}\n"
    cases = [
        (set_line.format(bad) + set_line.format("10.0.0.5/24"), [("eth1", "10.0.0.5/24")]),
        (brace.format(brace_line.format(bad) + brace_line.format("10.0.0.5/24")),
         [("eth1", "10.0.0.5/24")]),
        (set_line.format(bad), []),
        (brace.format(brace_line.format(bad)), []),
    ]
    for config, expected in cases:
        parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
        assert [(p.name, p.ip_address) for p in parsed] == expected


@pytest.mark.parametrize("bad", ["10.0.0/24", "10.0.0.0/24", "10.0.0.1/33", "garbage",
                                 "10.0.0.1/255.255.255.0"])
def test_mikrotik_values_that_are_no_interface_address_are_skipped(bad):
    """#241: an /ip address value that isn't an IPv4 host address doesn't
    sync, doesn't add the interface on its own, and doesn't replace a
    good address for it."""
    alone = f"/ip address\nadd address={bad} interface=ether1\n"
    assert parse_interfaces(alone, ConfigFormat.MIKROTIK) == []
    after_good = (
        "/ip address\nadd address=192.0.2.1/24 interface=ether1\n"
        f"add address={bad} interface=ether1\n"
    )
    parsed = parse_interfaces(after_good, ConfigFormat.MIKROTIK)
    assert [(p.name, p.ip_address) for p in parsed] == [("ether1", "192.0.2.1/24")]


@pytest.mark.parametrize("line, kept", [
    ("add address=192.0.2.1 interface=ether1", "192.0.2.1"),
    ("add address=10.255.255.1/32 interface=ether1", "10.255.255.1/32"),
    ("add address=10.0.0.0/31 interface=ether1", "10.0.0.0/31"),
    ('add address="192.0.2.1/24" interface="ether1"', "192.0.2.1/24"),
    ("add address=10.0.0.1 network=10.0.0.2 interface=ether1", "10.0.0.1"),
])
def test_mikrotik_addresses_routeros_writes_still_sync(line, kept):
    """#241: a bare address, a /32 loopback, a /31 network end, a quoted
    value and a point-to-point address with network= all still sync."""
    parsed = parse_interfaces(f"/ip address\n{line}\n", ConfigFormat.MIKROTIK)
    assert [(p.name, p.ip_address) for p in parsed] == [("ether1", kept)]


def test_mikrotik_skipped_address_uses_no_slot_and_sets_no_position():
    """A rejected value doesn't count against the interface budget, and a
    name first seen with one takes its position from where it is next
    seen."""
    from netplanner.domain.config_interfaces import MAX_INTERFACES

    bad = "".join(f"add address=10.0.0.0/24 interface=bad{i}\n" for i in range(MAX_INTERFACES))
    config = f"/ip address\n{bad}add address=192.0.2.1/24 interface=ether1\n"
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.ip_address) for p in parsed] == [("ether1", "192.0.2.1/24")]

    config = (
        "/ip address\nadd address=10.0.0.0/24 interface=ether2\n"
        "/interface bridge port\nadd bridge=br0 interface=ether1 pvid=10\n"
        "add bridge=br0 interface=ether2 pvid=20\n"
    )
    assert [p.name for p in parse_interfaces(config, ConfigFormat.MIKROTIK)] == [
        "ether1", "ether2"]


@pytest.mark.parametrize("line", [
    "set [ find interface=ether1 ] address=10.0.0.9/24",
    "set [find interface=ether1] address=10.0.0.9/24",
    "set [ find comment=lan2 interface=ether1 ] address=10.0.0.9/24",
    "set 0 address=10.0.0.9/24 interface=ether1",
    "set [ find interface=ether1 ] disabled=yes",
])
def test_mikrotik_set_lines_on_ip_address_are_not_read(line):
    """#246: on /ip address only `add` lines are read; a `set` edits
    entries the parser can't resolve, so it changes nothing, and a second
    `add` for the interface is ignored."""
    config = (
        "/ip address\nadd address=10.0.0.1/24 interface=ether1\n"
        "add address=10.0.0.2/24 interface=ether1\n" + line + "\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.ip_address) for p in parsed] == [("ether1", "10.0.0.1/24")]
    assert parse_interfaces("/ip address\n" + line + "\n", ConfigFormat.MIKROTIK) == []


@pytest.mark.parametrize("flag", ["yes", "true"])
def test_mikrotik_disabled_entries_on_every_path_add_nothing(flag):
    """#316: a disabled bridge port, bridge VLAN or VLAN interface isn't
    in effect either, so it adds no VLAN and no name; an enabled entry
    after it, or one marked disabled=no, is read as usual."""
    config = (
        "/interface bridge port\n"
        f"add bridge=bridge1 disabled={flag} interface=ether1 pvid=10\n"
        f"set [ find interface=ether6 ] disabled={flag}\n"
        "add bridge=bridge1 disabled=no interface=ether7 pvid=70\n"
        "/interface bridge vlan\n"
        f"add bridge=bridge1 disabled={flag} tagged=ether2 vlan-ids=20\n"
        f"add bridge=bridge1 disabled={flag} untagged=ether3 vlan-ids=30\n"
        "add bridge=bridge1 tagged=ether2 vlan-ids=21\n"
        "/interface vlan\n"
        f"add disabled={flag} interface=ether4 name=vlan40 vlan-id=40\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.vlan_mode, p.access_vlan, p.trunk_vlans) for p in parsed] == [
        ("ether7", VlanMode.ACCESS, 70, ()),
        ("ether2", VlanMode.TRUNK, None, (21,)),
    ]


def test_mikrotik_an_escaped_quote_keeps_a_comment_one_value():
    """A comment holding an escaped quote is one value, so text after
    the escape, here "disabled=yes", isn't read as a field (#316)."""
    config = (
        "/interface bridge port\n"
        'add bridge=bridge1 comment="say \\"hi\\" disabled=yes ok" interface=ether1 pvid=10\n'
        "/ip address\n"
        'add address=192.0.2.1/24 comment="a \\"b\\" disabled=yes" interface=ether2\n'
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.access_vlan, p.ip_address) for p in parsed] == [
        ("ether1", 10, None), ("ether2", None, "192.0.2.1/24")]


@pytest.mark.parametrize("flag", ["yes", "true"])
def test_mikrotik_disabled_entries_are_skipped(flag):
    """#249: an entry the router isn't using doesn't sync, and doesn't
    block the active one after it."""
    config = (
        f"/ip address\nadd address=10.0.0.1/24 disabled={flag} interface=ether1\n"
        "add address=10.0.0.2/24 interface=ether1\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.ip_address) for p in parsed] == [("ether1", "10.0.0.2/24")]


def test_mikrotik_unspaced_find_filter_names_no_extra_interface():
    """An unquoted value stops at "]", so `[find interface=ether1]` reads
    ether1 on every path, not an interface named "ether1]"."""
    config = (
        "/interface bridge port\nadd bridge=br0 interface=ether1\n"
        "set [find interface=ether1] pvid=10\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [p.name for p in parsed] == ["ether1"]


def test_mikrotik_slash_paths_read_like_space_paths():
    """#250: RouterOS v7's /ip/address and /interface/bridge/port paths
    are the same menus as their spaced forms."""
    config = (
        "/interface/bridge/port\nadd bridge=br0 interface=ether2 pvid=20\n"
        "/ip/address\nadd address=192.0.2.1/24 interface=ether1\n"
        "/interface/vlan\nadd interface=ether3 name=v30 vlan-id=30\n"
    )
    parsed = {p.name: p for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed["ether1"].ip_address == "192.0.2.1/24"
    assert parsed["ether2"].access_vlan == 20
    assert parsed["ether3"].trunk_vlans == (30,)


def test_mikrotik_slash_paths_mix_with_spaced_ones_in_any_case():
    """A file may mix spaced and slashed paths, in any case and with a
    trailing slash; bridge VLAN lists read on the slashed path too."""
    config = (
        "/interface bridge port\nadd bridge=br0 interface=ether2 pvid=20\n"
        "/IP/Address/\nadd address=192.0.2.1/24 interface=ether1\n"
        "/interface/bridge/vlan\nadd bridge=br0 tagged=ether3 vlan-ids=30,40\n"
    )
    parsed = {p.name: p for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed["ether1"].ip_address == "192.0.2.1/24"
    assert parsed["ether2"].access_vlan == 20
    assert parsed["ether3"].trunk_vlans == (30, 40)


@pytest.mark.parametrize("mask, expected", [
    ("255.255.255.0", "10.0.0.1/24"),
    ("255.255.255.252", "10.0.0.1/30"),
    ("255.255.255.255", "10.0.0.1/32"),
    ("128.0.0.0", "10.0.0.1/1"),
    ("0.0.0.255", None),  # wildcard mask
    ("0.0.0.0", None),  # noqa: S104 - an all-zero mask under test, nothing binds to it
    ("255.0.255.0", None),  # not contiguous
])
def test_cisco_ip_address_takes_only_a_netmask(mask, expected):
    """#242: a wildcard mask on `ip address` is a typo IOS never writes,
    not a /24, and an all-zero mask isn't a /0."""
    config = f"interface GigabitEthernet0/1\n ip address 10.0.0.1 {mask}\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert [p.ip_address for p in parsed] == [expected]


@pytest.mark.parametrize("second", [
    " ip address 10.0.1.1 0.0.0.255",  # wildcard mask: a typo
    " ip address 10.0.1.1 255.255.255.0 secondary",
    " ip address 010.0.1.1 255.255.255.0",  # leading zero: rejected
    " ip address 10.0.1.1 255.255.255.2550",  # mask runs on: not a mask
    " ip address 10.0.1.1 255.255.255.0.0",
])
def test_cisco_skipped_or_secondary_line_leaves_the_primary(second):
    """#191: a secondary address, or a line with a rejected address or
    mask, leaves the primary read before it."""
    config = (
        "interface GigabitEthernet0/1\n ip address 10.0.0.1 255.255.255.0\n"
        f"{second}\n!\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert [p.ip_address for p in parsed] == ["10.0.0.1/24"]


def test_cisco_later_primary_replaces_the_address():
    """Re-entering a primary address replaces it, as on the device."""
    config = (
        "interface GigabitEthernet0/1\n ip address 10.0.0.1 255.255.255.0\n"
        " ip address 10.0.1.1 255.255.255.252\n!\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert [p.ip_address for p in parsed] == ["10.0.1.1/30"]


def test_mikrotik_continuation_lines_are_joined():
    """#256: /export wraps a long command with a trailing backslash, after
    a "key=" or inside a quoted string; the backslash and the next
    line's indent go and nothing replaces them, as RouterOS does."""
    config = (
        "/ip address\n"
        "add address=192.0.2.1/24 comment=\"uplink to co\\\n"
        "    re\" \\\n"
        "    interface=\\\n"
        "    ether1 network=192.0.2.0\n"
        "/interface bridge vlan\n"
        "add bridge=br0 tagged=\\\n    ether2,ether3 vlan-ids=\\\n    30\n"
    )
    parsed = {p.name: p for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed["ether1"].ip_address == "192.0.2.1/24"
    assert parsed["ether2"].trunk_vlans == (30,)
    assert parsed["ether3"].trunk_vlans == (30,)


@pytest.mark.parametrize("config", [
    # A comment never continues.
    "# a note \\\n/ip address\nadd address=192.0.2.1/24 interface=ether1\n",
    # A stray backslash doesn't swallow the next /path line.
    "/interface vlan\nadd interface=ether9 vlan-id=5 \\\n"
    "/ip address\nadd address=192.0.2.1/24 interface=ether1\n",
    # An even run of backslashes is escaped, not a continuation.
    "/ip address\nadd address=192.0.2.1/24 interface=ether1 comment=x\\\\\n"
    "add address=192.0.2.9/24 interface=ether2\n",
    # A dangling continuation at the end is still read.
    "/ip address\nadd address=192.0.2.1/24 interface=ether1 \\\n",
])
def test_mikrotik_continuation_edges(config):
    parsed = {p.name: p.ip_address for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed["ether1"] == "192.0.2.1/24"


def test_mikrotik_joined_line_stops_growing_at_the_cap():
    """A run of continuations past the cap is cut there, so one logical
    line can't hold a whole hostile file."""
    from netplanner.domain.config_interfaces import _MIKROTIK_MAX_JOINED, _mikrotik_lines

    content = "add x=1 \\\n" * (_MIKROTIK_MAX_JOINED // 4)
    assert max(len(line) for line, _ in _mikrotik_lines(content)) <= _MIKROTIK_MAX_JOINED


@pytest.mark.parametrize("line", [
    "ip address 10.0.0.0 255.255.255.0",  # network address
    "ip address 10.0.0.255 255.255.255.0",  # broadcast address
    "ip address 127.0.0.1 255.0.0.0",  # loopback
    "ip address 224.0.0.1 255.255.255.0",  # multicast
    "ip address 240.0.0.1 255.255.255.0",  # reserved
    "ip address 255.255.255.255 255.255.255.255",  # limited broadcast
    "ip address 0.1.2.3 255.0.0.0",  # "this network", 0.0.0.0/8
    "ip address 0.0.0.1 255.255.255.252",
])
def test_cisco_address_that_is_no_host_address_is_skipped(line):
    """#253: Cisco keeps only a host address an interface can carry, as
    Ubiquiti and MikroTik do, and a skipped line leaves the primary."""
    alone = f"interface GigabitEthernet0/1\n {line}\n!\n"
    assert [p.ip_address for p in parse_interfaces(alone, ConfigFormat.CISCO_IOS)] == [None]
    after = (
        "interface GigabitEthernet0/1\n ip address 10.0.0.1 255.255.255.0\n"
        f" {line}\n!\n"
    )
    assert [p.ip_address for p in parse_interfaces(after, ConfigFormat.CISCO_IOS)] == [
        "10.0.0.1/24"]


@pytest.mark.parametrize("line, expected", [
    # Both ends of a /31 point-to-point link.
    ("ip address 10.0.0.0 255.255.255.254", "10.0.0.0/31"),
    ("ip address 10.0.0.1 255.255.255.254", "10.0.0.1/31"),
    ("ip address 10.255.255.1 255.255.255.255", "10.255.255.1/32"),
    # Private, link-local and shared address space all carry interfaces.
    ("ip address 192.168.1.1 255.255.255.0", "192.168.1.1/24"),
    ("ip address 169.254.1.1 255.255.0.0", "169.254.1.1/16"),
    ("ip address 100.64.0.1 255.192.0.0", "100.64.0.1/10"),
])
def test_cisco_host_addresses_are_kept(line, expected):
    config = f"interface GigabitEthernet0/1\n {line}\n!\n"
    assert [p.ip_address for p in parse_interfaces(config, ConfigFormat.CISCO_IOS)] == [expected]


@pytest.mark.parametrize("config, expected", [
    # Set form, bare and with a subnet mask, quoted as VyOS writes it.
    ("set interfaces openvpn vtun0 local-address '10.255.1.1'\n", "10.255.1.1"),
    ("set interfaces openvpn vtun0 local-address 10.255.1.1 subnet-mask 255.255.255.0\n",
     "10.255.1.1/24"),
    ("set interfaces openvpn vtun0 local-address '10.255.1.1'\n"
     "set interfaces openvpn vtun0 local-address '10.255.1.1' subnet-mask '255.255.255.252'\n",
     "10.255.1.1/30"),
    # Brace form, as a line and as a block holding the mask.
    ("interfaces {\n    openvpn vtun0 {\n        local-address 10.255.1.1\n"
     "        mode site-to-site\n    }\n}\n", "10.255.1.1"),
    ("interfaces {\n    openvpn vtun0 {\n        local-address 10.255.1.1 {\n"
     "            subnet-mask 255.255.255.0\n        }\n    }\n}\n", "10.255.1.1/24"),
    # An empty local-address block, as EdgeOS prints one, gives the bare
    # address; so does one cut off before its "}".
    ("interfaces {\n    openvpn vtun0 {\n        local-address 10.255.1.1 {\n"
     "        }\n        mode site-to-site\n    }\n}\n", "10.255.1.1"),
    ("openvpn vtun0 {\n    local-address 10.255.1.1 {\n", "10.255.1.1"),
    # Masked, then bare: the mask stands. Bare, then a masked block: the
    # mask is added. Two addresses: the first is kept.
    ("set interfaces openvpn vtun0 local-address 10.255.1.1 subnet-mask 255.255.255.0\n"
     "set interfaces openvpn vtun0 local-address 10.255.1.1\n", "10.255.1.1/24"),
    ("openvpn vtun0 {\n    local-address 10.255.1.1\n    local-address 10.255.1.1 {\n"
     "        subnet-mask 255.255.255.0\n    }\n}\n", "10.255.1.1/24"),
    ("set interfaces openvpn vtun0 local-address 10.255.1.1\n"
     "set interfaces openvpn vtun0 local-address 10.255.2.1\n", "10.255.1.1"),
])
def test_ubiquiti_openvpn_local_address_syncs(config, expected):
    """#225: an OpenVPN interface's address is its local-address, with
    the prefix its subnet-mask gives, in set and brace form."""
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [("vtun0", expected)]


@pytest.mark.parametrize("config", [
    # A wildcard mask, or a mask that makes the address a network address.
    "set interfaces openvpn vtun0 local-address 10.255.1.1 subnet-mask 0.0.0.255\n",
    "set interfaces openvpn vtun0 local-address 10.255.1.0 subnet-mask 255.255.255.0\n",
    "interfaces {\n    openvpn vtun0 {\n        local-address 10.255.1.0 {\n"
    "            subnet-mask 255.255.255.0\n        }\n    }\n}\n",
    # A malformed mask, in either form.
    "set interfaces openvpn vtun0 local-address 10.0.0.1 subnet-mask 255.255.0.0/16\n",
    "set interfaces openvpn vtun0 local-address 10.0.0.1 subnet-mask 255.255.255.0x\n",
    "interfaces {\n    openvpn vtun0 {\n        local-address 10.0.0.1 {\n"
    "            subnet-mask 255.255.255.0/8\n        }\n    }\n}\n",
    # A local-address block whose value isn't a plain address, and an
    # address line inside an OpenVPN block.
    "openvpn vtun0 {\n    local-address 10.255.1.1/24 {\n    }\n}\n",
    "openvpn vtun0 {\n    address 10.9.9.9/24\n}\n",
    # A remote-address is the far end's, not this interface's.
    "set interfaces openvpn vtun0 remote-address 10.255.1.2\n",
    "interfaces {\n    openvpn vtun0 {\n        remote-address 10.255.1.2\n    }\n}\n",
])
def test_ubiquiti_openvpn_rejected_mask_or_remote_address_syncs_nothing(config):
    assert parse_interfaces(config, ConfigFormat.UBIQUITI) == []


def test_ubiquiti_openvpn_beside_other_interfaces_and_detection():
    """An OpenVPN interface syncs beside the others, and a config holding
    only OpenVPN lines is detected as Ubiquiti."""
    from netplanner.domain.entities import detect_config_format

    config = (
        "set interfaces ethernet eth0 address '192.0.2.1/24'\n"
        "set interfaces openvpn vtun0 local-address '10.255.1.1'\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.UBIQUITI)
    assert [(p.name, p.ip_address) for p in parsed] == [
        ("eth0", "192.0.2.1/24"), ("vtun0", "10.255.1.1")]
    for only in ("# vpn\nset interfaces openvpn vtun0 local-address '10.255.1.1'\n",
                 "interfaces {\n    openvpn vtun0 {\n        local-address 10.255.1.1\n"
                 "    }\n}\n"):
        assert detect_config_format(only) is ConfigFormat.UBIQUITI


@pytest.mark.parametrize("line", [
    "/ip address add address=192.0.2.1/24 interface=ether1",
    "/ip/address add address=192.0.2.1/24 interface=ether1",
    "/ip/address/add address=192.0.2.1/24 interface=ether1",
    "/IP Address add address=192.0.2.1/24 interface=ether1",
])
def test_mikrotik_one_line_command_is_read_in_its_menu(line):
    """#255: a one-line command runs in its menu without making it the
    current one, so the entry is read and the lines after it stay under
    the path before it."""
    config = (
        "/interface bridge port\nadd bridge=br0 interface=ether2 pvid=20\n"
        f"{line}\n"
        "add bridge=br0 interface=ether3 pvid=30\n"
    )
    parsed = {p.name: p for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed["ether1"].ip_address == "192.0.2.1/24"
    assert parsed["ether3"].access_vlan == 30  # still under bridge port


def test_mikrotik_menu_named_like_a_command_word_is_a_plain_path():
    """Only a whole `add`/`set` word after the menu makes a command: a
    menu such as /ip firewall address-list is still just a path."""
    config = (
        "/ip firewall address-list\nadd address=192.0.2.1 list=allow\n"
        "/ip address\nadd address=192.0.2.1/24 interface=ether1\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.ip_address) for p in parsed] == [("ether1", "192.0.2.1/24")]


@pytest.mark.parametrize("config, expected", [
    # A one-line set in another menu, and one before any path line.
    ("/interface vlan set [ find name=v10 ] interface=ether5 vlan-id=10\n",
     {"ether5": ((10,), None)}),
    ("/interface bridge port add bridge=br0 interface=ether6 pvid=60\n",
     {"ether6": ((), 60)}),
    # A tab before the command word.
    ("/interface bridge port\tadd bridge=br0 interface=ether6 pvid=60\n",
     {"ether6": ((), 60)}),
    # A wrapped one-line command.
    ("/interface bridge port add bridge=br0 \\\n    interface=ether6 pvid=60\n",
     {"ether6": ((), 60)}),
])
def test_mikrotik_one_line_command_forms(config, expected):
    parsed = {p.name: (p.trunk_vlans, p.access_vlan)
              for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed == expected


def test_mikrotik_other_one_line_verbs_keep_the_current_menu():
    """remove, print and the like run in their menu too, so the lines
    after them stay under the path before them; only add/set are read."""
    config = (
        "/interface bridge port\n"
        "/ip address remove [ find ]\n"
        '/ip address print where comment="a add b"\n'
        "add bridge=br0 interface=ether3 pvid=30\n"
    )
    parsed = {p.name: p.access_vlan for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}
    assert parsed == {"ether3": 30}


@pytest.mark.parametrize("config", [
    # A script body in braces.
    "/system script\nadd name=x source={\n"
    "    /ip address add address=192.0.2.9/24 interface=ether9\n}\n",
    # A script body in a wrapped quoted string.
    '/system script\nadd name=x source=":log info a;\\\n'
    "    /ip address add address=192.0.2.9/24 interface=ether9;\\\n"
    '    :log info b"\n',
    # Commands chained with ";" on one line.
    "/ip address add address=192.0.2.9/24 interface=ether1; "
    "/interface vlan add interface=ether9 vlan-id=5 name=v5\n",
])
def test_mikrotik_script_text_and_chained_commands_are_not_config(config):
    """#255: an indented /path line is script text, not config, and a
    one-line command chained with ";" isn't read, so no port picks up
    another command's fields."""
    assert "ether9" not in {p.name for p in parse_interfaces(config, ConfigFormat.MIKROTIK)}


@pytest.mark.parametrize("opener", [
    "interface range Gi0/1 - 4", "interface Range Gi0/1 - 4", "interface ran Gi0/1 - 4",
    "int range Gi0/1 - 4", "interface Ethernet1/1-4", "interface Gi1/0/1-4",
    "interface Ethernet1/1, Ethernet1/3", "interface ethernet 1/1-4",
])
def test_cisco_multi_port_block_is_skipped(opener):
    """#190: a range, list or dash range names no one port, so its block
    yields no bogus port and puts nothing on the port above it."""
    config = (
        "interface GigabitEthernet0/0\n ip address 192.0.2.1 255.255.255.0\n"
        f"{opener}\n switchport mode access\n switchport access vlan 10\n"
        "interface GigabitEthernet0/5\n switchport access vlan 20\n!\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert [(p.name, p.ip_address, p.vlan_mode, p.access_vlan) for p in parsed] == [
        ("GigabitEthernet0/0", "192.0.2.1/24", None, None),
        ("GigabitEthernet0/5", None, VlanMode.ACCESS, 20),
    ]


@pytest.mark.parametrize("config", [
    "interface range Gi0/1 - 4\n switchport access vlan 10\n!\n",  # ended by "!"
    "interface range Gi0/1 - 4\n switchport access vlan 10\n",  # at the end
])
def test_cisco_range_block_alone_gives_nothing(config):
    assert parse_interfaces(config, ConfigFormat.CISCO_IOS) == []


@pytest.mark.parametrize("opener, name", [
    ("interface Vlan 10", "Vlan10"),
    ("interface Port-channel 1", "Port-channel1"),
    ("int GigabitEthernet0/2", "GigabitEthernet0/2"),
    ("inter Loopback0", "Loopback0"),
])
def test_cisco_spaced_and_abbreviated_interface_names(opener, name):
    """A bare type with its number after a space is one port, and IOS's
    abbreviated `int` opens a block like `interface`."""
    config = f"{opener}\n ip address 192.0.2.1 255.255.255.0\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert [(p.name, p.ip_address) for p in parsed] == [(name, "192.0.2.1/24")]


def test_mirror_leaves_a_terminal_without_ip_or_vlan():
    """#193: a config line matching a terminal (field wiring, not a
    network port) leaves it exactly as it was, and it isn't added again;
    sync_outcome() names it for the caller to report."""
    from netplanner.domain.config_interfaces import sync_outcome

    terminal = Interface(name="Gi0/1", terminal=True, vlan_mode=VlanMode.ACCESS,
                         access_vlan=5)
    existing = [terminal, Interface(name="Gi0/2")]
    parsed = [
        ParsedInterface(name="GigabitEthernet0/1", ip_address="192.0.2.1/24",
                        vlan_mode=VlanMode.TRUNK, trunk_vlans=(10, 20)),
        ParsedInterface(name="GigabitEthernet0/2", ip_address="192.0.2.2/24"),
    ]
    result = mirror_interfaces(existing, parsed)
    assert len(result) == 2
    assert result[0] == terminal
    assert result[1].ip_address == "192.0.2.2/24"
    assert sync_outcome(existing, parsed).terminals == ("Gi0/1",)


@pytest.mark.parametrize("lines, expected", [
    # No finite list: the port's own trunk list is left as it is.
    ([" switchport mode trunk"], [5, 6]),
    ([" switchport mode trunk", " switchport trunk allowed vlan all"], [5, 6]),
    ([" switchport trunk allowed vlan except 7"], [5, 6]),
    ([" switchport trunk allowed vlan 10,20", " switchport trunk allowed vlan all"], [5, 6]),
    ([" switchport trunk allowed vlan 10,20", " switchport trunk allowed vlan except 7"], [5, 6]),
    ([" switchport trunk allowed vlan remove 5"], [5, 6]),
    ([" switchport trunk allowed vlan all", " switchport trunk allowed vlan add 30"], [5, 6]),
    ([" switchport trunk allowed vlan except 7", " switchport trunk allowed vlan remove 9"],
     [5, 6]),
    ([" switchport trunk allowed vlan foo"], [5, 6]),  # a typo changes nothing
    ([" switchport trunk allowed vlan 10,20", " switchport trunk allowed vlan add 30"],
     [10, 20, 30]),
    ([" switchport trunk allowed vlan 10,20", " switchport trunk allowed vlan add 30",
      " switchport trunk allowed vlan remove 10"], [20, 30]),
    # A stated list, "none" included, replaces it.
    ([" switchport trunk allowed vlan 10,20"], [10, 20]),
    ([" switchport trunk allowed vlan none"], []),
])
def test_cisco_trunk_without_a_finite_list_leaves_the_ports_vlans(lines, expected):
    """#189: a trunk that allows every VLAN (or all but some) gives no list,
    so sync keeps the port's trunk VLANs rather than clearing them."""
    config = "interface Gi0/1\n" + "\n".join(lines) + "\n!\n"
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    existing = [Interface(name="Gi0/1", vlan_mode=VlanMode.TRUNK, trunk_vlans=[5, 6])]
    (port,) = mirror_interfaces(existing, parsed)
    assert port.vlan_mode is VlanMode.TRUNK
    assert port.trunk_vlans == expected


def test_ports_sharing_a_match_key_sync_by_exact_name_or_not_at_all():
    """#187: where several ports share a key, the one named as the config
    writes it (ignoring case) is the match; with none so named, or two
    with the same name, the entry is left out and reported, never
    applied to just one of them."""
    from netplanner.domain.config_interfaces import sync_outcome

    existing = [Interface(name="Gi0/1"), Interface(name="Gig0/1"), Interface(name="Ten0/1"),
                Interface(name="Te0/2"), Interface(name="te0/2")]
    parsed = [
        ParsedInterface(name="gig0/1", ip_address="192.0.2.1/24"),  # exact: Gig0/1
        ParsedInterface(name="GigabitEthernet0/1", ip_address="192.0.2.2/24"),  # neither
        ParsedInterface(name="TenGigabitEthernet0/1", ip_address="192.0.2.3/24"),  # one port
        ParsedInterface(name="Te0/2", ip_address="192.0.2.4/24"),  # two exact: ambiguous
        ParsedInterface(name="GigabitEthernet0/1", ip_address="192.0.2.5/24"),  # named once
        ParsedInterface(name="Gi0/9", ip_address="192.0.2.6/24"),  # new
        ParsedInterface(name="GigabitEthernet0/9", ip_address="192.0.2.7/24"),  # matches the new
    ]
    result = {i.name: i.ip_address for i in mirror_interfaces(existing, parsed)}
    assert result == {
        "Gi0/1": None, "Gig0/1": "192.0.2.1/24", "Ten0/1": "192.0.2.3/24",
        "Te0/2": None, "te0/2": None, "Gi0/9": "192.0.2.7/24",
    }
    outcome = sync_outcome(existing, parsed)
    assert outcome.applied == 4
    assert outcome.terminals == ()
    assert outcome.ambiguous == (
        ("GigabitEthernet0/1", ("Gi0/1", "Gig0/1")), ("Te0/2", ("Te0/2", "te0/2")),
    )


def test_a_terminal_two_config_entries_match_is_named_once():
    from netplanner.domain.config_interfaces import SyncOutcome, sync_outcome

    existing = [Interface(name="Gi0/1", terminal=True)]
    parsed = [ParsedInterface(name="Gi0/1", ip_address="192.0.2.1/24"),
              ParsedInterface(name="GigabitEthernet0/1", ip_address="192.0.2.2/24")]
    assert sync_outcome(existing, parsed) == SyncOutcome(0, ("Gi0/1",), ())


def test_terminals_sharing_a_key_with_a_port_dont_make_it_ambiguous():
    """A terminal takes no values, so beside one real port it isn't a
    candidate; with only terminals, the entry is a terminal match."""
    from netplanner.domain.config_interfaces import SyncOutcome, sync_outcome

    existing = [Interface(name="Gi0/1", terminal=True), Interface(name="Gig0/1"),
                Interface(name="Gi0/2", terminal=True), Interface(name="Gig0/2", terminal=True),
                Interface(name="Gi0/3"), Interface(name="Gig0/3"),
                Interface(name="Gi0/3", terminal=True)]
    parsed = [ParsedInterface(name="GigabitEthernet0/1", ip_address="192.0.2.1/24"),
              ParsedInterface(name="GigabitEthernet0/2", ip_address="192.0.2.2/24"),
              ParsedInterface(name="GigabitEthernet0/3", ip_address="192.0.2.3/24")]
    result = mirror_interfaces(existing, parsed)
    assert [i.ip_address for i in result] == ["192.0.2.1/24" if i == 1 else None for i in range(7)]
    assert sync_outcome(existing, parsed) == SyncOutcome(
        1, ("Gi0/2",), (("GigabitEthernet0/3", ("Gi0/3", "Gig0/3")),))


def test_exactly_named_terminals_leave_a_port_the_config_doesnt_name_alone():
    """Two ports named as the config names it, both terminals, make a
    terminal match: the network port that merely shares the key takes
    nothing (#315)."""
    from netplanner.domain.config_interfaces import SyncOutcome, sync_outcome

    existing = [Interface(name="Gig0/7"), Interface(name="Gi0/7", terminal=True),
                Interface(name="GI0/7", terminal=True)]
    parsed = [ParsedInterface(name="Gi0/7", ip_address="192.0.2.1/24")]
    result = mirror_interfaces(existing, parsed)
    assert [i.ip_address for i in result] == [None, None, None]
    assert sync_outcome(existing, parsed) == SyncOutcome(0, ("Gi0/7",), ())


IOS_XR_CONFIG = """!! Building configuration...
!! IOS XR Configuration 7.5.2
!! Last configuration change at Sat Dec  5 10:00:00 2026 by admin
!
hostname xr-example
interface Bundle-Ether10
 description uplink
 ipv4 address 192.0.2.1 255.255.255.0
!
interface MgmtEth0/RP0/CPU0/0
 ipv4 address 198.51.100.10 255.255.255.0
!
interface preconfigure TenGigE0/0/0/5
 ipv4 address 203.0.113.1 255.255.255.252
!
interface HundredGigE0/0/0/1
 shutdown
!
end
"""


def test_an_ios_xr_running_config_is_detected_and_read():
    """#282: the IOS XR banner marks a Cisco config; `ipv4 address` gives
    the IP; `interface preconfigure X` is port X; and the ports match the
    XR short names (#280)."""
    from netplanner.domain.entities import detect_config_format

    assert detect_config_format(IOS_XR_CONFIG, "xr.cfg") is ConfigFormat.CISCO_IOS
    parsed = parse_interfaces(IOS_XR_CONFIG, ConfigFormat.CISCO_IOS)
    assert [(p.name, p.ip_address) for p in parsed] == [
        ("Bundle-Ether10", "192.0.2.1/24"),
        ("MgmtEth0/RP0/CPU0/0", "198.51.100.10/24"),
        ("TenGigE0/0/0/5", "203.0.113.1/30"),
        ("HundredGigE0/0/0/1", None),
    ]
    existing = [Interface(name="BE10"), Interface(name="Mg0/RP0/CPU0/0"),
                Interface(name="Te0/0/0/5"), Interface(name="Hu0/0/0/1")]
    result = mirror_interfaces(existing, parsed)
    assert [i.ip_address for i in result] == [
        "192.0.2.1/24", "198.51.100.10/24", "203.0.113.1/30", None]


def test_ipv4_address_takes_the_cisco_address_rules():
    """`ipv4 address` follows `ip address`'s rules: a secondary is skipped
    and a wildcard mask is refused."""
    config = (
        "interface Gi0/0/0/0\n ipv4 address 192.0.2.1 255.255.255.0\n"
        " ipv4 address 192.0.2.9 255.255.255.0 secondary\n!\n"
        "interface Gi0/0/0/1\n ipv4 address 192.0.2.17 0.0.0.255\n!\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert [p.ip_address for p in parsed] == ["192.0.2.1/24", None]


def test_a_port_named_preconfigure_still_reads():
    """Only `preconfigure` followed by a name is IOS-XR's keyword."""
    parsed = parse_interfaces("interface preconfigure\n!\n", ConfigFormat.CISCO_IOS)
    assert [p.name for p in parsed] == ["preconfigure"]


def test_ios_xr_sub_modes_prefix_form_and_abbreviated_preconfigure():
    """An indented `!` closing an IOS-XR sub-mode doesn't end the
    interface; `ipv4 address A/N` gives A/N under the host-address rule;
    `int pre X` is port X (#282)."""
    config = (
        "interface GigabitEthernet0/0/0/1\n ethernet cfm\n  mep domain d1 service s1\n !\n"
        " ipv4 address 192.0.2.1 255.255.255.0\n!\n"
        "interface GigabitEthernet0/0/0/2\n ipv4 address 192.0.2.17/28\n!\n"
        "interface GigabitEthernet0/0/0/3\n ipv4 address 192.0.2.32/28\n!\n"
        "int pre TenGigE0/0/0/6\n ipv4 address 192.0.2.65/30\n!\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.CISCO_IOS)
    assert [(p.name, p.ip_address) for p in parsed] == [
        ("GigabitEthernet0/0/0/1", "192.0.2.1/24"),
        ("GigabitEthernet0/0/0/2", "192.0.2.17/28"),
        ("GigabitEthernet0/0/0/3", None),  # the network address, refused
        ("TenGigE0/0/0/6", "192.0.2.65/30"),
    ]


@pytest.mark.parametrize("text, expected", [
    ("!! IOS XR Admin Configuration 7.5.2\n!\nhostname a\n", "cisco_ios"),
    ("# 2026-12-05 by RouterOS 7.16\n# copied from !! IOS XR Configuration 7.5.2\n", "mikrotik"),
    ("set interfaces ethernet eth0 description '!! IOS XR Configuration'\n"
     "set interfaces ethernet eth0 address 192.0.2.1/24\n", "ubiquiti"),
    ("!! IOS XR Configuration 7.5.2\ninterface Bundle-Ether1\n"
     " description link-to-routeros-box\n!\n", "cisco_ios"),
])
def test_ios_xr_banner_counts_only_at_a_line_start(text, expected):
    """The banner is read before the loose vendor rules, and only where a
    line starts with it (#282)."""
    from netplanner.domain.entities import detect_config_format

    assert detect_config_format(text, "x.cfg").value == expected


def _mikrotik_vlans(config: str) -> list[tuple]:
    return [(p.name, p.vlan_mode, p.access_vlan, p.trunk_vlans)
            for p in parse_interfaces(config, ConfigFormat.MIKROTIK)]


@pytest.mark.parametrize("enable", [
    "set [ find interface=ether1 ] disabled=no",
    "set [ find disabled=yes interface=ether1 ] disabled=no",
    "enable [ find interface=ether1 ]",
    "enable [find where interface=ether1]",
])
def test_mikrotik_a_bridge_port_added_disabled_and_enabled_later_counts(enable):
    """#322: the script's last word on a bridge port counts, so an entry
    added disabled and enabled later keeps the pvid it was added with."""
    config = (
        "/interface bridge port\n"
        "add bridge=bridge1 disabled=yes interface=ether1 pvid=10\n"
        f"{enable}\n"
    )
    assert _mikrotik_vlans(config) == [("ether1", VlanMode.ACCESS, 10, ())]


@pytest.mark.parametrize("disable", [
    "set [ find interface=ether1 ] disabled=yes",
    "set [ find interface=ether1 ] disabled=true",
    "disable [ find interface=ether1 ]",
    "/interface bridge port disable [ find interface=ether1 ]",
    "/interface/bridge/port/disable [ find interface=ether1 ]",
])
def test_mikrotik_a_bridge_port_disabled_later_is_out_of_the_bridge(disable):
    """#322: a port taken out of the bridge later takes no pvid and none
    of the bridge's VLANs; a VLAN interface on it still counts, and so
    does its address."""
    config = (
        "/interface bridge port\n"
        "add bridge=bridge1 interface=ether1 pvid=10\n"
        "add bridge=bridge1 interface=ether2 pvid=20\n"
        "/interface bridge vlan\n"
        "add bridge=bridge1 tagged=ether1,ether2 vlan-ids=30\n"
        "add bridge=bridge1 untagged=ether1 vlan-ids=40\n"
        "/interface bridge port\n"
        f"{disable}\n"
    )
    assert _mikrotik_vlans(config) == [("ether2", VlanMode.TRUNK, None, (30,))]
    with_vlan = config + (
        "/interface vlan\nadd interface=ether1 name=vlan50 vlan-id=50\n"
        "/ip address\nadd address=192.0.2.1/24 interface=ether1\n"
    )
    parsed = parse_interfaces(with_vlan, ConfigFormat.MIKROTIK)
    assert [(p.name, p.trunk_vlans, p.ip_address) for p in parsed] == [
        ("ether1", (50,), "192.0.2.1/24"), ("ether2", (30,), None)]


def test_mikrotik_bridge_port_state_changes_that_change_nothing():
    """A set that doesn't touch disabled= keeps the state; a set, enable
    or disable selecting a port no entry names matches nothing; enable
    and disable on other paths are ignored."""
    config = (
        "/interface bridge port\n"
        "add bridge=bridge1 disabled=yes interface=ether1 pvid=10\n"
        "set [ find interface=ether1 ] pvid=11\n"
        "add bridge=bridge1 interface=ether2\n"
        "set [ find disabled=no interface=ether2 ] pvid=22\n"
        "enable [ find interface=ether3 ]\n"
        "disable [ find interface=ether4 ]\n"
        "set [ find interface=ether5 ] pvid=55\n"
        "disable\n"
        "/interface bridge vlan\n"
        "add bridge=bridge1 tagged=ether1 vlan-ids=60\n"
        "disable [ find vlan-ids=60 ]\n"
        "/ip address\n"
        "add address=192.0.2.1/24 interface=ether6\n"
        "disable [ find interface=ether6 ]\n"
    )
    parsed = parse_interfaces(config, ConfigFormat.MIKROTIK)
    assert [(p.name, p.access_vlan, p.trunk_vlans, p.ip_address) for p in parsed] == [
        ("ether2", 22, (), None), ("ether6", None, (), "192.0.2.1/24")]
    # ether1 stays disabled, so enabling it later counts its bridge VLAN
    # too, in the place the bridge VLAN line first noted it.
    later = config + "/interface bridge port\nenable [ find interface=ether1 ]\n"
    by_name = {name: rest for name, *rest in _mikrotik_vlans(later)}
    assert by_name["ether1"] == [VlanMode.TRUNK, None, (60,)]


def test_mikrotik_bridge_port_entries_are_capped():
    """At most MAX_INTERFACES bridge port entries are kept, disabled ones
    included, so a script can't grow the table without bound."""
    from netplanner.domain.config_interfaces import MAX_INTERFACES

    disabled = "".join(f"add disabled=yes interface=off{i}\n" for i in range(MAX_INTERFACES))
    config = "/interface bridge port\n" + disabled + "add interface=ether1 pvid=10\n"
    assert parse_interfaces(config, ConfigFormat.MIKROTIK) == []


def test_mikrotik_names_past_the_interface_cap_add_nothing():
    """Once MAX_INTERFACES names are known, a bridge port or a bridge VLAN
    member naming another port adds nothing."""
    from netplanner.domain.config_interfaces import MAX_INTERFACES

    addresses = "".join(
        f"add address=10.{i // 250}.{i % 250}.1/24 interface=if{i}\n"
        for i in range(MAX_INTERFACES)
    )
    config = (
        "/ip address\n" + addresses
        + "/interface bridge port\nadd interface=extra1 pvid=10\n"
        + "/interface bridge vlan\nadd bridge=b tagged=extra2 untagged=extra3 vlan-ids=20\n"
    )
    names = [p.name for p in parse_interfaces(config, ConfigFormat.MIKROTIK)]
    assert len(names) == MAX_INTERFACES
    assert not {"extra1", "extra2", "extra3"} & set(names)


_PORTS = (
    "/interface bridge port\n"
    "add bridge=bridge1 interface=ether1 pvid=10\n"
    "add bridge=bridge1 interface=ether2 pvid=20\n"
)


@pytest.mark.parametrize(("line", "expected"), [
    # The selector's disabled= is a filter the entry must match.
    ("set [ find disabled=yes interface=ether1 ] pvid=5", 10),
    ("set [ find disabled=no interface=ether1 ] pvid=5", 5),
    # A "]" inside a quoted value doesn't end the selector, nor does an
    # escaped quote end the value.
    ('set [ find bridge="x]" interface=ether1 ] pvid=5', 10),
    ('set [ find bridge="bridge1" interface="ether1" ] pvid=6', 6),
    ('set [ find bridge="a\\"]" disabled=yes interface=ether1 ] pvid=5', 10),
    # The bridge= filter must match too.
    ("set [ find bridge=bridge2 interface=ether1 ] pvid=5", 10),
    ("set [ find where bridge=bridge1 and interface=ether1 ] pvid=7", 7),
    # Anything but checked key=value filters may choose other entries, so
    # the line is left alone: another key, "or", "||", "!", a bare flag,
    # a disabled= that isn't yes, true, no or false.
    ('set [ find comment="x" interface=ether1 ] pvid=5', 10),
    ('set [ find comment="red or blue" interface=ether1 ] pvid=5', 10),
    ("set [ find interface=ether1 || disabled=yes ] pvid=5", 10),
    ("set [ find !(interface=ether1) ] pvid=5", 10),
    ("set [ find disabled interface=ether1 ] pvid=5", 10),
    ("set [ find !disabled interface=ether1 ] pvid=5", 10),
    ("set [ find disabled=maybe interface=ether1 ] pvid=5", 10),
    # A selector that isn't right after the command word, or a line
    # chained to another with ";", is left alone too.
    ("set pvid=5 numbers=[ find interface=ether1 ]", 10),
    ("set [ find interface=ether1 ] pvid=5; set [ find interface=ether2 ] pvid=6", 10),
    # The explicit numbers= form.
    ("set numbers=[find interface=ether1 disabled=yes] pvid=8", 10),
    ("set numbers=[find interface=ether1] pvid=8", 8),
    # A selector that may choose several entries, names none, or never
    # closes, is ignored.
    ("set [ find where interface=ether1 or interface=ether2 ] pvid=5", 10),
    ("set [ find interface=ether1 interface=ether2 ] pvid=5", 10),
    ("set [ find ] pvid=5", 10),
    ("set [ find interface=ether1 pvid=5", 10),
    ("set numbers=0 pvid=5", 10),
    ("set 0 pvid=5", 10),
    # A positional set can't say which entry it changes.
    ("set 0 interface=ether1 pvid=4", 10),
    # Each filter at most once, as the router needs all of them to match.
    ("set [ find interface=ether1 disabled=yes disabled=no ] pvid=5", 10),
    ("set [ find interface=ether1 bridge=bridge2 bridge=bridge1 ] pvid=5", 10),
    # A selector of another shape, or anything but fields after it.
    ("set [ interface=ether1 ] pvid=5", 10),
    ("set [ find where interface=ether1 and ] pvid=5", 10),
    ("set [ find and interface=ether1 ] pvid=5", 10),
    ("set [ find interface=ether1 ] pvid=5 extra", 10),
    # A selector for a port no entry names matches nothing.
    ("set [ find interface=ether9 ] pvid=5", 10),
])
def test_mikrotik_bridge_port_selectors(line, expected):
    """#322: a set changes the one entry its selector picks out, and only
    when the selector's filters match it."""
    parsed = parse_interfaces(_PORTS + line + "\n", ConfigFormat.MIKROTIK)
    assert [(p.name, p.access_vlan) for p in parsed] == [("ether1", expected), ("ether2", 20)]


def test_mikrotik_a_set_with_no_entry_doesnt_hide_bridge_vlans():
    """A set or disable selecting a port no entry names matches nothing, so
    the port keeps its bridge VLAN membership."""
    config = (
        "/interface bridge vlan\nadd bridge=bridge1 tagged=ether5 vlan-ids=30\n"
        "/interface bridge port\nset [ find interface=ether5 ] disabled=yes\n"
        "disable [ find interface=ether5 ]\nremove [ find interface=ether5 ]\n"
    )
    assert _mikrotik_vlans(config) == [("ether5", VlanMode.TRUNK, None, (30,))]


def test_mikrotik_a_removed_bridge_port_is_out_until_added_again():
    """#322: remove takes the port out of the bridge, and a set or enable
    then matches nothing; adding it again starts a new entry."""
    config = (
        _PORTS
        + "/interface bridge vlan\nadd bridge=bridge1 tagged=ether1 vlan-ids=30\n"
        + "/interface bridge port\nremove [ find interface=ether1 ]\n"
        + "enable [ find interface=ether1 ]\nset [ find interface=ether1 ] pvid=7\n"
    )
    assert _mikrotik_vlans(config) == [("ether2", VlanMode.ACCESS, 20, ())]
    again = config + "add bridge=bridge1 interface=ether1\n"
    assert _mikrotik_vlans(again)[0] == ("ether1", VlanMode.TRUNK, None, (30,))
    assert _mikrotik_vlans(config + "add bridge=bridge1 interface=ether1\n"
                           "/interface bridge vlan\nremove 0\n")[0][3] == (30,)


def test_mikrotik_a_set_can_move_a_bridge_port_to_another_interface():
    """#322: `set [ find interface=A ] interface=B` moves the entry, with
    its state and pvid, so A leaves the bridge."""
    moved = _PORTS + "set [ find interface=ether1 ] interface=ether5\n"
    assert _mikrotik_vlans(moved) == [
        ("ether2", VlanMode.ACCESS, 20, ()), ("ether5", VlanMode.ACCESS, 10, ())]
    # A move onto a port the parser thinks has an entry replaces it.
    onto = _PORTS + "set [ find interface=ether1 ] interface=ether2 pvid=9\n"
    assert _mikrotik_vlans(onto) == [("ether2", VlanMode.ACCESS, 9, ())]
    # A port whose entry was moved away can take one again.
    back = moved + "set [ find interface=ether5 ] interface=ether1\n"
    assert _mikrotik_vlans(back) == [
        ("ether1", VlanMode.ACCESS, 10, ()), ("ether2", VlanMode.ACCESS, 20, ())]
    # A set naming its own interface again isn't a move.
    same = _PORTS + "set [ find interface=ether1 ] interface=ether1 pvid=3\n"
    assert _mikrotik_vlans(same)[0] == ("ether1", VlanMode.ACCESS, 3, ())


def test_mikrotik_a_move_onto_a_taken_port_carries_its_changes():
    """The router refuses a move onto a port that has an entry, so the
    parser's entry there must be one a line it left alone took away: the
    moved entry replaces it, with the line's other changes."""
    config = _PORTS + "set [ find interface=ether1 ] interface=ether2 disabled=yes\n"
    assert _mikrotik_vlans(config) == []


def test_mikrotik_a_fresh_bridge_port_entry_starts_enabled():
    """An entry put on a port again after a remove or a move starts
    afresh: enabled, with no bridge or pvid."""
    for away in ("remove [ find interface=ether1 ]",
                 "set [ find interface=ether1 ] interface=ether5"):
        config = (
            "/interface bridge port\n"
            "add bridge=bridge1 disabled=yes interface=ether1 pvid=10\n"
            f"{away}\nadd interface=ether1 pvid=5\n"
        )
        assert ("ether1", VlanMode.ACCESS, 5, ()) in _mikrotik_vlans(config)
        assert _mikrotik_vlans(config + "set [ find bridge=bridge1 interface=ether1 ] pvid=6\n"
                               ) == _mikrotik_vlans(config)


def test_mikrotik_a_second_add_for_a_bridge_port_starts_a_fresh_entry():
    """The router refuses a second entry for a port, so an add for a port
    the parser thinks has one means a line it left alone, such as
    `remove [ find ]`, took that one away: the add starts afresh."""
    for gone in ("disable [ find interface=ether1 ]", "remove [ find ]",
                 "remove [ find bridge=bridge1 ]"):
        config = (_PORTS + f"{gone}\nadd bridge=bridge1 interface=ether1 pvid=9\n")
        assert _mikrotik_vlans(config) == [
            ("ether1", VlanMode.ACCESS, 9, ()), ("ether2", VlanMode.ACCESS, 20, ())]


@pytest.mark.parametrize("line", [
    "remove [ interface=ether1 ]",
    "remove [ find where interface=ether1 and ]",
    "remove [ find interface=ether1 ] extra",
    "disable [ find interface=ether1 ] numbers=0",
    "enable [ find interface=ether1 disabled=no disabled=yes ]",
    "remove [ find interface=ether1 bridge=bridge2 bridge=bridge1 ]",
])
def test_mikrotik_bridge_port_commands_with_odd_selectors_change_nothing(line):
    config = _PORTS + "disable [ find interface=ether2 ]\n" + line + "\n"
    assert _mikrotik_vlans(config) == [("ether1", VlanMode.ACCESS, 10, ())]


def test_mikrotik_bracketed_values_in_an_add_are_not_its_fields():
    """place-before=[ find ... ] selects another entry; its fields aren't
    the add's own, so the add keeps its interface= and disabled=."""
    config = (
        "/interface bridge port\n"
        "add bridge=bridge1 disabled=yes interface=ether1 pvid=10\n"
        "add bridge=bridge1 interface=ether3 place-before=[ find interface=ether1 disabled=no ]\n"
        "add bridge=bridge1 interface=ether4; add bridge=bridge1 interface=ether5\n"
    )
    assert _mikrotik_vlans(config) == [("ether3", None, None, ())]


def test_mikrotik_a_bridge_port_move_past_the_entry_cap_is_refused():
    from netplanner.domain.config_interfaces import MAX_INTERFACES

    entries = "".join(f"add disabled=yes interface=off{i}\n" for i in range(MAX_INTERFACES - 1))
    config = ("/interface bridge port\n" + entries + "add interface=ether1 pvid=10\n"
              "set [ find interface=ether1 ] interface=ether5\n")
    assert _mikrotik_vlans(config) == [("ether1", VlanMode.ACCESS, 10, ())]
