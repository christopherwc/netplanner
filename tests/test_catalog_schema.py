"""The published catalog JSON Schemas (ROADMAP 1.2) match the code.

netplanner/schemas/ holds three: catalog-v1.schema.json for a vendor's
equipment template file, catalog-parts-v1.schema.json for parts.json
and catalog-optics-v1.schema.json for optics.json. The contract: every
file a schema accepts loads in NetPlanner's catalog loader, apart from
the rules its description lists that a schema can't express. The loader
reads more than the schemas accept, since it checks the keys but little
else; each such case is named in the description and pinned here
(LOOSER_LOADER). Four kinds of check:

- Every shipped catalog file validates, and its dates are real dates.
- The schemas follow the code: their enums are the code's enums and
  constants, their bounds the plan file's, each object's properties the
  keys the loader allows, and its required properties the ones the
  loader reads without a default.
- The schemas agree with the loader: for a table of edits to real
  catalog entries, the loader loads the edited file exactly when its
  schema accepts it, apart from the listed cases.
- The rules a schema can't express are described, and the loader
  enforces them.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import date
from importlib.resources import files
from typing import Any

import pytest

import netplanner.domain.catalog as catalog
from netplanner.domain.catalog import (
    FAMILY_KEYS,
    MODEL_KEYS,
    MODULE_KEYS,
    NODE_BAY_KEYS,
    PARTS_FILE,
    PARTS_FILE_KEYS,
    PORT_GROUP_KEYS,
    ROLES,
    VENDOR_FILES,
    VENDOR_KEYS,
    hardware,
    optics,
)
from netplanner.domain.catalog.hardware import (
    BAY_KEYS,
    HARDWARE_KEYS,
    HW_SLOT_KEYS,
    OPTIONS_KEYS,
    PART_KEYS,
    PART_PORT_KEYS,
    Part,
)
from netplanner.domain.catalog.optics import (
    _CLASS_NAMES,
    MEDIA_KEYS,
    OPTICS_FILE,
    OPTICS_FILE_KEYS,
    TRANSCEIVER_KEYS,
)
from netplanner.domain.entities import COMPONENT_KINDS, DeviceType, LinkType
from netplanner.persistence.checks import NOT_BLANK_PATTERN, CheckError, check_keys
from netplanner.persistence.repository import (
    _MAX_CAPACITY_GB,
    _MAX_COUNT,
    _MAX_LENGTH_M,
    _MAX_SPEED_MBPS,
    _MAX_WAVELENGTH_NM,
)
from tests.schema_check import check_schema, validate

VENDOR_SCHEMA = "catalog-v1.schema.json"
PARTS_SCHEMA = "catalog-parts-v1.schema.json"
OPTICS_SCHEMA = "catalog-optics-v1.schema.json"
# Read as package data, the way an installed NetPlanner carries them.
SCHEMAS = {
    name: json.loads(files("netplanner.schemas").joinpath(name).read_text(encoding="utf-8"))
    for name in (VENDOR_SCHEMA, PARTS_SCHEMA, OPTICS_SCHEMA)
}
VENDOR, PARTS, OPTICS = (SCHEMAS[name] for name in (VENDOR_SCHEMA, PARTS_SCHEMA, OPTICS_SCHEMA))
CATALOG_FILES = (*VENDOR_FILES, PARTS_FILE, OPTICS_FILE)


def schema_of(name: str) -> dict:
    """The schema a catalog file is written to."""
    return {PARTS_FILE: PARTS, OPTICS_FILE: OPTICS}.get(name, VENDOR)


def shipped(name: str) -> dict:
    return json.loads(files(catalog).joinpath(name).read_text(encoding="utf-8"))


# Every cached function that reads the catalog files, cleared around a
# load of edited ones so neither sees the other's.
CACHED = (catalog._vendor_docs, catalog.part_pools, catalog.load_catalog, catalog.load_modules,
          optics._doc, optics.cages, optics.load_media, optics.load_transceivers)


def _clear() -> None:
    for function in CACHED:
        function.cache_clear()


def load_everything() -> None:
    """Load the catalog as the app uses it, building every port."""
    templates, modules = catalog.load_catalog(), catalog.load_modules()
    optics.cages()
    optics.load_media()
    optics.load_transceivers()
    for template in templates:
        template.build_interfaces()
        for part in template.options.parts if template.options else ():
            part.build_interfaces("Slot 1")
    for module in modules:
        module.build_interfaces("1/1")


def loads(monkeypatch: pytest.MonkeyPatch, docs: dict[str, Any]) -> bool:
    """Whether the catalog loads with the files named in `docs` replaced."""
    read_vendor, read_optics = catalog._read, optics._read
    with monkeypatch.context() as patch:
        patch.setattr(catalog, "_read", lambda name: docs[name] if name in docs
                      else read_vendor(name))
        patch.setattr(optics, "_read", lambda: docs[OPTICS_FILE] if OPTICS_FILE in docs
                      else read_optics())
        _clear()
        try:
            load_everything()
        except (KeyError, TypeError, ValueError, AttributeError):
            return False
        finally:
            _clear()
    return True


# ------------------------------------------------------------- the files
@pytest.mark.parametrize("name", SCHEMAS)
def test_each_schema_is_draft_2020_12_with_a_stable_id(name):
    schema = SCHEMAS[name]
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"] == (
        f"https://raw.githubusercontent.com/christopherwc/netplanner/main/netplanner/schemas/{name}")
    assert schema["title"] and schema["description"]
    assert "tests/test_catalog_schema.py" in schema["description"]
    check_schema(schema)  # every keyword and $ref is one the validator checks


def test_the_package_ships_the_schemas():
    assert {name for name in SCHEMAS if files("netplanner.schemas").joinpath(name).is_file()} \
        == set(SCHEMAS)


@pytest.mark.parametrize("name", CATALOG_FILES)
def test_every_shipped_catalog_file_validates(name):
    assert validate(shipped(name), schema_of(name)) == []


def test_every_family_and_module_was_checked_on_a_real_date():
    """The schema checks the form; a real calendar date is the tests' rule."""
    for name in VENDOR_FILES:
        doc = shipped(name)
        for entry in [*doc["families"], *doc.get("modules", [])]:
            assert "source" in entry and "checked" in entry, entry
            assert re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", entry["checked"]), entry
            date.fromisoformat(entry["checked"])
    for entry in shipped(OPTICS_FILE)["transceivers"]:
        if entry["checked"]:
            date.fromisoformat(entry["checked"])


