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
A model's "former_module_slots" records a slot the catalog has since
given another kind, as it was ("0/2:pim"), so Validate can name ports a
device saved before still has there.
A slot may also be a name ("ICM 1:icm"); its module's ports are then
named after it ("ICM 1 Q1").

Blade and modular systems are two templates. An enclosure family
(device_type "enclosure") gives each model its "node_bays", a port
group without speed ({"name": "Bay {n}", "count": 12}). A compute node
family is an ordinary server family that "fits" those enclosure models;
a node is placed into a free bay as its own device (Device.enclosure_id).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from netplanner.checks import (
    MAX_COUNT,
    CheckError,
    check_choice,
    check_date,
    check_keys,
    check_member,
    check_not_blank,
    check_number,
    check_number_map,
    check_text,
    check_text_list,
    is_blank,
    label,
    located,
    parse_json,
    require_list,
    shown,
)
from netplanner.domain.catalog import optics
from netplanner.domain.catalog.hardware import (
    Part,
    ServerHardware,
    ServerOptions,
    check_form,
    check_port_names,
    check_speed,
)
from netplanner.domain.config_interfaces import interface_match_key
from netplanner.domain.entities import DeviceType, Interface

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

# The keys each object in the catalog files may hold, and those it must;
# any other is refused, so a misspelt key can't silently drop what it
# held. Values are checked as a plan file's are, with the same bounds, so
# a device placed from the catalog saves a plan that opens again. The
# published schemas (netplanner/schemas/catalog-*.schema.json) state the
# same rules, apart from the names that refer into another file.
VENDOR_KEYS = ("$schema", "manufacturer", "families", "modules")
FAMILY_KEYS = ("family", "device_type", "source", "checked", "models", "common_ports",
               "module_slots", "module_limits", "hardware", "options", "rack_units", "fits")
MODEL_KEYS = ("model", "summary", "device_type", "ports", "module_slots", "module_limits",
              "former_module_slots", "hardware", "rack_units", "node_bays", "fits")
PORT_GROUP_KEYS = ("name", "count", "start", "speed", "role", "form", "optic")
NODE_BAY_KEYS = ("name", "count", "start")
MODULE_KEYS = ("model", "summary", "kind", "fits", "ports", "source", "checked")
PARTS_FILE_KEYS = ("$schema", "note", "pools")
VENDOR_REQUIRED = ("manufacturer", "families")
FAMILY_REQUIRED = ("family", "device_type", "source", "checked", "models")
MODEL_REQUIRED = ("model", "ports")
PORT_GROUP_REQUIRED = ("name",)
MODULE_REQUIRED = ("model", "summary", "fits", "ports", "source", "checked")
PARTS_FILE_REQUIRED = ("pools",)


@dataclass(frozen=True)
class PortSpec:
    """One port as a template states it."""

    name: str
    speed: float | None  # Mbps, may be fractional (T1 1.544); None for a console or a radio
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


# The kinds of slot a network module goes in, and so of module. A slot
# names its kind after a colon ("3/0:supervisor"); without one it is
# "module".
SLOT_KINDS = ("module", "supervisor", "linecard", "nim", "pim", "sm", "icm")


def check_slots(what: str, data: dict) -> None:
    """Each module slot has an id, which prefixes its module's port names,
    and a kind, if one follows a colon, that a module can be."""
    check_text_list(what, data, "module_slots")
    check_text_list(what, data, "former_module_slots")
    for text in [*data.get("module_slots", []), *data.get("former_module_slots", [])]:
        slot_id, colon, kind = text.partition(":")
        if is_blank(slot_id):
            raise CheckError(f"module slot {shown(text)} has no id")
        if colon and kind not in SLOT_KINDS:
            raise CheckError(
                f"module slot {shown(text)} is of an unknown kind: not one of {list(SLOT_KINDS)}")
    for kind in data.get("module_limits") or {}:
        if kind not in SLOT_KINDS:
            raise CheckError(f"{what} field 'module_limits' names an unknown kind "
                             f"{shown(kind)}: not one of {list(SLOT_KINDS)}")


