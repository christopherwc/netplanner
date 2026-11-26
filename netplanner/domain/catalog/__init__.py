"""Vendor equipment templates: a model's real ports, ready to place.

Each vendor has one JSON file in this package (cisco.json, meraki.json,
mikrotik.json). A file lists product families; a family lists models
and the ports every model in it shares (console, management). Ports are
written as groups, so a 48-port switch is one line rather than 48:

    {"name": "GigabitEthernet1/0/{n}", "count": 48, "speed": 1000}

Names follow what the device itself calls the port (IOS-XE long form,
RouterOS defaults), so a running config attached later matches the
template's ports by name when interfaces are synced from it.

Roles:
    data        an ordinary network port (the default)
    management  a dedicated out-of-band management port; still a network
                port with an IP, so it is drawn and counted like one
    console     a serial console. Stored as a terminal (see
                Interface.terminal): no rate, IP, MAC or VLAN.

Every family records the source it was transcribed from and the date it
was checked, because "currently in production" only holds as of a date.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from netplanner.domain.config_interfaces import interface_match_key
from netplanner.domain.entities import DeviceType, Interface

VENDOR_FILES = ("cisco.json", "meraki.json", "mikrotik.json")
ROLES = ("data", "management", "console")


@dataclass(frozen=True)
class PortSpec:
    """One port as a template states it."""

    name: str
    speed: int | None  # Mbps; None for a console or a radio
    role: str = "data"


@dataclass(frozen=True)
class DeviceTemplate:
    """One vendor model and the ports it ships with."""

    manufacturer: str
    family: str
    model: str
    device_type: DeviceType
    summary: str
    ports: tuple[PortSpec, ...]
    source: str
    checked: str

    @property
    def key(self) -> str:
        """Stable identifier: model numbers are unique within a vendor."""
        return f"{self.manufacturer}/{self.model}"

    @property
    def label(self) -> str:
        return f"{self.manufacturer} {self.model}"

    def build_interfaces(self) -> list[Interface]:
        """Fresh interfaces for a device placed from this template."""
        return [
            Interface(
                name=port.name,
                max_speed_mbps=None if port.role == "console" else port.speed,
                terminal=port.role == "console",
            )
            for port in self.ports
        ]


def _expand(group: dict) -> list[PortSpec]:
    """A port group to its ports: {n} in the name counts from `start`."""
    count = group.get("count", 1)
    start = group.get("start", 1)
    name = group["name"]
    if count != 1 and "{n}" not in name:
        raise ValueError(f"port group {name!r} has count {count} but no {{n}} in its name")
    return [
        PortSpec(name.replace("{n}", str(n)), group.get("speed"), group.get("role", "data"))
        for n in range(start, start + count)
    ]


def _parse_vendor(doc: dict) -> list[DeviceTemplate]:
    manufacturer = doc["manufacturer"]
    templates = []
    for family in doc["families"]:
        common = [p for g in family.get("common_ports", []) for p in _expand(g)]
        for model in family["models"]:
            own = [p for g in model["ports"] for p in _expand(g)]
            templates.append(
                DeviceTemplate(
                    manufacturer=manufacturer,
                    family=family["family"],
                    model=model["model"],
                    device_type=DeviceType(model.get("device_type", family["device_type"])),
                    summary=model.get("summary", ""),
                    ports=tuple(own + common),
                    source=family["source"],
                    checked=family["checked"],
                )
            )
    return templates


@cache
def load_catalog() -> tuple[DeviceTemplate, ...]:
    """Every template shipped with NetPlanner, vendor by vendor.

    Read through importlib.resources so it works from a wheel as well as
    from a source checkout. Cached: the files never change at runtime.
    """
    package = files(__name__)
    templates: list[DeviceTemplate] = []
    for name in VENDOR_FILES:
        templates.extend(_parse_vendor(json.loads(package.joinpath(name).read_text("utf-8"))))
    return tuple(templates)


def find_template(key: str) -> DeviceTemplate | None:
    return next((t for t in load_catalog() if t.key == key), None)


def merge_template_interfaces(
    existing: list[Interface], template: DeviceTemplate
) -> list[Interface]:
    """The template's ports, keeping the identity of ports it shares
    with `existing`.

    A port the device already has (matched the way config sync matches
    names, so "Gig1/0/1" and "GigabitEthernet1/0/1" are the same port)
    keeps its id and with it any cable plugged into it, plus its IP and
    VLAN settings. Every other existing port is dropped.
    """
    by_key = {interface_match_key(i.name): i for i in existing}
    merged = []
    for fresh in template.build_interfaces():
        old = by_key.get(interface_match_key(fresh.name))
        if old is not None and old.terminal == fresh.terminal:
            fresh.id = old.id
            if not fresh.terminal:
                fresh.ip_address = old.ip_address
                fresh.mac_address = old.mac_address
                fresh.vlan_mode = old.vlan_mode
                fresh.access_vlan = old.access_vlan
                fresh.trunk_vlans = list(old.trunk_vlans)
        merged.append(fresh)
    return merged