# ------------------------------------------------- the schemas follow the code
def test_the_schema_enums_are_the_code_enums():
    defs = VENDOR["$defs"]
    assert defs["deviceType"]["enum"] == [member.value for member in DeviceType]
    assert defs["portGroup"]["properties"]["role"]["enum"] == list(ROLES)
    for schema in (VENDOR, PARTS):
        assert schema["$defs"]["part"]["properties"]["kind"]["enum"] == list(COMPONENT_KINDS)
    assert set(COMPONENT_KINDS) == set(hardware.CAPACITY_KINDS) | set(hardware.POSITIONAL_KINDS)
    assert OPTICS["$defs"]["mediaClass"]["enum"] == list(_CLASS_NAMES)
    assert OPTICS["$defs"]["medium"]["properties"]["link_type"]["enum"] == [
        member.value for member in LinkType]


def test_source_and_checked_are_required_and_checked_is_a_date():
    defs = VENDOR["$defs"]
    for name in ("family", "module"):
        assert {"source", "checked"} <= set(defs[name]["required"])
        assert defs[name]["properties"]["source"] == {"$ref": "#/$defs/source"}
        assert defs[name]["properties"]["checked"] == {"$ref": "#/$defs/checked"}
    assert defs["checked"]["pattern"] == "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
    # A generic transceiver has no date; a vendor part has one.
    transceiver = OPTICS["$defs"]["transceiver"]
    assert {"source", "checked"} <= set(transceiver["required"])
    assert transceiver["anyOf"][1]["properties"]["checked"]["pattern"] == defs["checked"]["pattern"]
    # Not blank, by the very pattern the .netplan schema uses for a plan id.
    assert defs["source"]["pattern"] == NOT_BLANK_PATTERN
    assert transceiver["properties"]["source"]["pattern"] == NOT_BLANK_PATTERN


