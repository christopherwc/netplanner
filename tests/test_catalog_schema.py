"""The published catalog JSON Schemas (ROADMAP 1.2) match the code.

netplanner/schemas/ holds three: catalog-v1.schema.json for a vendor's
equipment template file, catalog-parts-v1.schema.json for parts.json
and catalog-optics-v1.schema.json for optics.json. The contract, as for
the .netplan schema: every file a schema accepts loads in NetPlanner's
catalog loader, apart from the rules its description lists that a
schema can't express (repeated keys, invalid Unicode text, and names
that refer into another file). The loader checks everything the schemas
state, with the plan file's bounds, so what the catalog places always
saves a plan that opens again. Five kinds of check:

- Every shipped catalog file validates, and its dates are real dates.
- The schemas follow the code: their enums are the code's enums and
  constants, their bounds the plan file's, and each object's properties
  and required properties the keys the loader allows and requires.
- The schemas agree with the loader: for a table of edits to real
  catalog entries, the loader loads the edited file exactly when its
  schema accepts it.
- The rules a schema can't express are described, and the loader
  enforces them; its errors name the file and the entry.
- Everything the catalog places saves a plan that opens again.
"""

from __future__ import annotations

import contextlib
import copy
import json
import re
from collections.abc import Iterator
from datetime import date
from importlib.resources import files
from typing import Any, get_type_hints

import pytest

import netplanner.domain.catalog as catalog
from netplanner.domain.catalog import (
    FAMILY_KEYS,
    FAMILY_REQUIRED,
    MODEL_KEYS,
    MODEL_REQUIRED,
    MODULE_KEYS,
    MODULE_REQUIRED,
    NODE_BAY_KEYS,
    PARTS_FILE,
    PARTS_FILE_KEYS,
    PARTS_FILE_REQUIRED,
    PORT_GROUP_KEYS,
    PORT_GROUP_REQUIRED,
    ROLES,
    SLOT_KINDS,
    VENDOR_FILES,
    VENDOR_KEYS,
    VENDOR_REQUIRED,
    PortSpec,
    hardware,
    optics,
)
from netplanner.domain.catalog.hardware import (
    BAY_KEYS,
    BAY_REQUIRED,
    HARDWARE_KEYS,
    HW_SLOT_KEYS,
    HW_SLOT_REQUIRED,
    OPTIONS_KEYS,
    PART_KEYS,
    PART_PORT_KEYS,
    PART_PORT_REQUIRED,
    PART_REQUIRED,
    Part,
)
from netplanner.domain.catalog.optics import (
    _CLASS_NAMES,
    MEDIA_KEYS,
    OPTICS_FILE,
    OPTICS_FILE_KEYS,
    OPTICS_FILE_REQUIRED,
    TRANSCEIVER_KEYS,
    TRANSCEIVER_REQUIRED,
)
from netplanner.domain.entities import (
    COMPONENT_KINDS,
    Device,
    DeviceType,
    Interface,
    LinkType,
)
from netplanner.domain.model import NetworkPlan
from netplanner.persistence.checks import (
    DATE_PATTERN,
    MAX_CAPACITY_GB,
    MAX_COUNT,
    MAX_JSON_DEPTH,
    MAX_LENGTH_M,
    MAX_SPEED_MBPS,
    MAX_WAVELENGTH_NM,
    NOT_BLANK_PATTERN,
    CheckError,
    check_depth,
    check_keys,
    parse_json,
)
from netplanner.persistence.project_file import load_project, save_project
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


@contextlib.contextmanager
def catalog_with(monkeypatch: pytest.MonkeyPatch, docs: dict[str, Any]) -> Iterator[None]:
    """The catalog with the files named in `docs` replaced by copies of them
    (the loader stores a whole float such as 2.0 back as an int)."""
    docs = copy.deepcopy(docs)
    read_vendor, read_optics = catalog._read, optics._read
    with monkeypatch.context() as patch:
        patch.setattr(catalog, "_read", lambda name: docs[name] if name in docs
                      else read_vendor(name))
        patch.setattr(optics, "_read", lambda: docs[OPTICS_FILE] if OPTICS_FILE in docs
                      else read_optics())
        _clear()
        try:
            yield
        finally:
            _clear()


def loads(monkeypatch: pytest.MonkeyPatch, docs: dict[str, Any]) -> bool:
    """Whether the catalog loads with the files named in `docs` replaced.

    Only a CheckError counts as refusing: any other exception is a crash
    the loader's checks should have caught, so it fails the test.
    """
    with catalog_with(monkeypatch, docs):
        try:
            load_everything()
        except CheckError:
            return False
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
    """The schema and the loader check the form; a real calendar date is
    the tests' rule."""
    for name in VENDOR_FILES:
        doc = shipped(name)
        for entry in [*doc["families"], *doc.get("modules", [])]:
            assert "source" in entry and "checked" in entry, entry
            assert re.fullmatch(DATE_PATTERN, entry["checked"]), entry
            date.fromisoformat(entry["checked"])
    for entry in shipped(OPTICS_FILE)["transceivers"]:
        if entry["checked"]:
            date.fromisoformat(entry["checked"])


# ------------------------------------------------- the schemas follow the code
def test_the_schema_enums_are_the_code_enums():
    defs = VENDOR["$defs"]
    assert defs["deviceType"]["enum"] == [member.value for member in DeviceType]
    assert defs["portGroup"]["properties"]["role"]["enum"] == list(ROLES)
    assert defs["module"]["properties"]["kind"]["enum"] == list(SLOT_KINDS)
    assert list(defs["moduleLimits"]["properties"]) == list(SLOT_KINDS)
    kinds = [branch["pattern"].rpartition(":")[2].rstrip("$")
             for branch in defs["moduleSlots"]["items"]["anyOf"][1:]]
    assert kinds == list(SLOT_KINDS)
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
    # The loader's pattern, matched whole.
    assert defs["checked"]["pattern"] == f"^{DATE_PATTERN}$"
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
    (VENDOR, "portGroup", "speed", 0, MAX_SPEED_MBPS),
    (VENDOR, "partPortGroup", "speed", 0, MAX_SPEED_MBPS),
    (VENDOR, "part", "capacity_gb", 0, MAX_CAPACITY_GB),
    (VENDOR, "part", "cores", 0, MAX_COUNT),
    (VENDOR, "part", "tdp_w", 1, MAX_COUNT),
    (VENDOR, "portGroup", "count", 1, MAX_COUNT),
    (VENDOR, "portGroup", "start", 0, MAX_COUNT),
    (VENDOR, "nodeBays", "start", 0, MAX_COUNT),
    (VENDOR, "hardware", "cpu", 0, MAX_COUNT),
    (VENDOR, "hardware", "max_cpu_tdp_w", 1, MAX_COUNT),
    (VENDOR, "bay", "count", 1, MAX_COUNT),
    (VENDOR, "model", "rack_units", 1, MAX_COUNT),
    (PARTS, "part", "capacity_gb", 0, MAX_CAPACITY_GB),
    (OPTICS, "transceiver", "rate_mbps", 0, MAX_SPEED_MBPS),
    (OPTICS, "transceiver", "wavelength_nm", 0, MAX_WAVELENGTH_NM),
])
def test_the_schema_bounds_are_the_plan_files(root, definition, name, low, high):
    schema = prop(root, definition, name)
    assert (schema["minimum"], schema["maximum"]) == (low, high)


