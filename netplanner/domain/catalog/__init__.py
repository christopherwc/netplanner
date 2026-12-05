"""Vendor equipment templates: a model's real ports, ready to place.

Each vendor has one JSON file in this package (cisco.json, meraki.json,
mikrotik.json, and so on: VENDOR_FILES lists them). A file lists
product families; a family lists models and the ports every model in it
shares (console, management). Ports are written as groups, so a 48-port
switch is one line rather than 48:

    {"name": "GigabitEthernet1/0/{n}", "count": 48, "speed": 1000}

Names follow what the device itself calls the port (IOS-XE long form,
RouterOS defaults, EdgeOS eth0 onward), so a running config attached
later matches the template's ports by name when interfaces are synced
from it.

Roles:
    data        an ordinary network port (the default)
    management  a dedicated out-of-band management port; still a network
                port with an IP, so it is drawn and counted like one
    console     a serial console. Stored as a terminal (see
                Interface.terminal): no rate, IP, MAC or VLAN.

A group may state its "form": the socket the ports are ("RJ45", "SFP+",
"QSFP28"; see optics.json for the list). Left out, the form is unknown and
any module is accepted. A port with optics built in -- a firewall module
with fixed SR optics -- also names the IEEE type in "optic", and is placed
with that module already fitted:

    {"name": "Ethernet{slot}/{n}", "count": 6, "speed": 10000,
     "form": "SFP+", "optic": "10GBASE-SR"}

Every family records the source it was transcribed from and the date it
was checked, because "currently in production" only holds as of a date.

Modules (uplink network modules) live in each file's top-level "modules"
list. A module names the host models it "fits"; a host declares the slots
it has in "module_slots" (on its family, or on one model). Module port
names carry a {slot} placeholder, filled with the slot when the module is
added: "TenGigabitEthernet{slot}/{n}" in slot "1/1" is TenGigabitEthernet1/1/1.

Slots have a kind, written after a colon ("3/0:supervisor", "0/2:pim");
a module of that "kind" only goes in a slot of the same kind. A host's
"module_limits" caps how many slots of a kind are in use at once
({"sm": 1}: one service module, whichever SM slot it takes). Plain
uplink slots ("1/1") and modules without a kind are both "module".
A slot may also be a name ("ICM 1:icm"); its module's ports are then
named after it ("ICM 1 Q1").

Blade and modular systems are two templates. An enclosure family
(device_type "enclosure") gives each model its "node_bays", a port
group without speed ({"name": "Bay {n}", "count": 12}). A compute node
family is an ordinary server family that "fits" those enclosure models;
a node is placed into a free bay as its own device (Device.enclosure_id).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from netplanner.domain.catalog import optics
from netplanner.domain.catalog.hardware import ServerHardware, ServerOptions
from netplanner.domain.config_interfaces import interface_match_key
from netplanner.domain.entities import DeviceType, Interface
from netplanner.persistence.checks import check_keys, shown

VENDOR_FILES = (
    "cisco.json", "meraki.json", "mikrotik.json",
    # Ubiquiti spans UniFi/EdgeRouter gear and fixed wireless.
    "ubiquiti.json",
    # Fixed wireless: PtP backhaul, CPEs and PtMP base stations.
    "siklu.json", "aviat.json",
    # Servers (see hardware.py): CPU, memory and drive pools are shared, in parts.json.
    "dell.json", "hpe.json", "lenovo.json", "supermicro.json", "ieit.json",
)
PARTS_FILE = "parts.json"
ROLES = ("data", "management", "console")

# The keys each object in the catalog files may hold; any other is
# refused, so a misspelt key can't silently drop what it held. The
# published schemas (netplanner/schemas/catalog-*.schema.json) list the same.
VENDOR_KEYS = ("manufacturer", "families", "modules")
FAMILY_KEYS = ("family", "device_type", "source", "checked", "models", "common_ports",
               "module_slots", "module_limits", "hardware", "options", "rack_units", "fits")
MODEL_KEYS = ("model", "summary", "device_type", "ports", "module_slots", "module_limits",
              "hardware", "rack_units", "node_bays", "fits")
PORT_GROUP_KEYS = ("name", "count", "start", "speed", "role", "form", "optic")
NODE_BAY_KEYS = ("name", "count", "start")
MODULE_KEYS = ("model", "summary", "kind", "fits", "ports", "source", "checked")
PARTS_FILE_KEYS = ("note", "pools")


@dataclass(frozen=True)
class PortSpec:
    """One port as a template states it."""

    name: str
    speed: int | None  # Mbps; None for a console or a radio
    role: str = "data"
    form: str | None = None  # the cage: "RJ45", "SFP+"; None when unstated
    optic: str | None = None  # IEEE type of built-in optics, e.g. "10GBASE-SR"

    def build(self, name: str | None = None) -> Interface:
        """A fresh interface for this port, under `name` if given."""
        console = self.role == "console"
        spec = optics.generic(self.optic) if self.optic else None
        return Interface(
            name=self.name if name is None else name,
            max_speed_mbps=None if console else self.speed,
            terminal=console,
            cage=None if console else self.form,
            transceiver=spec.build() if spec else None,
        )


@dataclass(frozen=True)
class Slot:
    """A place a module goes: its numbering prefix and what it takes."""

    id: str  # "1/1", "3/0", "2", "0/1"
    kind: str = "module"  # "module", "supervisor", "linecard", "nim", "pim", "sm"

    @classmethod
    def parse(cls, text: str) -> Slot:
        slot_id, _, kind = text.partition(":")
        return cls(slot_id, kind or "module")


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
    module_slots: tuple[Slot, ...] = ()
    # At most this many slots of a kind in use at once: a C8300 takes one
    # service module although a 2RU model has two SM slots.
    module_limits: tuple[tuple[str, int], ...] = ()
    # Servers only: what the chassis holds, the parts it takes, its height.
    hardware: ServerHardware | None = None
    options: ServerOptions | None = None
    rack_units: int | None = None
    # Blade systems: an enclosure's bays, and the enclosures a node fits.
    node_bays: tuple[str, ...] = ()
    fits: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        """Stable identifier: model numbers are unique within a vendor."""
        return f"{self.manufacturer}/{self.model}"

    @property
    def label(self) -> str:
        return f"{self.manufacturer} {self.model}"

    def build_interfaces(self) -> list[Interface]:
        """Fresh interfaces for a device placed from this template."""
        return [port.build() for port in self.ports]


@dataclass(frozen=True)
class ModuleTemplate:
    """An uplink network module and the ports it adds to its host."""

    manufacturer: str
    model: str
    summary: str
    fits: tuple[str, ...]  # host model numbers
    ports: tuple[PortSpec, ...]  # names hold a {slot} placeholder
    source: str
    checked: str
    kind: str = "module"  # the kind of slot it goes in

    @property
    def label(self) -> str:
        return f"{self.manufacturer} {self.model}"

    def build_interfaces(self, slot: str) -> list[Interface]:
        """The module's ports as they appear when it sits in `slot`."""
        return [port.build(port.name.replace("{slot}", slot)) for port in self.ports]