@pytest.mark.parametrize(("date_text", "valid"), [
    ("2026-11-26", True), ("26 Nov 2026", False), ("2026-1-26", False), ("20261126", False),
    ("2026-11-26\n", False), ("", False),
])
def test_the_checked_pattern(date_text, valid):
    assert (validate(date_text, VENDOR["$defs"]["checked"]) == []) is valid


def effective(schema: dict, root: dict) -> dict:
    """`schema` with its $ref, if any, merged in."""
    if "$ref" not in schema:
        return schema
    target = root["$defs"][schema["$ref"].removeprefix("#/$defs/")]
    return {**effective(target, root), **{k: v for k, v in schema.items() if k != "$ref"}}


def prop(root: dict, definition: str, name: str) -> dict:
    return effective(root["$defs"][definition]["properties"][name], root)


# A placed device's ports, modules and parts go into the plan, and a plan
# file holding a value past the plan loader's bounds doesn't open again.
@pytest.mark.parametrize(("root", "definition", "name", "low", "high"), [
    (VENDOR, "portGroup", "speed", 0, _MAX_SPEED_MBPS),
    (VENDOR, "partPortGroup", "speed", 0, _MAX_SPEED_MBPS),
    (VENDOR, "part", "capacity_gb", 0, _MAX_CAPACITY_GB),
    (VENDOR, "part", "cores", 0, _MAX_COUNT),
    (VENDOR, "portGroup", "count", 1, _MAX_COUNT),
    (VENDOR, "portGroup", "start", 0, _MAX_COUNT),
    (VENDOR, "nodeBays", "start", 0, _MAX_COUNT),
    (VENDOR, "hardware", "cpu", 0, _MAX_COUNT),
    (VENDOR, "bay", "count", 1, _MAX_COUNT),
    (PARTS, "part", "capacity_gb", 0, _MAX_CAPACITY_GB),
    (OPTICS, "transceiver", "rate_mbps", 0, _MAX_SPEED_MBPS),
    (OPTICS, "transceiver", "wavelength_nm", 0, _MAX_WAVELENGTH_NM),
])
def test_the_schema_bounds_are_the_plan_files(root, definition, name, low, high):
    schema = prop(root, definition, name)
    assert (schema["minimum"], schema["maximum"]) == (low, high)


def test_a_reach_is_bounded_as_in_a_plan_file():
    reach = OPTICS["$defs"]["transceiver"]["properties"]["reach_m"]["additionalProperties"]
    assert (reach["minimum"], reach["maximum"]) == (0, _MAX_LENGTH_M)


def test_parts_are_defined_alike_in_both_schemas():
    """A part in a vendor family's options and one in a pool are read by
    the same Part.parse, so the two schemas define them the same way."""
    for name in ("part", "partPortGroup", "count", "speed"):
        vendor = {k: v for k, v in VENDOR["$defs"][name].items() if k != "description"}
        parts = {k: v for k, v in PARTS["$defs"][name].items() if k != "description"}
        assert vendor == parts, name


# Each object the schemas describe, and the keys the loader allows in it.
KEYS = [
    (VENDOR, None, VENDOR_KEYS),
    (VENDOR, "family", FAMILY_KEYS),
    (VENDOR, "model", MODEL_KEYS),
    (VENDOR, "portGroup", PORT_GROUP_KEYS),
    (VENDOR, "nodeBays", NODE_BAY_KEYS),
    (VENDOR, "module", MODULE_KEYS),
    (VENDOR, "hardware", HARDWARE_KEYS),
    (VENDOR, "bay", BAY_KEYS),
    (VENDOR, "hardwareSlot", HW_SLOT_KEYS),
    (VENDOR, "options", OPTIONS_KEYS),
    (VENDOR, "part", PART_KEYS),
    (VENDOR, "partPortGroup", PART_PORT_KEYS),
    (PARTS, None, PARTS_FILE_KEYS),
    (PARTS, "part", PART_KEYS),
    (PARTS, "partPortGroup", PART_PORT_KEYS),
    (OPTICS, None, OPTICS_FILE_KEYS),
    (OPTICS, "medium", MEDIA_KEYS),
    (OPTICS, "transceiver", TRANSCEIVER_KEYS),
]