def test_a_reach_is_bounded_as_in_a_plan_file():
    reach = OPTICS["$defs"]["transceiver"]["properties"]["reach_m"]["additionalProperties"]
    assert (reach["minimum"], reach["maximum"]) == (0, MAX_LENGTH_M)


def test_parts_are_defined_alike_in_both_schemas():
    """A part in a vendor family's options and one in a pool are read by
    the same Part.parse, so the two schemas define them the same way."""
    for name in ("part", "partPortGroup", "count", "speed"):
        vendor = {k: v for k, v in VENDOR["$defs"][name].items() if k != "description"}
        parts = {k: v for k, v in PARTS["$defs"][name].items() if k != "description"}
        assert vendor == parts, name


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
CONSOLE = (*C9300, "common_ports", 1)  # Console (RJ-45)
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

# Each object the schemas describe: the keys the loader allows in it and
# those it requires, and a real one to edit (file and path), if any.
KEYS = [
    (VENDOR, None, VENDOR_KEYS, VENDOR_REQUIRED, CISCO, ()),
    (VENDOR, "family", FAMILY_KEYS, FAMILY_REQUIRED, CISCO, C9300),
    (VENDOR, "model", MODEL_KEYS, MODEL_REQUIRED, CISCO, C9300_24T),
    (VENDOR, "portGroup", PORT_GROUP_KEYS, PORT_GROUP_REQUIRED, CISCO, GROUP),
    (VENDOR, "nodeBays", NODE_BAY_KEYS, PORT_GROUP_REQUIRED, LENOVO, D3),
    (VENDOR, "module", MODULE_KEYS, MODULE_REQUIRED, CISCO, NM_8X),
    (VENDOR, "moduleLimits", SLOT_KINDS, (), CISCO, (*C8300, "module_limits")),
    (VENDOR, "hardware", HARDWARE_KEYS, (), LENOVO, HARDWARE),
    (VENDOR, "bay", BAY_KEYS, BAY_REQUIRED, LENOVO, (*HARDWARE, "bays", 0)),
    (VENDOR, "hardwareSlot", HW_SLOT_KEYS, HW_SLOT_REQUIRED, LENOVO, (*HARDWARE, "slots", 0)),
    (VENDOR, "options", OPTIONS_KEYS, (), LENOVO, OPTIONS),
    (VENDOR, "part", PART_KEYS, PART_REQUIRED, LENOVO, NIC),
    (VENDOR, "partPortGroup", PART_PORT_KEYS, PART_PORT_REQUIRED, LENOVO, (*NIC, "ports", 0)),
    (PARTS, None, PARTS_FILE_KEYS, PARTS_FILE_REQUIRED, PARTS_FILE, ()),
    (PARTS, "part", PART_KEYS, PART_REQUIRED, PARTS_FILE, DIMM),
    (PARTS, "partPortGroup", PART_PORT_KEYS, PART_PORT_REQUIRED, PARTS_FILE, None),
    (OPTICS, None, OPTICS_FILE_KEYS, OPTICS_FILE_REQUIRED, OPTICS_FILE, ()),
    (OPTICS, "medium", MEDIA_KEYS, MEDIA_KEYS, OPTICS_FILE, OM4),
    (OPTICS, "transceiver", TRANSCEIVER_KEYS, TRANSCEIVER_REQUIRED, OPTICS_FILE, SR),
]


@pytest.mark.parametrize(("root", "definition", "keys", "required"),
                         [case[:4] for case in KEYS],
                         ids=[f"{case[4]}-{case[1]}" for case in KEYS])
def test_each_objects_properties_are_the_keys_the_loader_allows_and_requires(
        root, definition, keys, required):
    schema = root if definition is None else root["$defs"][definition]
    assert set(schema["properties"]) == set(keys)
    assert len(keys) == len(set(keys))
    assert schema["additionalProperties"] is False  # check_keys refuses any other
    assert set(schema.get("required", [])) == set(required)


def test_every_object_in_the_schemas_is_one_the_loader_checks():
    listed = {(id(root), definition) for root, definition, *_ in KEYS}
    for root in SCHEMAS.values():
        for name, definition in root["$defs"].items():
            if "properties" in definition:
                assert (id(root), name) in listed, name


def test_a_parts_keys_are_the_fields_of_part():
    assert set(PART_KEYS) == {field.name for field in Part.__dataclass_fields__.values()}


# --------------------------------- edits generated from the schemas themselves
# A value of each JSON type, to find one a property doesn't take.
_OF_EACH_TYPE: tuple[tuple[str, Any], ...] = (
    ("array", []), ("object", {}), ("string", "x"), ("boolean", True), ("null", None),
    ("number", 1.5),
)


def _types(schema: Any, root: dict) -> set[str] | None:
    """The JSON types a property's schema takes, or None for any."""
    if schema is False:
        return set()
    schema = effective(schema, root)
    if "type" in schema:
        names = schema["type"]
        return set(names if isinstance(names, list) else [names])
    if "enum" in schema:
        return {_type_of(value) for value in schema["enum"]}
    if "anyOf" in schema:
        found: set[str] = set()
        for branch in schema["anyOf"]:
            types = _types(branch, root)
            if types is None:
                return None
            found |= types
        return found
    return None


def _type_of(value: Any) -> str:
    return next(name for name, sample in (*_OF_EACH_TYPE, ("integer", 1))
                if type(sample) is type(value))