@dataclass(frozen=True)
class Slot:
    """A place a module goes: its numbering prefix and what it takes."""

    id: str  # "1/1", "3/0", "2", "0/1", "ICM 1"
    kind: str = "module"  # one of SLOT_KINDS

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
    # Slots the catalog has since given another kind, as they were: a
    # device saved before can still hold the old module's ports (#319).
    former_module_slots: tuple[Slot, ...] = ()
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
    with located(label(what, group, "name")):
        check_keys("the node bays" if what == "node bays" else f"a {what}", group, keys,
                   PORT_GROUP_REQUIRED)
        check_text(what, group, "name", "form", "optic")
        check_number(what, group, "count", 1, MAX_COUNT, integer=True)
        check_number(what, group, "start", 0, MAX_COUNT, integer=True)
        check_speed(what, group)
        check_member(what, group, "role", ROLES)
        check_port_names(group)
        check_form(group)
        count = group.get("count", 1)
        start = group.get("start", 1)
        name = group["name"]
        form, optic = group.get("form"), group.get("optic")
        if optic is not None and optics.generic(optic) is None:
            raise CheckError(f"unknown optic {shown(optic)}: not a generic type in optics.json")
        if optic is not None and group.get("role") == "console":
            raise CheckError("a console port has no optics")
    return [
        PortSpec(
            name.replace("{n}", str(n)), group.get("speed"), group.get("role", "data"),
            form, optic,
        )
        for n in range(start, start + count)
    ]


def _check_host(what: str, data: dict) -> None:
    """The fields a family and a model share: slots, limits, height, fits."""
    check_number_map(what, data, "module_limits", 1, MAX_COUNT, integer=True)
    check_slots(what, data)
    check_number(what, data, "rack_units", 1, MAX_COUNT, integer=True)
    check_text_list(what, data, "fits")


def _check_former_slots(model: dict, slots: list[str]) -> None:
    """A former slot is one of the model's slots, as it was before its
    kind changed: one that isn't there, or never changed, records no
    move."""
    now = {s.id: s.kind for s in map(Slot.parse, slots)}
    seen: set[str] = set()
    for text in model.get("former_module_slots", []):
        former = Slot.parse(text)
        if former.id in seen:
            raise CheckError(f"former module slot {shown(text)} is listed twice")
        seen.add(former.id)
        if former.id not in now:
            raise CheckError(f"former module slot {shown(text)} is not one of the model's slots")
        if now[former.id] == former.kind:
            raise CheckError(f"former module slot {shown(text)} is the same kind as it is now")


def _check_source(what: str, data: dict) -> None:
    """Where an entry was transcribed from, and when it was checked."""
    check_not_blank(what, data, "source")
    check_date(what, data, "checked")


def _parse_family(family: dict, pools: dict[str, list[dict]],
                  manufacturer: str) -> list[DeviceTemplate]:
    with located(label("family", family, "family")):
        check_keys("a family", family, FAMILY_KEYS, FAMILY_REQUIRED)
        check_text("family", family, "family")
        check_choice("family", family, "device_type", DeviceType)
        _check_source("family", family)
        _check_host("family", family)
        common = [p for g in require_list("family", family, "common_ports") for p in _expand(g)]
        family_options = (
            ServerOptions.parse(family["options"], pools) if "options" in family else None
        )
        family_hardware = _hardware(family) if "hardware" in family else None
        return [_parse_model(model, family, manufacturer, common, family_options,
                             family_hardware)
                for model in require_list("family", family, "models")]