@pytest.mark.parametrize(("root", "definition", "keys"), KEYS,
                         ids=[f"{root['title'][:20]}-{definition}" for root, definition, _ in KEYS])
def test_each_objects_properties_are_the_keys_the_loader_allows(root, definition, keys):
    schema = root if definition is None else root["$defs"][definition]
    assert set(schema["properties"]) == set(keys)
    assert len(keys) == len(set(keys))
    assert schema["additionalProperties"] is False  # check_keys refuses any other


def test_every_object_in_the_schemas_is_one_the_loader_checks():
    listed = {(id(root), definition) for root, definition, _ in KEYS}
    for root in SCHEMAS.values():
        for name, definition in root["$defs"].items():
            if "properties" in definition:
                assert (id(root), name) in listed, name


def test_a_parts_keys_are_the_fields_of_part():
    assert set(PART_KEYS) == {field.name for field in Part.__dataclass_fields__.values()}


class Recorded(dict):
    """A JSON object that notes how the loader reads each key: by item
    (a required key) or by get or `in` (an optional one)."""

    def __init__(self, data: dict, definition: str, log: set) -> None:
        super().__init__(data)
        self.definition, self.log = definition, log

    def __getitem__(self, key):
        self.log.add((self.definition, key, "item"))
        return super().__getitem__(key)

    def get(self, key, default=None):
        self.log.add((self.definition, key, "optional"))
        return super().get(key, default)

    def __contains__(self, key):
        self.log.add((self.definition, key, "optional"))
        return super().__contains__(key)


def recorded(value: Any, schema: Any, root: dict, log: set, definition: str) -> Any:
    """`value` with each object the schema describes made a Recorded one."""
    while isinstance(schema, dict) and "$ref" in schema:
        definition = schema["$ref"].removeprefix("#/$defs/")
        schema = root["$defs"][definition]
    if isinstance(value, dict) and "properties" in schema:
        return Recorded({key: recorded(item, schema["properties"][key], root, log, definition)
                         for key, item in value.items()}, definition, log)
    if isinstance(value, dict) and isinstance(schema.get("additionalProperties"), dict):
        return {key: recorded(item, schema["additionalProperties"], root, log, definition)
                for key, item in value.items()}
    if isinstance(value, list) and "items" in schema:
        return [recorded(item, schema["items"], root, log, definition) for item in value]
    return value


def test_each_objects_required_properties_are_the_ones_the_loader_reads_without_a_default(
        monkeypatch):
    """Loads every shipped file with its objects recording how the loader
    reads them, and holds the schemas' required lists against that."""
    log: set = set()
    docs = {name: recorded(shipped(name), schema_of(name), schema_of(name), log, name)
            for name in CATALOG_FILES}
    assert loads(monkeypatch, docs)
    for root, definition, keys in KEYS:
        schema = root if definition is None else root["$defs"][definition]
        names = ({name for name in CATALOG_FILES if schema_of(name) is root}
                 if definition is None else {definition})
        reads = {(key, how) for name, key, how in log if name in names}
        assert reads, definition  # the loader read this kind of object
        optional = {key for key, how in reads if how == "optional"}
        required = {key for key, how in reads if how == "item"} - optional
        assert set(schema.get("required", [])) == required, definition
        # _expand reads a port group's keys of node bays too, after
        # check_keys has refused every one but these.
        allowed = set(PORT_GROUP_KEYS) if definition == "nodeBays" else set(keys)
        assert {key for key, _ in reads} <= allowed, definition


# ----------------------------------------------- the schemas agree with the loader
DELETE = object()


def entry(key: str, value: str) -> tuple[str, str]:
    """A path step: the list entry whose `key` is `value`."""
    return (key, value)