def _generated(root: dict, definition: str | None, file: str, path: tuple,
               base: dict) -> list[tuple[str, str, tuple, Any, bool]]:
    """For each property of an object the schema defines: a value of a
    type it doesn't take and, where it is bounded, the values just past
    each bound and on it, applied to a real entry (`path` in `file`).

    Each is (what, file, path, value, whether both should accept it).
    """
    schema = root if definition is None else root["$defs"][definition]
    target: Any = base
    for step in path:
        target = (next(e for e in target if e[step[0]] == step[1])
                  if isinstance(step, tuple) else target[step])
    cases = []
    for name, sub in schema["properties"].items():
        where = f"{file} {definition or 'file'}.{name}"
        types = _types(sub, root)
        if types is not None:
            wrong = next(value for kind, value in _OF_EACH_TYPE if kind not in types)
            cases.append((f"{where} of the wrong type", file, (*path, name), wrong, False))
        sub = effective(sub, root)
        wrap: Any = lambda value: value  # noqa: E731 - a value as the property holds it
        bounded = sub
        if sub.get("type") == "object" and isinstance(sub.get("additionalProperties"), dict):
            bounded = effective(sub["additionalProperties"], root)
            key = next(iter(target.get(name) or {}), "sm")
            wrap = lambda value, key=key: {key: value}  # noqa: E731
        kinds = bounded.get("type")
        kinds = set(kinds if isinstance(kinds, list) else [kinds])
        step = 1 if "integer" in kinds else 0.5
        if "integer" in kinds and "minimum" in bounded:
            cases.append((f"{where} with a fraction", file, (*path, name),
                          wrap(bounded["minimum"] + 0.5), False))
        for bound, sign in (("minimum", -1), ("maximum", 1)):
            if bound in bounded:
                edge = bounded[bound]
                cases.append((f"{where} just past its {bound}", file, (*path, name),
                               wrap(edge + sign * step), False))
                cases.append((f"{where} at its {bound}", file, (*path, name), wrap(edge),
                              True))
    return cases


def _all_generated() -> list[tuple[str, str, tuple, Any, bool]]:
    return [case for root, definition, _keys, _required, file, path in KEYS
            if path is not None
            for case in _generated(root, definition, file, path, shipped(file))]


GENERATED = _all_generated()


@pytest.mark.parametrize(("what", "name", "path", "value", "accepted"), GENERATED,
                         ids=[case[0] for case in GENERATED])
def test_the_loader_refuses_whatever_the_schema_does_property_by_property(
        monkeypatch, base_docs, what, name, path, value, accepted):
    """Generated from the schemas, so a check removed from the loader, or
    a bound loosened there, fails here even if no hand-written edit
    below touches that property."""
    doc = edited(base_docs[name], path, value)
    assert (validate(doc, schema_of(name)) == []) is accepted, what
    assert loads(monkeypatch, {name: doc}) is accepted, what


def test_every_property_gets_a_generated_edit():
    """Every property of every object the schemas define that has a real
    entry to edit, among them those a reviewer loosened in the loader."""
    names = {case[0] for case in GENERATED}
    for _root, definition, keys, _required, file, path in KEYS:
        for key in keys if path is not None else ():
            assert f"{file} {definition or 'file'}.{key} of the wrong type" in names
    for expected in ("cisco.json moduleLimits.sm just past its maximum",
                     "lenovo.json part.memory_channels just past its minimum",
                     "lenovo.json part.detail of the wrong type",
                     "lenovo.json hardwareSlot.kind of the wrong type",
                     "cisco.json portGroup.speed just past its maximum",
                     "cisco.json portGroup.count with a fraction"):
        assert expected in names, expected