def _parse_model(model: dict, family: dict, manufacturer: str, common: list[PortSpec],
                 family_options: ServerOptions | None,
                 family_hardware: ServerHardware | None) -> DeviceTemplate:
    with located(label("model", model, "model")):
        check_keys("a model", model, MODEL_KEYS, MODEL_REQUIRED)
        check_text("model", model, "model", "summary")
        if "device_type" in model:
            check_choice("model", model, "device_type", DeviceType)
        _check_host("model", model)
        own = [p for g in require_list("model", model, "ports") for p in _expand(g)]
        hardware = _hardware(model) if "hardware" in model else family_hardware
        node_bays = tuple(
            p.name for p in _expand(model["node_bays"], NODE_BAY_KEYS, "node bays")
        ) if "node_bays" in model else ()
        slots = model.get("module_slots", family.get("module_slots", []))
        _check_former_slots(model, slots)
        return DeviceTemplate(
            manufacturer=manufacturer,
            family=family["family"],
            model=model["model"],
            device_type=DeviceType(model.get("device_type", family["device_type"])),
            summary=model.get("summary", ""),
            ports=tuple(own + common),
            source=family["source"],
            checked=family["checked"],
            module_slots=tuple(Slot.parse(s) for s in slots),
            former_module_slots=tuple(Slot.parse(s) for s in model.get("former_module_slots", [])),
            module_limits=tuple(
                model.get("module_limits", family.get("module_limits", {})).items()
            ),
            hardware=hardware,
            options=family_options,
            rack_units=model.get("rack_units", family.get("rack_units")),
            node_bays=node_bays,
            fits=tuple(model.get("fits", family.get("fits", []))),
        )


def _hardware(data: dict) -> ServerHardware | None:
    """The server hardware `data` states; None for an empty object."""
    hardware = ServerHardware.parse(data["hardware"])
    return hardware if data["hardware"] else None


def _parse_vendor(doc: dict, pools: dict[str, list[dict]]) -> list[DeviceTemplate]:
    """A vendor file's templates. _read_vendor has checked its top level."""
    return [t for family in doc["families"]
            for t in _parse_family(family, pools, doc["manufacturer"])]


def _parse_module(m: dict, manufacturer: str) -> ModuleTemplate:
    with located(label("module", m, "model")):
        check_keys("a module", m, MODULE_KEYS, MODULE_REQUIRED)
        check_text("module", m, "model", "summary")
        check_member("module", m, "kind", SLOT_KINDS)
        check_text_list("module", m, "fits")
        _check_source("module", m)
        return ModuleTemplate(
            manufacturer=manufacturer,
            model=m["model"],
            summary=m["summary"],
            fits=tuple(m["fits"]),
            ports=tuple(p for g in require_list("module", m, "ports") for p in _expand(g)),
            source=m["source"],
            checked=m["checked"],
            kind=m.get("kind", "module"),
        )


def _parse_modules(doc: dict) -> list[ModuleTemplate]:
    return [_parse_module(m, doc["manufacturer"]) for m in doc.get("modules", [])]


def _read(name: str) -> dict:
    """A catalog file, parsed as a .netplan file is: a byte order mark is
    skipped, and a repeated key or invalid Unicode text refused."""
    with located(name):
        doc = parse_json(files(__name__).joinpath(name).read_bytes())
    return doc  # check_keys refuses anything but an object


def _read_vendor(name: str) -> dict:
    doc = _read(name)
    with located(name):
        check_keys("the vendor file", doc, VENDOR_KEYS, VENDOR_REQUIRED)
        check_text("vendor file", doc, "$schema", "manufacturer")
        require_list("vendor file", doc, "families")
        require_list("vendor file", doc, "modules")
    return doc


@cache
def _vendor_docs() -> tuple[dict, ...]:
    """The vendor files, parsed once.

    Read through importlib.resources so it works from a wheel as well as
    from a source checkout. Cached: the files never change at runtime.
    """
    return tuple(_read_vendor(name) for name in VENDOR_FILES)


@cache
def part_pools() -> dict[str, list[dict]]:
    """Shared server part pools (CPUs, DIMMs, drives) by name.

    Every part is checked here, whether or not a family takes its pool.
    """
    doc = _read(PARTS_FILE)
    with located(PARTS_FILE):
        check_keys("the parts file", doc, PARTS_FILE_KEYS, PARTS_FILE_REQUIRED)
        check_text("parts file", doc, "$schema", "note")
        pools = doc["pools"]
        if not isinstance(pools, dict):
            raise CheckError(f"parts file field 'pools' is not an object: {shown(pools)}")
        for name in pools:
            with located(f"pool {shown(name)}"):
                for part in require_list("pool", pools, name):
                    Part.parse(part)
    return pools