def _expand(group: dict, keys: tuple[str, ...] = PORT_GROUP_KEYS,
            what: str = "port group") -> list[PortSpec]:
    """A port group to its ports: {n} in the name counts from `start`."""
    check_keys(what, group, keys)
    count = group.get("count", 1)
    start = group.get("start", 1)
    name = group["name"]
    if count != 1 and "{n}" not in name:
        raise ValueError(
            f"port group {shown(name)} has count {shown(count)} but no {{n}} in its name")
    form, optic = group.get("form"), group.get("optic")
    if form is not None and form not in optics.cages():
        raise ValueError(f"port group {shown(name)} has unknown form {shown(form)}")
    if optic is not None and optics.generic(optic) is None:
        raise ValueError(f"port group {shown(name)} names unknown optic {shown(optic)}")
    return [
        PortSpec(
            name.replace("{n}", str(n)), group.get("speed"), group.get("role", "data"),
            form, optic,
        )
        for n in range(start, start + count)
    ]


def _parse_vendor(doc: dict, pools: dict[str, list[dict]]) -> list[DeviceTemplate]:
    manufacturer = doc["manufacturer"]
    templates = []
    for family in doc["families"]:
        check_keys("family", family, FAMILY_KEYS)
        common = [p for g in family.get("common_ports", []) for p in _expand(g)]
        family_options = (
            ServerOptions.parse(family["options"], pools) if "options" in family else None
        )
        for model in family["models"]:
            check_keys("model", model, MODEL_KEYS)
            own = [p for g in model["ports"] for p in _expand(g)]
            slots = model.get("module_slots", family.get("module_slots", []))
            hardware = model.get("hardware", family.get("hardware"))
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
                    module_slots=tuple(Slot.parse(s) for s in slots),
                    module_limits=tuple(
                        model.get("module_limits", family.get("module_limits", {})).items()
                    ),
                    hardware=ServerHardware.parse(hardware) if hardware else None,
                    options=family_options,
                    rack_units=model.get("rack_units", family.get("rack_units")),
                    node_bays=tuple(
                        p.name for p in _expand(model["node_bays"], NODE_BAY_KEYS, "node bays")
                    ) if "node_bays" in model else (),
                    fits=tuple(model.get("fits", family.get("fits", []))),
                )
            )
    return templates