# (what, file, path, new value, whether both the loader and the schema accept it)
EDITS = [
    ("an unknown key on a vendor file", CISCO, ("note",), "x", False),
    ("a vendor file naming its schema", CISCO, ("$schema",), VENDOR["$id"], True),
    ("a $schema that isn't text", CISCO, ("$schema",), {"$ref": VENDOR["$id"]}, False),
    ("a manufacturer that isn't text", CISCO, ("manufacturer",), 5, False),
    ("no modules", CISCO, ("modules",), DELETE, True),
    ("families as an object", CISCO, ("families",), {}, False),
    ("a family that isn't an object", CISCO, ("families", 0), "Catalyst", False),
    ("an unknown key on a family", CISCO, (*C9300, "modul_slots"), ["1/1"], False),
    ("an unknown device type", CISCO, (*C9300, "device_type"), "toaster", False),
    ("a blank source", CISCO, (*C9300, "source"), " ", False),
    ("a checked date in another form", CISCO, (*C9300, "checked"), "26 Nov 2026", False),
    ("a family without common ports", CISCO, (*C9300, "common_ports"), DELETE, True),
    ("a family with no slots", CISCO, (*C9300, "module_slots"), [], True),
    ("slots that aren't text", CISCO, (*C9300, "module_slots"), [1], False),
    ("a family's height", CISCO, (*C9300, "rack_units"), 1, True),
    ("a height of 0", CISCO, (*C9300, "rack_units"), 0, False),
    ("a module limit of 2", CISCO, (*C8300, "module_limits", "sm"), 2, True),
    ("a module limit of 2.0", CISCO, (*C8300, "module_limits", "sm"), 2.0, True),
    ("a module limit of 0", CISCO, (*C8300, "module_limits", "sm"), 0, False),
    ("a module limit on an unknown kind", CISCO, (*C8300, "module_limits", "smm"), 1, False),
    ("a slot of a kind", CISCO, (*C9300, "module_slots"), ["1/1:supervisor"], True),
    ("a slot that says it is a module", CISCO, (*C9300, "module_slots"), ["1/1:module"],
     True),
    ("a named slot", CISCO, (*C9300, "module_slots"), ["ICM 1:icm"], True),
    ("a slot with no id", CISCO, (*C9300, "module_slots"), [""], False),
    ("a slot with only a kind", CISCO, (*C9300, "module_slots"), [":supervisor"], False),
    ("a slot with a blank id", CISCO, (*C9300, "module_slots"), [" \u3000:sm"], False),
    ("a slot with a colon and no kind", CISCO, (*C9300, "module_slots"), ["1/1:"], False),
    ("a slot of an unknown kind", CISCO, (*C9300, "module_slots"), ["1/1:supervisr"], False),
    ("a slot with two colons", CISCO, (*C9300, "module_slots"), ["1:1:sm"], False),
    ("a model's slot with no id", CISCO, (*C9300_24T, "module_slots"), [":sm"], False),
    ("an unknown key on a model", CISCO, (*C9300_24T, "colour"), "red", False),
    ("a model without a summary", CISCO, (*C9300_24T, "summary"), DELETE, True),
    ("a summary that isn't text", CISCO, (*C9300_24T, "summary"), 5, False),
    ("a model of its own type", CISCO, (*C9300_24T, "device_type"), "router", True),
    ("a model of an unknown type", CISCO, (*C9300_24T, "device_type"), "toaster", False),
    ("a model's own slots", CISCO, (*C9300_24T, "module_slots"), ["1/1", "3/0:sm"], True),
    ("a model's own module limits", CISCO, (*C9300_24T, "module_limits"), {"sm": 1}, True),
    ("fits as text", CISCO, (*C9300_24T, "fits"), "C9300-48T", False),
    ("an unknown key on a port group", CISCO, (*GROUP, "type"), "copper", False),
    ("a port group that isn't an object", CISCO, GROUP, "GigabitEthernet1/0/1", False),
    ("a counted port group without {n}", CISCO, (*GROUP, "name"), "Gi1/0/1", False),
    ("one port without {n}", CISCO, (*MANAGEMENT, "count"), 1, True),
    ("a count of 0", CISCO, (*GROUP, "count"), 0, False),
    ("a count of 24.0", CISCO, (*GROUP, "count"), 24.0, True),
    ("a count just past the bound", CISCO, (*GROUP, "count"), MAX_COUNT + 1, False),
    ("a port group from 0", CISCO, (*GROUP, "start"), 0, True),
    ("a port group from 1.0", CISCO, (*GROUP, "start"), 1.0, True),
    ("a port group from -1", CISCO, (*GROUP, "start"), -1, False),
    ("a port with no rate", CISCO, (*GROUP, "speed"), None, True),
    ("a whole float rate", CISCO, (*GROUP, "speed"), 1000.0, True),
    ("a fractional rate", CISCO, (*GROUP, "speed"), 1000.5, True),
    ("a T1's rate", CISCO, (*MANAGEMENT, "speed"), 1.544, True),
    ("a negative fractional rate", CISCO, (*GROUP, "speed"), -0.5, False),
    ("a NaN rate", CISCO, (*GROUP, "speed"), float("nan"), False),
    ("a speed written as text", CISCO, (*GROUP, "speed"), "1000", False),
    ("the fastest rate a plan holds", CISCO, (*GROUP, "speed"), MAX_SPEED_MBPS, True),
    ("a rate just too fast", CISCO, (*GROUP, "speed"), MAX_SPEED_MBPS + 1, False),
    ("a role other than the three", CISCO, (*GROUP, "role"), "uplink", False),
    ("a role that isn't text", CISCO, (*GROUP, "role"), ["data"], False),
    ("a port with built-in optics", CISCO, (*GROUP, "optic"), "10GBASE-SR", True),
    ("a management port with built-in optics", CISCO, (*MANAGEMENT, "optic"), "10GBASE-SR",
     True),
    ("a console port with built-in optics", CISCO, (*CONSOLE, "optic"), "10GBASE-SR", False),
    ("a form that isn't text", CISCO, (*GROUP, "form"), 5, False),
    ("an unknown key on a module", CISCO, (*NM_8X, "price"), 1, False),
    ("a module of a kind", CISCO, (*NM_8X, "kind"), "module", True),
    ("a module of an unknown kind", CISCO, (*NM_8X, "kind"), "supervisr", False),
    ("a module checked on a date in another form", CISCO, (*NM_8X, "checked"), "2026",
     False),
    ("an unknown key on hardware", LENOVO, (*HARDWARE, "gpus"), 2, False),
    ("hardware that isn't an object", LENOVO, HARDWARE, [], False),
    ("empty hardware", LENOVO, HARDWARE, {}, True),
    ("a family's hardware", LENOVO, (*SR630, "hardware"), {"cpu": 2, "dimm": 32}, True),
    ("a family's bad hardware", LENOVO, (*SR630, "hardware"), {"cpu": -1}, False),
    ("a model's height", LENOVO, (*SR630_4, "rack_units"), 1, True),
    ("-1 sockets", LENOVO, (*HARDWARE, "cpu"), -1, False),
    ("a TDP limit of 0", LENOVO, (*HARDWARE, "max_cpu_tdp_w"), 0, False),
    ("an unknown key on a bay", LENOVO, (*HARDWARE, "bays", 0, "hot_swap"), True, False),
    ("bays that take NVMe only", LENOVO, (*HARDWARE, "bays", 0, "nvme_only"), True, True),
    ("NVMe only as text", LENOVO, (*HARDWARE, "bays", 0, "nvme_only"), "false", False),
    ("an unknown key on a slot", LENOVO, (*HARDWARE, "slots", 0, "width"), "x16", False),
    ("an unknown key on options", LENOVO, (*OPTIONS, "extras"), [], False),
    ("options without pools", LENOVO, (*OPTIONS, "pools"), DELETE, True),
    ("pools as text", LENOVO, (*OPTIONS, "pools"), "ddr5-6400-rdimm", False),
    ("an unknown key on a part", LENOVO, (*NIC, "price"), 1, False),
    ("a part without detail", LENOVO, (*NIC, "detail"), DELETE, True),
    ("slot kinds as text", LENOVO, (*NIC, "slot_kinds"), "ocp", False),
    ("an unknown key on a NIC port", LENOVO, (*NIC, "ports", 0, "role"), "data", False),
    ("a NIC port count of 4.0", LENOVO, (*NIC, "ports", 0, "count"), 4.0, True),
    ("counted NIC ports without {n}", LENOVO, (*NIC, "ports", 0, "name"), "{slot} Port",
     False),
    ("one NIC port without {n}", PARTS_FILE, (*DIMM, "ports"), [{"name": "LAN", "count": 1}],
     True),
    ("a fractional NIC port rate", LENOVO, (*NIC, "ports", 0, "speed"), 2.048, True),
    ("a NIC port just too fast", LENOVO, (*NIC, "ports", 0, "speed"), MAX_SPEED_MBPS + 1,
     False),
    ("an unknown key on node bays", LENOVO, (*D3, "speed"), 1000, False),
    ("node bays from 0", LENOVO, (*D3, "start"), 0, True),
    ("node bays counted as 4.0", LENOVO, (*D3, "count"), 4.0, True),
    ("counted node bays without {n}", LENOVO, (*D3, "name"), "Node", False),
    ("an unknown key on the parts file", PARTS_FILE, ("version",), 1, False),
    ("no note on the parts file", PARTS_FILE, ("note",), DELETE, True),
    ("a parts file naming its schema", PARTS_FILE, ("$schema",), PARTS["$id"], True),
    ("counted pooled NIC ports without {n}", PARTS_FILE, (*DIMM, "ports"),
     [{"name": "LAN", "count": 2}], False),
    ("a note that isn't text", PARTS_FILE, ("note",), 5, False),
    ("pools as a list", PARTS_FILE, ("pools",), [], False),
    ("a pool that isn't a list", PARTS_FILE, ("pools", "ddr5-6400-rdimm"), {}, False),
    ("a pool no family names", PARTS_FILE, ("pools", "spare"), [], True),
    ("an unknown key in a pool no family names", PARTS_FILE, ("pools", "spare"),
     [{"kind": "cpu", "model": "X", "price": 1}], False),
    ("an unknown key on a pooled part", PARTS_FILE, (*DIMM, "price"), 1, False),
    ("a part kind other than those listed", PARTS_FILE, (*DIMM, "kind"), "fan", False),
    ("a capacity written as text", PARTS_FILE, (*DIMM, "capacity_gb"), "64", False),
    ("a fractional capacity", PARTS_FILE, (*DIMM, "capacity_gb"), 64.5, True),
    ("a capacity just too big", PARTS_FILE, (*DIMM, "capacity_gb"), MAX_CAPACITY_GB + 1, False),
    ("too many cores", PARTS_FILE, ("pools", "xeon6-6500p-6700p-6700e", 0, "cores"),
     MAX_COUNT + 1, False),
    ("one-socket-only as 1", PARTS_FILE, ("pools", "xeon6-6500p-6700p-6700e", 0,
                                          "single_socket"), 1, False),
    ("an unknown key on the optics file", OPTICS_FILE, ("version",), 1, False),
    ("no note on the optics file", OPTICS_FILE, ("note",), DELETE, True),
    ("an optics file naming its schema", OPTICS_FILE, ("$schema",), OPTICS["$id"], True),
    ("a $schema that is a number", OPTICS_FILE, ("$schema",), 1, False),
    ("a new cage", OPTICS_FILE, ("cages", "CFP2"), ["CFP2"], True),
    ("cages as a list", OPTICS_FILE, ("cages",), [], False),
    ("a cage's forms as text", OPTICS_FILE, ("cages", "SFP"), "SFP", False),
    ("an unknown key on a medium", OPTICS_FILE, (*OM4, "colour"), "aqua", False),
    ("a media class other than those listed", OPTICS_FILE, (*OM4, "class"), "plastic", False),
    ("a medium of an unknown link type", OPTICS_FILE, (*OM4, "link_type"), "pigeon", False),
    ("a medium that isn't an object", OPTICS_FILE, ("media", 0), "om4", False),
    ("an unknown key on a transceiver", OPTICS_FILE, (*SR, "price"), 1, False),
    ("a transceiver that says it isn't builtin", OPTICS_FILE, (*SR, "builtin"), False, True),
    ("builtin as text", OPTICS_FILE, (*SR, "builtin"), "yes", False),
    ("a rate written as text", OPTICS_FILE, (*SR, "rate_mbps"), "10000", False),
    ("a module rate just too fast", OPTICS_FILE, (*SR, "rate_mbps"), MAX_SPEED_MBPS + 1,
     False),
    ("media driven of an unknown class", OPTICS_FILE, (*SR, "media"), "plastic", False),
    ("a vendor part with no wavelength", OPTICS_FILE, (*CISCO_SR, "wavelength_nm"), None, True),
    ("a fractional wavelength", OPTICS_FILE, (*CISCO_SR, "wavelength_nm"), 850.5, False),
    ("a wavelength just too long", OPTICS_FILE, (*CISCO_SR, "wavelength_nm"),
     MAX_WAVELENGTH_NM + 1, False),
    ("a reach as text", OPTICS_FILE, (*SR, "reach_m"), {"om4": "400"}, False),
    ("a reach just too far", OPTICS_FILE, (*SR, "reach_m"), {"om4": MAX_LENGTH_M + 1}, False),
    ("a blank transceiver source", OPTICS_FILE, (*SR, "source"), "", False),
    ("a vendor part with no checked date", OPTICS_FILE, (*CISCO_SR, "checked"), "", False),
    ("a generic type with a checked date", OPTICS_FILE, (*SR, "checked"), "2026-11-26", False),
    ("a generic type checked as a number", OPTICS_FILE, (*SR, "checked"), 0, False),
]