def edited(doc: dict, path: tuple, value: Any) -> dict:
    doc = copy.deepcopy(doc)
    *parents, last = path
    target: Any = doc
    for step in parents:
        if isinstance(step, tuple):
            key, wanted = step
            target = next(entry for entry in target if entry[key] == wanted)
        else:
            target = target[step]
    if value is DELETE:
        del target[last]
    else:
        target[last] = value
    return doc


CISCO, LENOVO = "cisco.json", "lenovo.json"
C9300 = ("families", entry("family", "Catalyst 9300"))
C9300_24T = (*C9300, "models", entry("model", "C9300-24T"))
GROUP = (*C9300_24T, "ports", 0)  # GigabitEthernet1/0/{n}, 24 of them
MANAGEMENT = (*C9300, "common_ports", 0)  # GigabitEthernet0/0
C8300 = ("families", entry("family", "Catalyst 8300 Edge"))
NM_8X = ("modules", entry("model", "C9300-NM-8X"))
SR630 = ("families", entry("family", "ThinkSystem SR630 V4"))
SR630_4 = (*SR630, "models", entry("model", "ThinkSystem SR630 V4 (4x 2.5in)"))
HARDWARE = (*SR630_4, "hardware")
OPTIONS = (*SR630, "options")
NIC = (*OPTIONS, "parts", entry("model", "Broadcom 5719 1GbE RJ45 4-port OCP"))
D3 = ("families", entry("family", "ThinkSystem D3 Chassis"), "models",
      entry("model", "ThinkSystem D3 Chassis"), "node_bays")
DIMM = ("pools", "ddr5-6400-rdimm", 0)  # a pool the SR630 V4 takes
SR = ("transceivers", entry("model", "10GBASE-SR"))
CISCO_SR = ("transceivers", entry("model", "SFP-10G-SR"))
OM4 = ("media", entry("key", "om4"))