def _parse_modules(doc: dict) -> list[ModuleTemplate]:
    for m in doc.get("modules", []):
        check_keys("module", m, MODULE_KEYS)
    return [
        ModuleTemplate(
            manufacturer=doc["manufacturer"],
            model=m["model"],
            summary=m["summary"],
            fits=tuple(m["fits"]),
            ports=tuple(p for g in m["ports"] for p in _expand(g)),
            source=m["source"],
            checked=m["checked"],
            kind=m.get("kind", "module"),
        )
        for m in doc.get("modules", [])
    ]


def _read(name: str) -> dict:
    return json.loads(files(__name__).joinpath(name).read_text("utf-8"))


@cache
def _vendor_docs() -> tuple[dict, ...]:
    """The vendor files, parsed once.

    Read through importlib.resources so it works from a wheel as well as
    from a source checkout. Cached: the files never change at runtime.
    """
    docs = tuple(_read(name) for name in VENDOR_FILES)
    for doc in docs:
        check_keys("vendor file", doc, VENDOR_KEYS)
    return docs


@cache
def part_pools() -> dict[str, list[dict]]:
    """Shared server part pools (CPUs, DIMMs, drives) by name."""
    doc = _read(PARTS_FILE)
    check_keys("parts file", doc, PARTS_FILE_KEYS)
    return doc["pools"]


@cache
def load_catalog() -> tuple[DeviceTemplate, ...]:
    """Every template shipped with NetPlanner, vendor by vendor."""
    return tuple(t for doc in _vendor_docs() for t in _parse_vendor(doc, part_pools()))


@cache
def load_modules() -> tuple[ModuleTemplate, ...]:
    """Every network module shipped with NetPlanner."""
    return tuple(m for doc in _vendor_docs() for m in _parse_modules(doc))


def nodes_for(enclosure: DeviceTemplate) -> list[DeviceTemplate]:
    """Compute nodes that fit an enclosure model."""
    return [
        t for t in load_catalog()
        if t.manufacturer == enclosure.manufacturer and enclosure.model in t.fits
    ]


def modules_for(manufacturer: str, model: str) -> list[ModuleTemplate]:
    """Modules that fit a host model."""
    return [m for m in load_modules() if m.manufacturer == manufacturer and model in m.fits]


_SLOT_PORT_RE = re.compile(r"(\d+(?:/\d+)+)$")


def free_slots(
    host: DeviceTemplate, interfaces: list[Interface], kind: str | None = None
) -> list[str]:
    """Ids of the host's slots (of `kind`, if given) no port occupies.

    A slot is taken when some port is numbered inside it: a device with
    TenGigabitEthernet1/1/1 already has a module in slot "1/1". That is
    all the state there is: a module's ports are ordinary interfaces,
    removed like any others.
    """
    taken: set[str] = set()
    for iface in interfaces:
        match = _SLOT_PORT_RE.search(iface.name)
        if match:
            numbers = match.group(1)
            taken.update(s.id for s in host.module_slots if numbers.startswith(s.id + "/"))
        # A named slot ("ICM 1") is taken by any port named after it.
        taken.update(s.id for s in host.module_slots if iface.name.startswith(s.id + " "))
    # A kind whose limit is reached has no free slot left (module_limits).
    full = {
        k for k, limit in host.module_limits
        if sum(1 for s in host.module_slots if s.kind == k and s.id in taken) >= limit
    }
    return [
        s.id for s in host.module_slots
        if s.id not in taken and s.kind not in full and (kind is None or s.kind == kind)
    ]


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
    VLAN settings, and the module fitted in it when the template's cage
    still takes that module. Every other existing port is dropped.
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
                # A cage the template leaves unstated (Cisco fixed ports)
                # but someone set by hand is real data: keep it.
                if fresh.cage is None:
                    fresh.cage = old.cage
                if (
                    fresh.transceiver is None
                    and old.transceiver is not None
                    and optics.fits(fresh.cage, old.transceiver.form)
                ):
                    fresh.transceiver = old.transceiver
        merged.append(fresh)
    return merged