@pytest.fixture(scope="module")
def base_docs() -> dict[str, dict]:
    return {name: shipped(name) for name in CATALOG_FILES}


@pytest.mark.parametrize(("what", "name", "path", "value", "accepted"), EDITS,
                         ids=[edit[0] for edit in EDITS])
def test_the_loader_loads_a_file_exactly_when_the_schema_accepts_it(
        monkeypatch, base_docs, what, name, path, value, accepted):
    doc = edited(base_docs[name], path, value)
    errors = validate(doc, schema_of(name))
    loaded = loads(monkeypatch, {name: doc})
    assert loaded is accepted, f"the loader {'loads' if loaded else 'refuses'} {what}"
    assert (errors == []) is accepted, errors


@pytest.mark.parametrize(("root", "definition", "keys", "required", "file", "path"),
                         [case for case in KEYS if case[5] is not None],
                         ids=[f"{case[4]}-{case[1]}" for case in KEYS if case[5] is not None])
def test_each_required_property_is_refused_missing_by_both(
        monkeypatch, base_docs, root, definition, keys, required, file, path):
    for key in required:
        doc = edited(base_docs[file], (*path, key), DELETE)
        assert validate(doc, root) != [], (definition, key)
        assert loads(monkeypatch, {file: doc}) is False, (definition, key)


def test_the_shipped_files_load(monkeypatch, base_docs):
    assert loads(monkeypatch, base_docs)


def test_the_loader_checks_everything_the_schemas_state():
    """There is no LOOSER_LOADER list any more: the descriptions say so."""
    for schema in SCHEMAS.values():
        assert "checks everything this schema states" in schema["description"]
        assert "looser" not in schema["description"]