# (what, file, path, new value, whether both the loader and the schema accept it)
EDITS = [
    ("an unknown key on a vendor file", CISCO, ("note",), "x", False),
    ("no families", CISCO, ("families",), DELETE, False),
    ("no manufacturer", CISCO, ("manufacturer",), DELETE, False),
    ("no modules", CISCO, ("modules",), DELETE, True),
    ("a family that isn't an object", CISCO, ("families", 0), "Catalyst", False),
    ("an unknown key on a family", CISCO, (*C9300, "modul_slots"), ["1/1"], False),
    ("a family without a name", CISCO, (*C9300, "family"), DELETE, False),
    ("a family without a source", CISCO, (*C9300, "source"), DELETE, False),
    ("a family without a checked date", CISCO, (*C9300, "checked"), DELETE, False),
    ("a family without models", CISCO, (*C9300, "models"), DELETE, False),
    ("a family without a device type", CISCO, (*C9300, "device_type"), DELETE, False),
    ("an unknown device type", CISCO, (*C9300, "device_type"), "toaster", False),
    ("a family without common ports", CISCO, (*C9300, "common_ports"), DELETE, True),
    ("a family with no slots", CISCO, (*C9300, "module_slots"), [], True),
    ("a family's height", CISCO, (*C9300, "rack_units"), 1, True),
    ("a module limit of 2", CISCO, (*C8300, "module_limits", "sm"), 2, True),
    ("an unknown key on a model", CISCO, (*C9300_24T, "colour"), "red", False),
    ("a model without a model number", CISCO, (*C9300_24T, "model"), DELETE, False),
    ("a model without ports", CISCO, (*C9300_24T, "ports"), DELETE, False),
    ("a model without a summary", CISCO, (*C9300_24T, "summary"), DELETE, True),
    ("a model of its own type", CISCO, (*C9300_24T, "device_type"), "router", True),
    ("a model of an unknown type", CISCO, (*C9300_24T, "device_type"), "toaster", False),
    ("a model's own slots", CISCO, (*C9300_24T, "module_slots"), ["1/1", "3/0:sm"], True),
    ("a model's own module limits", CISCO, (*C9300_24T, "module_limits"), {"sm": 1}, True),
    ("an unknown key on a port group", CISCO, (*GROUP, "type"), "copper", False),
    ("a port group that isn't an object", CISCO, GROUP, "GigabitEthernet1/0/1", False),
    ("a port group without a name", CISCO, (*GROUP, "name"), DELETE, False),
    ("a counted port group without {n}", CISCO, (*GROUP, "name"), "Gi1/0/1", False),
    ("one port without {n}", CISCO, (*MANAGEMENT, "count"), 1, True),
    ("a port group from 0", CISCO, (*GROUP, "start"), 0, True),
    ("a port with no rate", CISCO, (*GROUP, "speed"), None, True),
    ("a whole float rate", CISCO, (*GROUP, "speed"), 1000.0, True),
    ("a port with built-in optics", CISCO, (*GROUP, "optic"), "10GBASE-SR", True),
    ("an unknown key on a module", CISCO, (*NM_8X, "price"), 1, False),
    ("a module without a summary", CISCO, (*NM_8X, "summary"), DELETE, False),
    ("a module without fits", CISCO, (*NM_8X, "fits"), DELETE, False),
    ("a module without a source", CISCO, (*NM_8X, "source"), DELETE, False),
    ("a module without a checked date", CISCO, (*NM_8X, "checked"), DELETE, False),
    ("a module of a kind", CISCO, (*NM_8X, "kind"), "module", True),
    ("an unknown key on hardware", LENOVO, (*HARDWARE, "gpus"), 2, False),
    ("a family's hardware", LENOVO, (*SR630, "hardware"), {"cpu": 2, "dimm": 32}, True),
    ("a model's height", LENOVO, (*SR630_4, "rack_units"), 1, True),
    ("an unknown key on a bay", LENOVO, (*HARDWARE, "bays", 0, "hot_swap"), True, False),
    ("a bay without a count", LENOVO, (*HARDWARE, "bays", 0, "count"), DELETE, False),
    ("bays that take NVMe only", LENOVO, (*HARDWARE, "bays", 0, "nvme_only"), True, True),
    ("an unknown key on a slot", LENOVO, (*HARDWARE, "slots", 0, "width"), "x16", False),
    ("a slot without a kind", LENOVO, (*HARDWARE, "slots", 0, "kind"), DELETE, False),
    ("an unknown key on options", LENOVO, (*OPTIONS, "extras"), [], False),
    ("options without pools", LENOVO, (*OPTIONS, "pools"), DELETE, True),
    ("an unknown key on a part", LENOVO, (*NIC, "price"), 1, False),
    ("a part without a kind", LENOVO, (*NIC, "kind"), DELETE, False),
    ("a part without detail", LENOVO, (*NIC, "detail"), DELETE, True),
    ("an unknown key on a NIC port", LENOVO, (*NIC, "ports", 0, "role"), "data", False),
    ("a NIC port without a name", LENOVO, (*NIC, "ports", 0, "name"), DELETE, False),
    ("an unknown key on node bays", LENOVO, (*D3, "speed"), 1000, False),
    ("node bays from 0", LENOVO, (*D3, "start"), 0, True),
    ("counted node bays without {n}", LENOVO, (*D3, "name"), "Node", False),
    ("an unknown key on the parts file", PARTS_FILE, ("version",), 1, False),
    ("no note on the parts file", PARTS_FILE, ("note",), DELETE, True),
    ("no pools", PARTS_FILE, ("pools",), DELETE, False),
    ("a pool no family names", PARTS_FILE, ("pools", "spare"), [], True),
    ("an unknown key on a pooled part", PARTS_FILE, (*DIMM, "price"), 1, False),
    ("a pooled part without a model", PARTS_FILE, (*DIMM, "model"), DELETE, False),
    ("an unknown key on the optics file", OPTICS_FILE, ("version",), 1, False),
    ("no note on the optics file", OPTICS_FILE, ("note",), DELETE, True),
    ("no cages", OPTICS_FILE, ("cages",), DELETE, False),
    ("no media", OPTICS_FILE, ("media",), DELETE, False),
    ("no transceivers", OPTICS_FILE, ("transceivers",), DELETE, False),
    ("a new cage", OPTICS_FILE, ("cages", "CFP2"), ["CFP2"], True),
    ("an unknown key on a medium", OPTICS_FILE, (*OM4, "colour"), "aqua", False),
    ("a medium without a class", OPTICS_FILE, (*OM4, "class"), DELETE, False),
    ("a medium of an unknown link type", OPTICS_FILE, (*OM4, "link_type"), "pigeon", False),
    ("an unknown key on a transceiver", OPTICS_FILE, (*SR, "price"), 1, False),
    ("a transceiver without a source", OPTICS_FILE, (*SR, "source"), DELETE, False),
    ("a transceiver without a reach", OPTICS_FILE, (*SR, "reach_m"), DELETE, False),
    ("a transceiver that says it isn't builtin", OPTICS_FILE, (*SR, "builtin"), False, True),
    ("a vendor part with no wavelength", OPTICS_FILE, (*CISCO_SR, "wavelength_nm"), None, True),
]