@cache
def load_catalog() -> tuple[DeviceTemplate, ...]:
    """Every template shipped with NetPlanner, vendor by vendor."""
    # The files the vendor files name things in, loaded first so that an
    # error in one is reported against it rather than a vendor file:
    # optics.json before parts.json, whose NIC ports name its cages.
    optics.load_transceivers()
    pools, docs = part_pools(), _vendor_docs()
    templates: list[DeviceTemplate] = []
    for name, doc in zip(VENDOR_FILES, docs, strict=True):
        with located(name):
            templates += _parse_vendor(doc, pools)
    return tuple(templates)


@cache
def load_modules() -> tuple[ModuleTemplate, ...]:
    """Every network module shipped with NetPlanner."""
    optics.load_transceivers()  # as in load_catalog
    docs = _vendor_docs()
    modules: list[ModuleTemplate] = []
    for name, doc in zip(VENDOR_FILES, docs, strict=True):
        with located(name):
            modules += _parse_modules(doc)
    return tuple(modules)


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


@cache
def _module_port_keys(manufacturer: str, model: str, slot_id: str, kind: str) -> frozenset[str]:
    """The match keys of every port a module of `kind` that fits this host
    would have in `slot_id`, compared as config sync compares names."""
    return frozenset(
        interface_match_key(iface.name)
        for module in modules_for(manufacturer, model) if module.kind == kind
        for iface in module.build_interfaces(slot_id)
    )


def _in_slot(name: str, slot_id: str) -> bool:
    """Whether a port named `name` is numbered inside, or named after, a slot."""
    match = _SLOT_PORT_RE.search(name)
    return bool(match and match.group(1).startswith(slot_id + "/")) or name.startswith(
        slot_id + " ")


def stale_module_ports(
    host: DeviceTemplate, interfaces: list[Interface]
) -> list[tuple[Slot, list[Interface]]]:
    """Ports still in a slot the catalog has since given another kind:
    (the slot as it was, its ports), one entry per such slot.

    A model's "former_module_slots" lists them, as the C8300 2RU models
    list "0/2:pim": their PIM slot until #109 made 0/2 the second NIM
    slot and moved the PIM to 0/3. A device saved before keeps the old
    PIM's port there, and free_slots reads it as a module in the NIM
    slot (#319). The slot counts only when every port in it is one a
    module of the former kind would have there, matched as config sync
    matches names: a slot holding anything else (a cellular NIM's second
    port, a port the user added) may hold a module of its present kind,
    and is left alone.
    """
    found = []
    for former in host.former_module_slots:
        keys = _module_port_keys(host.manufacturer, host.model, former.id, former.kind)
        ports = [iface for iface in interfaces if _in_slot(iface.name, former.id)]
        if ports and all(interface_match_key(iface.name) in keys for iface in ports):
            found.append((former, ports))
    return found


def renumbered(name: str, old_slot: str, new_slot: str) -> str:
    """`name` with its slot numbers moved from `old_slot` to `new_slot`:
    Cellular0/2/0 from 0/2 to 0/3 is Cellular0/3/0."""
    match = _SLOT_PORT_RE.search(name)
    if match and match.group(1).startswith(old_slot + "/"):
        return name[:match.start(1)] + new_slot + match.group(1)[len(old_slot):]
    return new_slot + name[len(old_slot):]  # a named slot: "ICM 1 Q1" from "ICM 1"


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

    Each existing port is taken once, so no two ports end up with one id
    (#185). Where existing ports share a match key, the last one listed
    is offered first, then the one before it, so a template port takes
    the same port it always did and a second template port with that key
    takes the next one rather than starting fresh. The catalog has no
    template with two ports on one key; tests/test_templates.py keeps it
    that way.
    """
    by_key: dict[str, list[Interface]] = {}
    for port in reversed(existing):
        by_key.setdefault(interface_match_key(port.name), []).append(port)
    taken: set[str] = set()
    merged = []
    for fresh in template.build_interfaces():
        old = next((o for o in by_key.get(interface_match_key(fresh.name), [])
                    if o.id not in taken), None)
        if old is not None and old.terminal == fresh.terminal:
            taken.add(old.id)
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