# Files the loader refuses that the schema accepts, because they name
# something in another file or repeat a bay's form: (what, file, path,
# new value, the schema whose description gives the rule, the words it
# uses).
CANT_EXPRESS = [
    ("a cage optics.json doesn't have", CISCO, (*GROUP, "form"), "SFP9000",
     VENDOR, "a port group's form, a NIC card port's included, names a cage in the cages "
     "table of optics.json"),
    ("a NIC port cage optics.json doesn't have", LENOVO, (*NIC, "ports", 0, "form"), "SFP9000",
     VENDOR, "a NIC card port's included, names a cage"),
    ("a pooled NIC port cage optics.json doesn't have", PARTS_FILE, (*DIMM, "ports"),
     [{"name": "LAN", "form": "SFP9000"}], PARTS,
     "a NIC card port's form names a cage in the cages table of optics.json"),
    ("two bay entries of one form", LENOVO, (*HARDWARE, "bays"),
     [{"form": "2.5in", "count": 2}, {"form": "2.5in", "count": 2, "nvme_only": True}],
     VENDOR, "no two drive bays of one hardware share a form"),
    ("an optic optics.json doesn't have", CISCO, (*GROUP, "optic"), "10GBASE-XX",
     VENDOR, "optic names the standard of a generic transceiver in optics.json"),
    ("an optic that is a builtin PHY", CISCO, (*GROUP, "optic"), "10GBASE-T",
     VENDOR, "isn't builtin"),
    ("a pool parts.json doesn't have", LENOVO, (*OPTIONS, "pools"), ["no-such-pool"],
     VENDOR, "name pools in parts.json"),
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
    assert validate(doc, schema_of(name)) == [], what
    assert not loads(monkeypatch, {name: doc}), what
    assert words in described_in["description"]


# ----------------------------------------------------- the files as text
class _Text:
    """Package data whose catalog files read as `change` makes them."""

    def __init__(self, real: Any, change: Any, name: str = "") -> None:
        self.real, self.change, self.name = real, change, name

    def joinpath(self, name: str) -> _Text:
        return _Text(self.real.joinpath(name), self.change, name)

    def read_bytes(self) -> bytes:
        # Changed as text, or as bytes if `change` returns bytes.
        changed = self.change(self.name, self.real.read_text("utf-8"))
        return changed if isinstance(changed, bytes) else changed.encode("utf-8")


def load_error(monkeypatch: pytest.MonkeyPatch, module: Any, change: Any) -> str | None:
    """Why the catalog doesn't load with its files' text changed, or None."""
    real = files(catalog)
    with monkeypatch.context() as patch:
        patch.setattr(module, "files", lambda _package: _Text(real, change))
        _clear()
        try:
            load_everything()
        except CheckError as exc:
            return str(exc)
        finally:
            _clear()
    return None


@pytest.mark.parametrize("module", [catalog, optics])
def test_a_file_with_a_byte_order_mark_loads(monkeypatch, module):
    assert load_error(monkeypatch, module, lambda _name, text: "\ufeff" + text) is None
    for schema in SCHEMAS.values():
        assert "UTF-8, optionally after a byte order mark" in schema["description"]


def _repeat_a_key(name: str, text: str) -> str:
    return text.replace("{", '{"x": 1, "x": 2, ', 1) if name in ("cisco.json", OPTICS_FILE) \
        else text


def _lone_surrogate(name: str, text: str) -> str:
    return text.replace('"', '"\\udc00', 1) if name in (PARTS_FILE, OPTICS_FILE) else text


def _cut_short(name: str, text: str) -> str:
    return text[:-3] if name in ("cisco.json", OPTICS_FILE) else text


def _not_utf8(name: str, text: str) -> str | bytes:
    return text.encode("utf-8").replace(b'"', b'"\xff', 1) \
        if name in (PARTS_FILE, OPTICS_FILE) else text


def _a_list(name: str, text: str) -> str:
    return "[]" if name in ("cisco.json", OPTICS_FILE) else text


@pytest.mark.parametrize(("module", "change", "expected"), [
    (catalog, _repeat_a_key, "cisco.json: a JSON object repeats the key 'x'"),
    (optics, _repeat_a_key, "optics.json: a JSON object repeats the key 'x'"),
    (catalog, _lone_surrogate, "parts.json: a JSON object key is not valid Unicode text"),
    (optics, _lone_surrogate, "optics.json: a JSON object key is not valid Unicode text"),
    (catalog, _cut_short, "cisco.json: not valid JSON: Expecting "),
    (optics, _cut_short, "optics.json: not valid JSON: Expecting "),
    (catalog, _not_utf8, "parts.json: not UTF-8 text: byte 0xff at offset "),
    (optics, _not_utf8, "optics.json: not UTF-8 text: byte 0xff at offset "),
    (catalog, _a_list, "cisco.json: the vendor file must be an object, not a list"),
    (optics, _a_list, "optics.json: the optics file must be an object, not a list"),
])
def test_repeated_keys_and_invalid_text_are_refused_naming_the_file(
        monkeypatch, module, change, expected):
    error = load_error(monkeypatch, module, change)
    assert error is not None and error.startswith(expected), error
    for schema in SCHEMAS.values():
        assert "no JSON object repeats a key" in schema["description"]
        assert "valid Unicode text" in schema["description"]


DEEPEST = MAX_JSON_DEPTH


@pytest.mark.parametrize(("raw", "expected"), [
    (b"1" * 5000, "not valid JSON: 'Exceeds the limit"),
    # Well-formed, one level too deep, and far too deep.
    (b"[" * (DEEPEST + 1) + b"]" * (DEEPEST + 1), f"not valid JSON: nested more than {DEEPEST}"),
    (b'{"a":' * (DEEPEST + 1) + b"1" + b"}" * (DEEPEST + 1),
     f"not valid JSON: nested more than {DEEPEST}"),
    (b"[" * 200_000 + b"]" * 200_000, f"not valid JSON: nested more than {DEEPEST}"),
    # Unclosed: whatever the interpreter's parser would say, it never gets there.
    (b"[" * 100_000, "not valid JSON: "),
    (b"[" * 5, "not valid JSON: Expecting value"),
    (b'{"a": 1, "a": 1}', "a JSON object repeats the key 'a'"),
    (b"\xef\xbb\xbf{}", None),
])
def test_parse_json_turns_every_failure_into_a_check_error(raw, expected):
    if expected is None:
        assert parse_json(raw) == {}
        return
    with pytest.raises(CheckError) as caught:
        parse_json(raw)
    assert str(caught.value).startswith(expected), str(caught.value)


@pytest.mark.parametrize("raw", [
    b"[" * DEEPEST + b"]" * DEEPEST,
    # Brackets in a string, an escaped quote among them, aren't nesting.
    b'["' + b"[{" * 200 + b'\\"' + b"[" * 200 + b'"]',
])
def test_parse_json_counts_only_the_nesting_itself(raw):
    assert json.dumps(parse_json(raw)).encode() == raw.replace(b": ", b":")


def test_the_shipped_catalog_files_nest_well_within_the_limit():
    for name in CATALOG_FILES:
        check_depth(json.dumps(shipped(name)), DEEPEST // 4)


@pytest.mark.parametrize("load", ["load_catalog", "load_modules"])
def test_an_error_in_optics_json_is_blamed_on_it_alone(monkeypatch, base_docs, load):
    """parts.json's NIC ports name optics.json's cages, so optics.json is
    read first: its error isn't reported inside a parts.json location."""
    parts = edited(base_docs[PARTS_FILE], (*DIMM, "ports"), [{"name": "LAN", "form": "RJ45"}])
    optics_doc = edited(base_docs[OPTICS_FILE], (*SR, "rate_mbps"), "fast")
    with pytest.raises(CheckError) as caught, \
            catalog_with(monkeypatch, {PARTS_FILE: parts, OPTICS_FILE: optics_doc}):
        getattr(catalog, load)()
    assert str(caught.value).startswith("optics.json, transceiver '10GBASE-SR': ")
    assert PARTS_FILE not in str(caught.value)


def test_a_port_rate_is_typed_as_the_number_it_may_be():
    """A fractional rate is stored as a float, and the types say so."""
    assert get_type_hints(PortSpec)["speed"] == int | float | None
    assert get_type_hints(Part)["ports"] == tuple[tuple[str, int, int | float | None,
                                                        str | None], ...]


def test_a_whole_number_written_as_a_float_loads_as_an_int(monkeypatch, base_docs):
    doc = edited(base_docs[CISCO], (*GROUP, "count"), 24.0)
    doc = edited(doc, (*GROUP, "speed"), 1000.0)
    doc = edited(doc, (*C8300, "module_limits", "sm"), 1.0)
    lenovo = edited(base_docs[LENOVO], (*NIC, "ports", 0, "count"), 4.0)
    lenovo = edited(lenovo, (*D3, "count"), 4.0)
    with catalog_with(monkeypatch, {CISCO: doc, LENOVO: lenovo}):
        c9300 = catalog.find_template("Cisco/C9300-24T")
        assert c9300 is not None
        port = c9300.ports[0]
        assert type(port.speed) is int and len(c9300.build_interfaces()) == 24 + 2
        c8300 = next(t for t in catalog.load_catalog() if t.family == "Catalyst 8300 Edge")
        assert [type(n) for _, n in c8300.module_limits] == [int]
        d3 = catalog.find_template("Lenovo/ThinkSystem D3 Chassis")
        assert d3 is not None and len(d3.node_bays) == 4
    for schema in SCHEMAS.values():
        assert "2.0, as JSON Schema allows; NetPlanner reads either" in schema["description"]


# --------------------------------------------- what the loader says, word for word
# (file, path, new value, the start of the message)
WHERE = [
    (CISCO, (*C9300_24T, "speeed"), 1,
     "cisco.json, family 'Catalyst 9300', model 'C9300-24T': "
     "unknown key 'speeed' in a model"),
    (LENOVO, (*HARDWARE, "gpus"), 2,
     "lenovo.json, family 'ThinkSystem SR630 V4', model 'ThinkSystem SR630 V4 (4x 2.5in)', "
     "hardware: unknown key 'gpus' in the hardware"),
    (LENOVO, (*D3, "speed"), 1,
     "lenovo.json, family 'ThinkSystem D3 Chassis', model 'ThinkSystem D3 Chassis', "
     "node bays 'Node {n}': unknown key 'speed' in the node bays"),
    (CISCO, (*C8300, "module_limits", "sm"), 0,
     "cisco.json, family 'Catalyst 8300 Edge': family field 'module_limits' at 'sm' is not a "
     "whole number from 1 to 100000: 0"),
    (CISCO, (*C9300, "module_slots"), [":supervisor"],
     "cisco.json, family 'Catalyst 9300': module slot ':supervisor' has no id"),
    (CISCO, (*C9300_24T, "module_slots"), ["1/1:supervisr"],
     "cisco.json, family 'Catalyst 9300', model 'C9300-24T': "
     "module slot '1/1:supervisr' is of an unknown kind"),
    (CISCO, (*C8300, "module_limits", "smm"), 1,
     "cisco.json, family 'Catalyst 8300 Edge': family field 'module_limits' names an "
     "unknown kind 'smm'"),
    (CISCO, (*CONSOLE, "optic"), "10GBASE-SR",
     "cisco.json, family 'Catalyst 9300', port group 'Console (RJ-45)': "
     "a console port has no optics"),
    (LENOVO, (*NIC, "ports", 0, "name"), "{slot} Port",
     "lenovo.json, family 'ThinkSystem SR630 V4', options, part "
     "'Broadcom 5719 1GbE RJ45 4-port OCP', port group '{slot} Port': "
     "a count of 4 needs {n} in the name"),
    (LENOVO, (*NIC, "ports", 0, "form"), "SFP9000",
     "lenovo.json, family 'ThinkSystem SR630 V4', options, part "
     "'Broadcom 5719 1GbE RJ45 4-port OCP', port group '{slot} Port {n}': "
     "unknown form 'SFP9000': not a cage in optics.json"),
    (LENOVO, (*HARDWARE, "bays"), [{"form": "M.2", "count": 2}, {"form": "M.2", "count": 1}],
     "lenovo.json, family 'ThinkSystem SR630 V4', model 'ThinkSystem SR630 V4 (4x 2.5in)', "
     "hardware, bay 'M.2': another bay entry has the same form"),
    (OPTICS_FILE, ("cages", "x" * 300), 5, "optics.json: cages field 'xxx"),
    (PARTS_FILE, ("pools", "x" * 300), {}, "parts.json, pool 'xxx"),
    (CISCO, (*GROUP, "speed"), "1000",
     "cisco.json, family 'Catalyst 9300', model 'C9300-24T', "
     "port group 'GigabitEthernet1/0/{n}': "
     "port group field 'speed' is not a number from 0 to 1000000000"),
    (CISCO, (*C9300, "checked"), "26 Nov 2026",
     "cisco.json, family 'Catalyst 9300': family field 'checked' is not a YYYY-MM-DD date"),
    (CISCO, (*NM_8X, "source"), " ",
     "cisco.json, module 'C9300-NM-8X': module field 'source' is blank"),
    (CISCO, (*C9300, "models", 0), {"model": "x" * 300, "ports": [], "colour": 1},
     "cisco.json, family 'Catalyst 9300', model 'xxx"),
    (LENOVO, (*HARDWARE, "bays", 0, "count"), 0,
     "lenovo.json, family 'ThinkSystem SR630 V4', model 'ThinkSystem SR630 V4 (4x 2.5in)', "
     "hardware, bay '2.5in': bay field 'count' is not a whole number from 1 to 100000: 0"),
    (LENOVO, (*OPTIONS, "pools"), ["no-such-pool"],
     "lenovo.json, family 'ThinkSystem SR630 V4', options: "
     "options name a pool parts.json doesn't have: 'no-such-pool'"),
    (CISCO, (*GROUP, "form"), "SFP9000",
     "cisco.json, family 'Catalyst 9300', model 'C9300-24T', "
     "port group 'GigabitEthernet1/0/{n}': unknown form 'SFP9000'"),
    (PARTS_FILE, (*DIMM, "kind"), "fan",
     "parts.json, pool 'ddr5-6400-rdimm', part "),
    (OPTICS_FILE, (*SR, "rate_mbps"), MAX_SPEED_MBPS + 1,
     "optics.json, transceiver '10GBASE-SR': transceiver field 'rate_mbps' is not a whole "
     "number from 0 to 1000000000"),
    (OPTICS_FILE, (*OM4, "class"), "plastic",
     "optics.json, medium 'om4': medium field 'class' is not one of"),
]


@pytest.mark.parametrize(("name", "path", "value", "expected"), WHERE,
                         ids=[case[3][:60] for case in WHERE])
def test_each_error_names_the_file_and_the_entry(monkeypatch, base_docs, name, path, value,
                                                  expected):
    doc = edited(base_docs[name], path, value)
    with pytest.raises(CheckError) as caught, catalog_with(monkeypatch, {name: doc}):
        load_everything()
    assert str(caught.value).startswith(expected), str(caught.value)
    assert "x" * 100 not in str(caught.value)  # quoted short, through shown()
    # Raised from None: the message says it all, with no chained error.
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


@pytest.mark.parametrize(("data", "expected"), [
    ({"name": "x", "colour": "red"}, "unknown key 'colour' in a port group"),
    ({"name": "x", "k" * 300: 1}, "unknown key 'kkk"),
    ({}, "no 'name' in a port group"),
    ("x", "a port group must be an object, not a str"),
    ([{"name": "x"}], "a port group must be an object, not a list"),
])
def test_an_unknown_or_missing_key_is_refused_naming_it_short(data, expected):
    with pytest.raises(CheckError) as caught:
        check_keys("a port group", data, PORT_GROUP_KEYS, ("name",))
    assert str(caught.value).startswith(expected)
    assert "k" * 300 not in str(caught.value)  # quoted through shown()


# --------------------------------------- what the catalog places, a plan keeps
def _placed_plan() -> NetworkPlan:
    """A device from every template, with every module that fits its
    ports and the parts its family takes, the way the app places them."""
    plan = NetworkPlan(name="Catalog")
    seen_families: set[tuple[str, str]] = set()
    for template in catalog.load_catalog():
        device = Device(name=template.model, device_type=template.device_type,
                        manufacturer=template.manufacturer, device_model=template.model,
                        notes=template.summary, interfaces=template.build_interfaces())
        family = (template.manufacturer, template.family)
        if template.options and family not in seen_families:
            seen_families.add(family)
            for part in template.options.parts:
                component, ports = part.to_component(slot="Slot 1")
                device.components.append(component)
                device.interfaces += ports
        plan.add_device(device)
    modules = Device(name="modules", device_type=DeviceType.SWITCH, interfaces=[
        Interface(name=f"m{index}", cage=spec.part.form, transceiver=spec.build())
        for index, spec in enumerate(optics.load_transceivers())])
    modules.interfaces += [port for module in catalog.load_modules()
                           for port in module.build_interfaces("1/1")]
    plan.add_device(modules)
    return plan


def test_everything_the_catalog_places_saves_a_plan_that_opens(tmp_path):
    path = tmp_path / "catalog.netplan"
    save_project(_placed_plan(), path)
    assert len(load_project(path).devices) == len(catalog.load_catalog()) + 1


def test_a_fractional_rate_is_placed_and_saved_as_written(monkeypatch, base_docs, tmp_path):
    cisco = edited(base_docs[CISCO], (*MANAGEMENT, "speed"), 1.544)
    lenovo = edited(base_docs[LENOVO], (*NIC, "ports", 0, "speed"), 2.048)
    path = tmp_path / "t1.netplan"
    with catalog_with(monkeypatch, {CISCO: cisco, LENOVO: lenovo}):
        save_project(_placed_plan(), path)
    speeds = {(iface.name, iface.max_speed_mbps)
              for device in load_project(path).devices for iface in device.interfaces}
    assert ("GigabitEthernet0/0", 1.544) in speeds
    assert ("Slot 1 Port 1", 2.048) in speeds


def test_a_catalog_at_every_bound_still_saves_a_plan_that_opens(monkeypatch, base_docs,
                                                                 tmp_path):
    """The loader's bounds are the plan file's: a template, a part and a
    module at the very top of each still make a plan that reopens."""
    cisco = edited(base_docs[CISCO], (*GROUP, "speed"), MAX_SPEED_MBPS)
    lenovo = edited(base_docs[LENOVO], (*NIC, "ports", 0, "speed"), MAX_SPEED_MBPS)
    parts = edited(base_docs[PARTS_FILE], (*DIMM, "capacity_gb"), MAX_CAPACITY_GB)
    parts = edited(parts, ("pools", "xeon6-6500p-6700p-6700e", 0, "cores"), MAX_COUNT)
    optics_doc = edited(base_docs[OPTICS_FILE], (*CISCO_SR, "rate_mbps"), MAX_SPEED_MBPS)
    optics_doc = edited(optics_doc, (*CISCO_SR, "wavelength_nm"), MAX_WAVELENGTH_NM)
    optics_doc = edited(optics_doc, (*CISCO_SR, "reach_m"), {"om4": MAX_LENGTH_M})
    path = tmp_path / "bounds.netplan"
    with catalog_with(monkeypatch, {CISCO: cisco, LENOVO: lenovo, PARTS_FILE: parts,
                                    OPTICS_FILE: optics_doc}):
        save_project(_placed_plan(), path)
    load_project(path)