@pytest.fixture(scope="module")
def base_docs() -> dict[str, dict]:
    return {name: shipped(name) for name in CATALOG_FILES}


@pytest.mark.parametrize(("what", "name", "path", "value", "accepted"), EDITS,
                         ids=[edit[0] for edit in EDITS])
def test_the_loader_loads_a_file_exactly_when_the_schema_accepts_it(
        monkeypatch, base_docs, what, name, path, value, accepted):
    doc = edited(base_docs[name], path, value)
    loaded = loads(monkeypatch, {name: doc})
    assert loaded is accepted, f"the loader {'loads' if loaded else 'refuses'} {what}"
    errors = validate(doc, schema_of(name))
    assert (errors == []) is accepted, errors


def test_the_shipped_files_load(monkeypatch, base_docs):
    assert loads(monkeypatch, copy.deepcopy(base_docs))


# Files the loader loads and the schema refuses: (what, file, path, new
# value, the words the schema's description uses).
LOOSER_LOADER = [
    ("a role other than the three", CISCO, (*GROUP, "role"), "uplink",
     "a role other than the three"),
    ("a speed written as text", CISCO, (*GROUP, "speed"), "1000", "a speed written as text"),
    ("a checked date in another form", CISCO, (*C9300, "checked"), "26 Nov 2026",
     "a checked date in another form"),
    ("a blank source", CISCO, (*C9300, "source"), " ", "doesn't check types or ranges"),
    ("families as an object", CISCO, ("families",), {}, "doesn't check types or ranges"),
    ("a port group past the count bound", CISCO, (*GROUP, "count"), _MAX_COUNT + 1,
     "doesn't check types or ranges"),
    ("a part kind other than those listed", PARTS_FILE, (*DIMM, "kind"), "fan",
     "a part kind other than those listed"),
    ("a capacity written as text", PARTS_FILE, (*DIMM, "capacity_gb"), "64",
     "a capacity written as text"),
    ("an unknown key in a pool no family names", PARTS_FILE, ("pools", "spare"),
     [{"kind": "cpu", "model": "X", "price": 1}], "only when some family names the pool"),
    ("a media class other than those listed", OPTICS_FILE, (*OM4, "class"), "plastic",
     "a media class other than those listed"),
    ("a rate written as text", OPTICS_FILE, (*SR, "rate_mbps"), "10000",
     "a rate written as text"),
    ("a vendor part with no checked date", OPTICS_FILE, (*CISCO_SR, "checked"), "",
     "a vendor part with no checked date"),
    ("a generic type with a checked date", OPTICS_FILE, (*SR, "checked"), "2026-11-26",
     "doesn't check types or ranges"),
]


@pytest.mark.parametrize(("what", "name", "path", "value", "words"), LOOSER_LOADER,
                         ids=[case[0] for case in LOOSER_LOADER])
def test_where_the_loader_is_looser_the_schema_says_so(
        monkeypatch, base_docs, what, name, path, value, words):
    doc = edited(base_docs[name], path, value)
    assert loads(monkeypatch, {name: doc}), what
    assert validate(doc, schema_of(name)) != []
    assert words in schema_of(name)["description"]


# Files the loader refuses that the schema accepts, because no JSON Schema
# keyword can say why: (what, file, path, new value, the schema whose
# description gives the rule, the words it uses).
CANT_EXPRESS = [
    ("a cage optics.json doesn't have", CISCO, (*GROUP, "form"), "SFP9000",
     VENDOR, "form names a cage in the cages table of optics.json"),
    ("an optic optics.json doesn't have", CISCO, (*GROUP, "optic"), "10GBASE-XX",
     VENDOR, "optic names the standard of a generic transceiver in optics.json"),
    ("an optic that is a builtin PHY", CISCO, (*GROUP, "optic"), "10GBASE-T",
     VENDOR, "isn't builtin"),
    ("a pool parts.json doesn't have", LENOVO, (*OPTIONS, "pools"), ["no-such-pool"],
     VENDOR, "name pools in parts.json"),
    ("a count written as 24.0", CISCO, (*GROUP, "count"), 24.0,
     VENDOR, "written without a decimal point"),
    ("a start written as 1.0", CISCO, (*GROUP, "start"), 1.0,
     VENDOR, "written without a decimal point"),
    ("a NIC port count written as 4.0", LENOVO, (*NIC, "ports", 0, "count"), 4.0,
     VENDOR, "written without a decimal point"),
    ("node bays counted as 4.0", LENOVO, (*D3, "count"), 4.0,
     VENDOR, "written without a decimal point"),
    ("a pool a family names, gone", PARTS_FILE, ("pools", "ddr5-6400-rdimm"), DELETE,
     PARTS, "every pool that a family in a vendor file names is here"),
    ("a cage a port group names, gone", OPTICS_FILE, ("cages", "SFP+"), DELETE,
     OPTICS, "a port group's form must be a cage here"),
    ("a generic type an optic names, gone", OPTICS_FILE, (*SR, "standard"), "10GBASE-SR-X",
     OPTICS, "its optic the standard of a generic transceiver here"),
]


@pytest.mark.parametrize(("what", "name", "path", "value", "described_in", "words"),
                         CANT_EXPRESS, ids=[case[0] for case in CANT_EXPRESS])
def test_the_rules_a_schema_cant_express_are_described_and_enforced(
        monkeypatch, base_docs, what, name, path, value, described_in, words):
    doc = edited(base_docs[name], path, value)
    assert not loads(monkeypatch, {name: doc}), what
    assert validate(doc, schema_of(name)) == [], what
    assert words in described_in["description"]


class _WithBom:
    """Package data whose files start with a byte order mark."""

    def __init__(self, real: Any) -> None:
        self.real = real

    def joinpath(self, name: str) -> _WithBom:
        return _WithBom(self.real.joinpath(name))

    def read_text(self, encoding: str) -> str:
        return "\ufeff" + self.real.read_text(encoding)


@pytest.mark.parametrize("module", [catalog, optics])
def test_a_file_with_a_byte_order_mark_is_refused(monkeypatch, module):
    real = files(catalog)
    with monkeypatch.context() as patch:
        patch.setattr(module, "files", lambda _package: _WithBom(real))
        _clear()
        try:
            with pytest.raises(ValueError, match="BOM"):
                load_everything()
        finally:
            _clear()
    for schema in SCHEMAS.values():
        assert "UTF-8 with no byte order mark" in schema["description"]


# --------------------------------------------- what the loader says, word for word
@pytest.mark.parametrize(("data", "expected"), [
    ({"name": "x", "colour": "red"}, "a port group has an unknown key 'colour'"),
    ({"name": "x", "k" * 300: 1}, "a port group has an unknown key 'kkk"),
    ("x", "a port group is a str, not an object"),
    ([{"name": "x"}], "a port group is a list, not an object"),
])
def test_an_unknown_key_is_refused_naming_it_short(data, expected):
    with pytest.raises(CheckError) as caught:
        check_keys("port group", data, PORT_GROUP_KEYS)
    assert str(caught.value).startswith(expected)
    assert "k" * 300 not in str(caught.value)  # quoted through shown()

