"""The published .netplan JSON Schema (ROADMAP 1.2) matches the code.

netplanner/schemas/netplan-v1.schema.json is what other tools read and
write plans by. The contract: every file the schema accepts opens in
NetPlanner. The loader may open a little more, so older files still
load, but each such case is named in the schema's description and
pinned by a test here (LOOSER_LOADER). Four kinds of check:

- Every plan the app writes validates: a plan with every kind of
  object, the maximal rendering plan, an empty one, Hypothesis's
  round-trip plans, and the .netplan fixtures in tests/fixtures.
- The schema follows the code: its enums are the code's enums, each
  object's properties are its dataclass's fields, every type, bound and
  null the loader checks is the one the schema states, and the
  envelope's properties are the keys save_project writes. Changing any
  of them in the code without updating the schema fails here.
- The schema agrees with the loader: for a table of edited files,
  load_project opens a file exactly when the schema accepts it, apart
  from the listed cases where the loader is looser.
- The loader's own rules for the file as a whole: a byte order mark,
  repeated keys, whole numbers written as floats, and blank plan ids.

The validator, tests/schema_check.py, is tested at the end.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings

from netplanner import checks
from netplanner.domain.catalog.optics import transceivers_for
from netplanner.domain.entities import (
    VLAN_ID_MAX,
    VLAN_ID_MIN,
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
from netplanner.errors import PersistenceError, ProjectFileError
from netplanner.persistence import repository
from netplanner.persistence.checks import (
    MAX_CAPACITY_GB,
    MAX_COORD,
    MAX_COUNT,
    MAX_LENGTH_M,
    MAX_SPEED_MBPS,
    MAX_WAVELENGTH_NM,
    NOT_BLANK_PATTERN,
)
from netplanner.persistence.db import DeviceRow, LinkRow, PlanRow
from netplanner.persistence.project_file import FORMAT_VERSION, load_project, save_project
from netplanner.persistence.repository import _MAX_FONT_SIZE
from tests.schema_check import SUPPORTED, SchemaError, check_schema, validate
from tests.test_coverage_export import maximal_plan
from tests.test_round_trip import _tiny_png, plans

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "netplan"
# Read as package data, the way an installed NetPlanner carries it.
SCHEMA = json.loads(
    files("netplanner.schemas").joinpath("netplan-v1.schema.json").read_text(encoding="utf-8"))
DEFS = SCHEMA["$defs"]


def full_plan() -> NetworkPlan:
    """A plan with one of every kind of object, every field set."""
    plan = NetworkPlan(name="Every object")
    vlan = plan.add_vlan(Vlan(vlan_id=10, name="Servers"))
    subnet = plan.add_subnet(Subnet(cidr="10.0.10.0/24", name="srv", vlan_id=vlan.id))
    site = plan.add_site(Site(name="HQ", x=-50, y=-50, width=900, height=700,
                              color="#00838f", notes="Main building"))
    plan.add_textbox(TextBox(text="Rack A", x=10, y=-30, width=150, font_size=14,
                             bold=True, color="#c62828"))
    plan.add_underlay(Underlay(image_png_b64=_tiny_png((10, 20, 30)), name="floor.png",
                               x=-100, y=-100, width=1200, height=900, opacity=0.4,
                               locked=False))
    module = transceivers_for(None)[0].build()
    switch = Device(
        name="core-sw", device_type=DeviceType.SWITCH, site_id=site.id, x=0, y=0,
        notes="Core", device_model="Model X", manufacturer="Example",
        loopback_ip="10.255.0.1/32", native_vlan=10, status=DeviceStatus.PLANNED,
        interfaces=[
            Interface(name="Gi1/0/1", ip_address="10.0.10.1/24", subnet_id=subnet.id,
                      vlan_mode=VlanMode.TRUNK, trunk_vlans=[10, 20],
                      max_speed_mbps=10_000, cage=module.form, transceiver=module),
            Interface(name="Console", terminal=True, max_speed_mbps=None),
        ],
        configs=[ConfigFile(filename="core.cfg", content="hostname core-sw\n",
                            config_format=ConfigFormat.CISCO_IOS,
                            source_path="configs/core.cfg")],
    )
    frame = Device(name="frame", device_type=DeviceType.ENCLOSURE, x=300, y=0)
    blade = Device(
        name="blade-1", device_type=DeviceType.SERVER, x=300, y=200,
        enclosure_id=frame.id, enclosure_bay="Bay 1",
        interfaces=[Interface(name="eth0")],
    )
    blade.components = [
        Component(kind="cpu", model="CPU X", quantity=2, cores=32, detail="32 cores"),
        Component(kind="drive", model="SSD Y", slot="Bay 0", capacity_gb=3840.0,
                  form="2.5in"),
        Component(kind="nic", model="NIC Z", interface_ids=[blade.interfaces[0].id]),
    ]
    for device in (switch, frame, blade):
        plan.add_device(device)
    plan.add_link(Link(a_device_id=switch.id, b_device_id=blade.id,
                       a_interface_id=switch.interfaces[0].id,
                       b_interface_id=blade.interfaces[0].id,
                       link_type=LinkType.FIBER, bandwidth_mbps=10_000,
                       bandwidth_auto=False, label="uplink", cable="om4", length_m=30.0))
    return plan


def exported(plan: NetworkPlan, folder: Path) -> dict:
    path = folder / "plan.netplan"
    save_project(plan, path)
    return json.loads(path.read_text(encoding="utf-8"))


def opens(doc: Any, folder: Path) -> bool:
    """Whether load_project opens `doc`, written out as a file."""
    path = folder / "edited.netplan"
    path.write_text(json.dumps(doc), encoding="utf-8")
    try:
        load_project(path)
    except ProjectFileError:
        return False
    return True


# ------------------------------------------------------------- the file
def test_the_schema_file_is_draft_2020_12_with_a_stable_id():
    assert SCHEMA["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert SCHEMA["$id"] == (
        "https://raw.githubusercontent.com/christopherwc/netplanner/main/"
        "netplanner/schemas/netplan-v1.schema.json")
    assert SCHEMA["title"] and SCHEMA["description"]
    assert SCHEMA["properties"]["version"]["const"] == FORMAT_VERSION
    check_schema(SCHEMA)  # every keyword and $ref is one the validator checks


def test_the_validator_supports_exactly_the_keywords_the_schema_uses():
    """No keyword the validator handles goes unused, so none is untested
    by the plans below, and none the schema uses goes unhandled."""
    used: set[str] = set()

    def walk(schema: Any) -> None:
        if not isinstance(schema, dict):
            return  # true or false
        used.update(schema)
        for key in ("properties", "$defs"):
            for sub in schema.get(key, {}).values():
                walk(sub)
        for key in ("items", "additionalProperties"):
            walk(schema.get(key))
        for sub in schema.get("anyOf", []):
            walk(sub)

    walk(SCHEMA)
    assert used == SUPPORTED


# -------------------------------------------- every plan the app writes
def test_a_plan_with_every_kind_of_object_validates(tmp_path):
    doc = exported(full_plan(), tmp_path)
    assert all(doc[key] for key in
               ("devices", "links", "subnets", "vlans", "sites", "textboxes", "underlays"))
    assert validate(doc, SCHEMA) == []


def test_the_maximal_and_the_empty_plan_validate(tmp_path):
    assert validate(exported(maximal_plan(), tmp_path), SCHEMA) == []
    assert validate(exported(NetworkPlan(name=""), tmp_path), SCHEMA) == []


@settings(max_examples=30, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large,
                                 HealthCheck.function_scoped_fixture])
@given(plans())
def test_every_generated_plan_validates(tmp_path, plan):
    assert validate(exported(plan, tmp_path), SCHEMA) == []


FIXTURE_FILES = sorted(FIXTURES.glob("*.netplan"))


def test_the_fixtures_are_there():
    assert {path.name for path in FIXTURE_FILES} >= {
        "minimal.netplan", "maximal.netplan", "legacy-ports.netplan"}


@pytest.mark.parametrize("path", FIXTURE_FILES, ids=[path.name for path in FIXTURE_FILES])
def test_each_fixture_validates_and_opens(path):
    assert validate(json.loads(path.read_text(encoding="utf-8")), SCHEMA) == []
    load_project(path)


def test_the_legacy_fixture_keeps_its_port_rates():
    """Written the way an older build wrote ports: a media class and an
    override instead of a rate, and no VLAN mode or MAC."""
    edge = load_project(FIXTURES / "legacy-ports.netplan").devices[0]
    assert [port.max_speed_mbps for port in edge.interfaces] == [10_000, 200]
    assert edge.status is DeviceStatus.ACTIVE


# ------------------------------------------------- the schema follows the code
@pytest.mark.parametrize(("name", "enum"), [
    ("deviceType", DeviceType),
    ("deviceStatus", DeviceStatus),
    ("vlanMode", VlanMode),
    ("linkType", LinkType),
    ("configFormat", ConfigFormat),
])
def test_the_schema_enums_are_the_code_enums(name, enum):
    assert DEFS[name]["enum"] == [member.value for member in enum]


# Interface fields the loader still reads from older files and drops.
LEGACY_INTERFACE = {"interface_type", "speed_mbps_override", "type_label_override"}


@pytest.mark.parametrize(("name", "entity", "extra_required"), [
    ("device", Device, {"device_type"}),  # its default isn't used on load
    ("interface", Interface, set()),
    ("transceiver", Transceiver, set()),
    ("config", ConfigFile, set()),
    ("component", Component, set()),
    ("link", Link, set()),
    ("site", Site, set()),
    ("vlan", Vlan, set()),
    ("subnet", Subnet, set()),
    ("textbox", TextBox, set()),
    ("underlay", Underlay, set()),
])
def test_each_object_lists_its_dataclass_fields(name, entity, extra_required):
    fields = dataclasses.fields(entity)
    legacy = LEGACY_INTERFACE if entity is Interface else set()
    definition = DEFS[name]
    assert set(definition["properties"]) == {f.name for f in fields} | legacy
    required = {f.name for f in fields if f.default is dataclasses.MISSING
                and f.default_factory is dataclasses.MISSING}
    assert set(definition["required"]) == required | extra_required
    # Entity(**data) refuses a key it doesn't know.
    assert definition["additionalProperties"] is False


def test_the_envelope_lists_what_save_project_writes(tmp_path):
    assert set(SCHEMA["properties"]) == set(exported(NetworkPlan(name="x"), tmp_path))
    assert SCHEMA["additionalProperties"] is True  # the loader ignores other keys


def effective(schema: dict) -> dict:
    """`schema` with its $ref, if any, merged in."""
    if "$ref" not in schema:
        return schema
    target = DEFS[schema["$ref"].removeprefix("#/$defs/")]
    return {**effective(target), **{k: v for k, v in schema.items() if k != "$ref"}}


def prop(definition: str, name: str) -> dict:
    return effective(DEFS[definition]["properties"][name])


@pytest.mark.parametrize(("definition", "name", "low", "high"), [
    ("device", "x", -MAX_COORD, MAX_COORD),
    ("device", "native_vlan", VLAN_ID_MIN, VLAN_ID_MAX),
    ("interface", "access_vlan", VLAN_ID_MIN, VLAN_ID_MAX),
    ("interface", "max_speed_mbps", 0, MAX_SPEED_MBPS),
    ("interface", "speed_mbps_override", 0, MAX_SPEED_MBPS),
    ("transceiver", "rate_mbps", 0, MAX_SPEED_MBPS),
    ("transceiver", "wavelength_nm", 0, MAX_WAVELENGTH_NM),
    ("component", "quantity", 1, MAX_COUNT),
    ("component", "cores", 0, MAX_COUNT),
    ("component", "capacity_gb", 0, MAX_CAPACITY_GB),
    ("link", "bandwidth_mbps", 0, MAX_SPEED_MBPS),
    ("link", "length_m", 0, MAX_LENGTH_M),
    ("site", "width", 0, MAX_COORD),
    ("textbox", "font_size", 1, _MAX_FONT_SIZE),
    ("underlay", "width", 1, MAX_COORD),
    ("underlay", "opacity", 0, 1),
    ("vlan", "vlan_id", VLAN_ID_MIN, VLAN_ID_MAX),
])
def test_the_schema_bounds_are_the_code_constants(definition, name, low, high):
    schema = prop(definition, name)
    assert (schema["minimum"], schema["maximum"]) == (low, high)


# The loader's checks, by the name each gives the object it checks.
CHECKED_AS = {
    "device": "device", "port": "interface", "module": "transceiver",
    "component": "component", "config": "config", "link": "link", "site": "site",
    "text box": "textbox", "underlay": "underlay", "VLAN": "vlan", "subnet": "subnet",
}
# Checked inline rather than by a checks.py function, so tested by EDITS.
CHECKED_INLINE = {
    ("interface", "transceiver"), ("interface", "type_label_override"),
    ("component", "interface_ids"), ("config", "config_format"),
}
SPIED = ("check_text", "check_bool", "check_number", "check_number_list", "check_number_map",
         "check_position", "check_color", "check_choice", "require_list")


def expected_type(kind: str, optional: bool) -> str | list[str]:
    return [kind, "null"] if optional else kind


def schema_for_check(check: str, args: tuple, kwargs: dict) -> list[tuple[str, dict]]:
    """What the schema should say about each field one loader check covers,
    as (field name, the subset of its schema that the check implies)."""
    if check == "check_text":
        optional = kwargs.get("optional", ())
        return ([(name, {"type": "string"}) for name in args[2:]]
                + [(name, {"type": ["string", "null"]}) for name in optional])
    if check == "check_bool":
        return [(name, {"type": "boolean"}) for name in args[2:]]
    if check == "check_position":
        return [(name, {"type": "number", "minimum": -MAX_COORD, "maximum": MAX_COORD})
                for name in args[2:]]
    if check == "check_color":
        name = args[2] if len(args) > 2 else "color"
        # fullmatch in the code; a length of 7 in the schema, so no engine's
        # reading of $ matters.
        return [(name, {"type": "string", "pattern": f"^{checks._HEX_COLOR.pattern}",
                        "minLength": 7, "maxLength": 7})]
    if check == "check_choice":
        name, choices = args[2], args[3]
        return [(name, {"enum": [member.value for member in choices]})]
    if check == "require_list":
        return [(args[2], {"type": "array"})]
    name, low, high = args[2], args[3], args[4]
    kind = "integer" if kwargs.get("integer") else "number"
    bounds = {"type": expected_type(kind, kwargs.get("optional", False)),
              "minimum": low, "maximum": high}
    if check == "check_number":
        return [(name, bounds)]
    if check == "check_number_list":
        return [(name, {"type": "array", "items": bounds})]
    return [(name, {"type": "object", "additionalProperties": bounds})]  # number map


def test_every_field_the_loader_checks_is_typed_and_bounded_as_the_schema_says(
        monkeypatch, tmp_path):
    """Spies on the loader's checks while it opens a plan with every field
    set, and holds each check against the schema: its type, nullability,
    bounds, enum and color pattern, and whether a choice is required.
    Every property in the schema must be covered by some check."""
    calls: list[tuple[str, tuple, dict]] = []
    for check in SPIED:
        original = getattr(repository, check)

        def spy(*args, _check=check, _original=original, **kwargs):
            calls.append((_check, args, kwargs))
            return _original(*args, **kwargs)

        monkeypatch.setattr(repository, check, spy)
    doc = exported(full_plan(), tmp_path)
    port = doc["devices"][0]["interfaces"][0]
    port.update(interface_type="10g", speed_mbps_override=None)  # checked when present
    assert opens(doc, tmp_path)

    covered = set(CHECKED_INLINE)
    for check, args, kwargs in calls:
        definition = CHECKED_AS[args[0]]
        for name, implied in schema_for_check(check, args, kwargs):
            schema = prop(definition, name)
            for key, value in implied.items():
                if key in ("items", "additionalProperties"):
                    inner = effective(schema[key])
                    assert {k: inner[k] for k in value} == value, (definition, name)
                else:
                    assert schema[key] == value, (definition, name, key)
            if check == "check_choice":
                has_default = (kwargs.get("default", args[4] if len(args) > 4 else None)
                               is not None)
                assert (name in DEFS[definition]["required"]) is not has_default
            covered.add((definition, name))
    every = {(definition, name) for definition in CHECKED_AS.values()
             for name in DEFS[definition]["properties"]}
    assert every - covered == set()


def test_the_plan_id_pattern_is_the_loaders_and_lists_what_strip_removes():
    assert SCHEMA["properties"]["id"]["pattern"] == NOT_BLANK_PATTERN
    # The characters themselves, written as JSON escapes in the file, not
    # regex escapes, which Go's RE2 doesn't accept.
    assert "\\" not in NOT_BLANK_PATTERN
    blank = {chr(code) for code in range(0x110000) if checks.is_blank(chr(code))}
    assert blank == {chr(code) for code in range(0x110000) if chr(code).isspace()}
    assert "\ufeff" not in blank  # a BOM inside an id is a character like any other


# ----------------------------------------------- the schema agrees with the loader
DELETE = object()


def edited(doc: dict, path: tuple, value: Any) -> dict:
    doc = copy.deepcopy(doc)
    *parents, last = path
    target = doc
    for step in parents:
        target = target[step]
    if value is DELETE:
        del target[last]
    else:
        target[last] = value
    return doc


SWITCH, FRAME, BLADE = ("devices", 0), ("devices", 1), ("devices", 2)
PORT, CONSOLE = (*SWITCH, "interfaces", 0), (*SWITCH, "interfaces", 1)
MODULE = (*PORT, "transceiver")

# (what, path, new value, whether both the loader and the schema accept it)
EDITS = [
    ("an unknown key on the plan", ("generator",), "other tool", True),
    ("no version", ("version",), DELETE, True),
    ("version 1.0", ("version",), 1.0, True),
    ("a later version", ("version",), 2, False),
    ("version 0", ("version",), 0, False),
    ("version as text", ("version",), "1", False),
    ("version true", ("version",), True, False),
    ("a null version", ("version",), None, False),
    ("no plan id", ("id",), DELETE, True),
    ("a null plan id", ("id",), None, True),
    ("a blank plan id", ("id",), "  ", False),
    ("a plan id of \\x1c", ("id",), "\x1c", False),
    ("a plan id of NEL", ("id",), "\x85", False),
    ("a plan id of \\v", ("id",), "\v", False),
    ("a plan id of U+FEFF", ("id",), "\ufeff", True),
    ("a plan id with spaces around it", ("id",), " a ", True),
    ("no name", ("name",), DELETE, False),
    ("a wrong format", ("format",), "other", False),
    ("no text boxes", ("textboxes",), DELETE, True),
    ("devices as an empty object", ("devices",), {}, False),
    ("links as an empty object", ("links",), {}, False),
    ("text boxes as an empty object", ("textboxes",), {}, False),
    ("underlays as text", ("underlays",), "", False),
    ("null sites", ("sites",), None, False),
    ("a device without an id", (*FRAME, "id"), DELETE, True),
    ("a device without a status", (*SWITCH, "status"), DELETE, True),
    ("an unknown status", (*SWITCH, "status"), "retired", False),
    ("a device without a type", (*SWITCH, "device_type"), DELETE, False),
    ("an unknown device type", (*SWITCH, "device_type"), "toaster", False),
    ("an unknown key on a device", (*SWITCH, "colour"), "red", False),
    ("ports as an empty object", (*SWITCH, "interfaces"), {}, False),
    ("configs as an empty object", (*SWITCH, "configs"), {}, False),
    ("components as an empty object", (*BLADE, "components"), {}, False),
    ("a coordinate as text", (*SWITCH, "x"), "10", False),
    ("a coordinate as true", (*SWITCH, "y"), True, False),
    ("a coordinate at the edge", (*SWITCH, "x"), MAX_COORD, True),
    ("a coordinate just past the edge", (*SWITCH, "x"), MAX_COORD + 1, False),
    ("a NaN coordinate", (*SWITCH, "x"), float("nan"), False),
    ("an infinite coordinate", (*SWITCH, "y"), float("inf"), False),
    ("a huge integer coordinate", (*SWITCH, "x"), 10**400, False),
    ("native VLAN 4095", (*SWITCH, "native_vlan"), VLAN_ID_MAX + 1, False),
    ("native VLAN 0", (*SWITCH, "native_vlan"), 0, False),
    ("native VLAN 1.0", (*SWITCH, "native_vlan"), 1.0, True),
    ("native VLAN 1.5", (*SWITCH, "native_vlan"), 1.5, False),
    ("a null site", (*SWITCH, "site_id"), None, True),
    ("a numeric loopback", (*SWITCH, "loopback_ip"), 5, False),
    ("no configs", (*SWITCH, "configs"), DELETE, True),
    ("access VLAN 1.0", (*PORT, "access_vlan"), 1.0, True),
    ("trunk VLANs as floats", (*PORT, "trunk_vlans"), [10.0, 20.0], True),
    ("a trunk VLAN 4095", (*PORT, "trunk_vlans"), [10, VLAN_ID_MAX + 1], False),
    ("a repeated trunk VLAN", (*PORT, "trunk_vlans"), [10, 10], True),
    ("trunk VLANs as an empty object", (*PORT, "trunk_vlans"), {}, False),
    ("an unknown VLAN mode", (*PORT, "vlan_mode"), "hybrid", False),
    ("a port without a VLAN mode", (*PORT, "vlan_mode"), DELETE, True),
    ("a fractional port speed", (*PORT, "max_speed_mbps"), 2.5, True),
    ("a negative port speed", (*PORT, "max_speed_mbps"), -1, False),
    ("a port speed just too fast", (*PORT, "max_speed_mbps"), MAX_SPEED_MBPS + 1, False),
    ("a legacy media class beside a rate", (*PORT, "interface_type"), "10g", True),
    ("a numeric legacy media class beside a rate", (*PORT, "interface_type"), 10, False),
    ("a legacy override as text beside a rate",
     (*PORT, "speed_mbps_override"), "fast", False),
    ("a legacy override just too fast",
     (*PORT, "speed_mbps_override"), MAX_SPEED_MBPS + 1, False),
    ("a legacy media name of any kind", (*PORT, "type_label_override"), [1], True),
    ("a null MAC", (*PORT, "mac_address"), None, True),
    ("terminal as 1", (*PORT, "terminal"), 1, False),
    ("an unknown key on a port", (*PORT, "speed"), 1000, False),
    ("a null module", MODULE, None, True),
    ("a module as text", MODULE, "SFP-10G-SR", False),
    ("a module without a model", (*MODULE, "model"), DELETE, False),
    ("a module rate of 1.0", (*MODULE, "rate_mbps"), 1.0, True),
    ("a module rate just too fast", (*MODULE, "rate_mbps"), MAX_SPEED_MBPS + 1, False),
    ("a wavelength just too long", (*MODULE, "wavelength_nm"), MAX_WAVELENGTH_NM + 1, False),
    ("a module reach as text", (*MODULE, "reach_m"), {"om4": "400"}, False),
    ("a module reach just too far", (*MODULE, "reach_m"), {"om4": MAX_LENGTH_M + 1}, False),
    ("a module with an id", (*MODULE, "id"), "x", False),
    ("a config format from a newer build",
     (*SWITCH, "configs", 0, "config_format"), "junos", True),
    ("a config without a format", (*SWITCH, "configs", 0, "config_format"), DELETE, True),
    ("a config without a filename", (*SWITCH, "configs", 0, "filename"), DELETE, False),
    ("a config path", (*SWITCH, "configs", 0, "source_path"), "core.cfg", True),
    ("a component quantity of 0", (*BLADE, "components", 0, "quantity"), 0, False),
    ("a component quantity just too big",
     (*BLADE, "components", 0, "quantity"), MAX_COUNT + 1, False),
    ("component cores as text", (*BLADE, "components", 0, "cores"), "32", False),
    ("component cores just too many",
     (*BLADE, "components", 0, "cores"), MAX_COUNT + 1, False),
    ("a drive just too big",
     (*BLADE, "components", 1, "capacity_gb"), MAX_CAPACITY_GB + 1, False),
    ("an unknown component kind", (*BLADE, "components", 0, "kind"), "fan", True),
    ("component port ids as text",
     (*BLADE, "components", 2, "interface_ids"), "eth0", False),
    ("a link without a type", ("links", 0, "link_type"), DELETE, True),
    ("an unknown link type", ("links", 0, "link_type"), "carrier pigeon", False),
    ("a link without an A end", ("links", 0, "a_device_id"), DELETE, False),
    ("a negative cable length", ("links", 0, "length_m"), -1, False),
    ("a cable just too long", ("links", 0, "length_m"), MAX_LENGTH_M + 1, False),
    ("a link just too fast", ("links", 0, "bandwidth_mbps"), MAX_SPEED_MBPS + 1, False),
    ("a link without auto speed", ("links", 0, "bandwidth_auto"), DELETE, True),
    ("a site color by name", ("sites", 0, "color"), "red", False),
    ("a site color with a newline", ("sites", 0, "color"), "#00838f\n", False),
    ("a site color with a letter after it", ("sites", 0, "color"), "#00838fx", False),
    ("a site color in capitals", ("sites", 0, "color"), "#00838F", True),
    ("a negative site width", ("sites", 0, "width"), -1, False),
    ("a site just too wide", ("sites", 0, "width"), MAX_COORD + 1, False),
    ("a site just too tall", ("sites", 0, "height"), MAX_COORD + 1, False),
    ("an empty site", ("sites", 0), {}, True),
    ("VLAN 4095", ("vlans", 0, "vlan_id"), VLAN_ID_MAX + 1, False),
    ("VLAN 10.0", ("vlans", 0, "vlan_id"), 10.0, True),
    ("a VLAN without a name", ("vlans", 0, "name"), DELETE, False),
    ("a subnet without a CIDR", ("subnets", 0, "cidr"), DELETE, False),
    ("a subnet VLAN number", ("subnets", 0, "vlan_id"), 10, False),
    ("a font size of 0", ("textboxes", 0, "font_size"), 0, False),
    ("the largest font size", ("textboxes", 0, "font_size"), _MAX_FONT_SIZE, True),
    ("a font size just too big", ("textboxes", 0, "font_size"), _MAX_FONT_SIZE + 1, False),
    ("a text box just too wide", ("textboxes", 0, "width"), MAX_COORD + 1, False),
    ("bold as text", ("textboxes", 0, "bold"), "yes", False),
    ("an opaque underlay", ("underlays", 0, "opacity"), 1, True),
    ("an underlay opacity of 1.5", ("underlays", 0, "opacity"), 1.5, False),
    ("an underlay width of 0", ("underlays", 0, "width"), 0, False),
    ("an underlay just too wide", ("underlays", 0, "width"), MAX_COORD + 1, False),
    ("an underlay just too tall", ("underlays", 0, "height"), MAX_COORD + 1, False),
    ("an underlay without a picture", ("underlays", 0, "image_png_b64"), DELETE, False),
    ("a device that isn't an object", SWITCH, "core-sw", False),
]


@pytest.fixture(scope="module")
def base_doc(tmp_path_factory) -> dict:
    return exported(full_plan(), tmp_path_factory.mktemp("base"))


@pytest.mark.parametrize(("what", "path", "value", "accepted"), EDITS,
                         ids=[edit[0] for edit in EDITS])
def test_the_loader_opens_a_file_exactly_when_the_schema_accepts_it(
        base_doc, tmp_path, what, path, value, accepted):
    doc = edited(base_doc, path, value)
    loaded = opens(doc, tmp_path)
    assert loaded is accepted, f"the loader {'opens' if loaded else 'refuses'} {what}"
    errors = validate(doc, SCHEMA)
    assert (errors == []) is accepted, errors


# Files the loader opens and the schema refuses: (what, path, new value,
# where in the schema the description says so, the words it uses).
LOOSER_LOADER = [
    ("a config format that isn't text", (*SWITCH, "configs", 0, "config_format"), 5,
     ("$defs", "config", "properties", "config_format"), "isn't a string"),
]


@pytest.mark.parametrize(("what", "path", "value", "where", "words"), LOOSER_LOADER,
                         ids=[case[0] for case in LOOSER_LOADER])
def test_where_the_loader_is_looser_the_schema_says_so(
        base_doc, tmp_path, what, path, value, where, words):
    doc = edited(base_doc, path, value)
    assert opens(doc, tmp_path), what
    assert validate(doc, SCHEMA) != []
    described = SCHEMA
    for step in where:
        described = described[step]
    assert words in described["description"]


def test_a_config_format_that_isnt_text_opens_as_plain_text(base_doc, tmp_path):
    path = tmp_path / "plan.netplan"
    path.write_text(json.dumps(edited(base_doc, (*SWITCH, "configs", 0, "config_format"),
                                      ["ios"])), encoding="utf-8")
    assert load_project(path).devices[0].configs[0].config_format is ConfigFormat.PLAIN_TEXT


def test_a_whole_number_written_as_a_float_loads_as_an_int(base_doc, tmp_path):
    doc = edited(base_doc, (*SWITCH, "native_vlan"), 10.0)
    doc = edited(doc, (*PORT, "trunk_vlans"), [10.0, 20])
    doc = edited(doc, (*BLADE, "components", 0, "quantity"), 2.0)
    path = tmp_path / "plan.netplan"
    path.write_text(json.dumps(doc), encoding="utf-8")
    plan = load_project(path)
    switch, blade = plan.devices[0], plan.devices[2]
    assert type(switch.native_vlan) is int and switch.native_vlan == 10
    assert [type(v) for v in switch.interfaces[0].trunk_vlans] == [int, int]
    assert type(blade.components[0].quantity) is int


# ------------------------------------------------ the file as a whole
def test_a_file_starting_with_a_byte_order_mark_opens(base_doc, tmp_path):
    path = tmp_path / "bom.netplan"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(base_doc).encode("utf-8"))
    assert load_project(path).name == base_doc["name"]


@pytest.mark.parametrize("text", [
    '{"format": "netplan", "name": "a", "name": "b"}',
    '{"format": "netplan", "name": "a", "sites": [{"name": "x", "name": "y"}]}',
])
def test_a_repeated_key_is_refused_naming_it(tmp_path, text):
    path = tmp_path / "twice.netplan"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ProjectFileError, match="repeats the key 'name'"):
        load_project(path)


# Files the loader refuses that the schema accepts, because no JSON
# Schema keyword can say why: (what, the file's text from the base plan,
# the words the schema's description uses for the rule, whether Python
# can parse the text to validate it).
def _with(base: dict, path: tuple, value: Any) -> str:
    return json.dumps(edited(base, path, value))


def _with_number(base: dict, path: tuple, digits: str) -> str:
    return json.dumps(edited(base, path, "NUMBER")).replace('"NUMBER"', digits)


LONG = "1" * 4301  # one digit past Python's limit for reading an int
CANT_EXPRESS = [
    ("a lone surrogate in a name", lambda doc: _with(doc, (*SWITCH, "name"), "a\ud800"),
     "valid Unicode text", True),
    ("a lone surrogate in a key", lambda doc: _with(doc, ("x\udfff",), 1),
     "valid Unicode text", True),
    ("a lone surrogate in a list in an open field",
     lambda doc: _with(doc, (*PORT, "type_label_override"), [["\udc00"]]),
     "valid Unicode text", True),
    ("a lone surrogate in a port id list",
     lambda doc: _with(doc, (*BLADE, "components", 2, "interface_ids"), ["\ud800"]),
     "valid Unicode text", True),
    ("a 4301-digit number in an open field",
     lambda doc: _with_number(doc, ("generator",), LONG), "4300 digits", False),
    ("a 4301-digit number in a legacy field",
     lambda doc: _with_number(doc, (*PORT, "type_label_override"), LONG), "4300 digits",
     False),
    ("a link to a device that isn't there",
     lambda doc: _with(doc, ("links", 0, "a_device_id"), "missing"), "name a device", True),
    ("a repeated key",
     lambda doc: json.dumps(doc)[:-1] + ', "name": "again"}', "repeats a key", True),
]


@pytest.mark.parametrize(("what", "text_of", "words", "parses"), CANT_EXPRESS,
                         ids=[case[0] for case in CANT_EXPRESS])
def test_the_rules_a_schema_cant_express_are_described_and_enforced(
        base_doc, tmp_path, what, text_of, words, parses):
    text = text_of(base_doc)
    path = tmp_path / "plan.netplan"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ProjectFileError):
        load_project(path)
    assert words in SCHEMA["description"]
    if parses:  # the schema itself has nothing against the file
        assert validate(json.loads(text), SCHEMA) == [], what


@pytest.mark.parametrize("path", [("generator",), (*PORT, "type_label_override")])
def test_a_long_number_in_an_open_field_passes_the_schema(base_doc, path):
    assert validate(edited(base_doc, path, 10 ** 4400), SCHEMA) == []


def test_a_lone_surrogate_is_refused_naming_where(tmp_path, base_doc):
    path = tmp_path / "plan.netplan"
    path.write_text(_with(base_doc, ("x" * 300,), "a\ud800"), encoding="utf-8")
    with pytest.raises(ProjectFileError, match=r"under the key 'xxx.*valid Unicode text") as caught:
        load_project(path)
    assert "x" * 300 not in str(caught.value)  # quoted short


def test_a_stored_payload_with_a_lone_surrogate_is_refused():
    """The same check applies to plans read back from the database."""
    with pytest.raises(ValueError, match="device field 'name' is not valid Unicode text"):
        repository._device_from_dict({"name": "a\ud800", "device_type": "router"})


def test_the_package_ships_the_schema():
    """pyproject's package data is what puts the schema in the wheel."""
    pyproject = tomllib.loads(
        (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["tool"]["setuptools"]["package-data"]["netplanner.schemas"] == ["*.json"]
    assert files("netplanner.schemas").joinpath("__init__.py").is_file()


def test_a_long_repeated_key_is_quoted_short(tmp_path):
    key = "k" * 500
    path = tmp_path / "twice.netplan"
    path.write_text(f'{{"{key}": 1, "{key}": 2}}', encoding="utf-8")
    with pytest.raises(ProjectFileError) as caught:
        load_project(path)
    assert "repeats the key 'kkk" in str(caught.value)
    assert key not in str(caught.value)


def test_a_legacy_port_validates_and_opens(base_doc, tmp_path):
    """Ports written before the rate became its own field carried a media
    class and an override instead; both are still read."""
    doc = copy.deepcopy(base_doc)
    port = doc["devices"][0]["interfaces"][1]
    for name in ("max_speed_mbps", "vlan_mode", "access_vlan", "mac_address"):
        del port[name]
    port.update(interface_type="10g", speed_mbps_override=None, type_label_override="SFP+")
    assert validate(doc, SCHEMA) == []
    path = tmp_path / "old.netplan"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert load_project(path).devices[0].interfaces[1].max_speed_mbps == 10_000


def test_a_negative_legacy_speed_is_refused_by_both(base_doc, tmp_path):
    doc = edited(base_doc, (*CONSOLE, "max_speed_mbps"), DELETE)
    doc = edited(doc, (*CONSOLE, "speed_mbps_override"), -1)
    assert validate(doc, SCHEMA) == [
        "$.devices[0].interfaces[1].speed_mbps_override: -1 is below the minimum 0"]
    assert not opens(doc, tmp_path)


# ------------------------------------------------------------- the validator
NUMBERS = {
    "type": "object",
    "required": ["n"],
    "properties": {
        "n": {"type": "integer", "minimum": 1, "maximum": 9},
        "kind": {"$ref": "#/$defs/kind"},
        "tag": {"type": "string", "pattern": "^[a-z]+$"},
        "either": {"anyOf": [{"type": "null"}, {"const": 5}]},
        "list": {"type": "array", "items": {"type": "boolean"}},
    },
    "additionalProperties": False,
    "$defs": {"kind": {"enum": ["a", "b"]}},
}


@pytest.mark.parametrize(("instance", "expected"), [
    ({"n": 3, "kind": "a", "tag": "ok", "either": None, "list": [True]}, []),
    ({"n": 3.0}, []),  # a whole number, whichever way it is written
    ({}, ["$: required property 'n' is missing"]),
    ({"n": "3"}, ["$.n: '3' is not of type integer"]),
    ({"n": True}, ["$.n: True is not of type integer"]),
    ({"n": 3.5}, ["$.n: 3.5 is not of type integer"]),
    ({"n": float("nan")}, ["$.n: nan is not of type integer"]),
    ({"n": 10}, ["$.n: 10 is above the maximum 9"]),
    ({"n": 0}, ["$.n: 0 is below the minimum 1"]),
    ({"n": 3, "kind": "c"}, ["$.kind: 'c' is not one of ['a', 'b']"]),
    ({"n": 3, "tag": "ok\n"}, ["$.tag: 'ok\\n' does not match '^[a-z]+$'"]),
    ({"n": 3, "list": [True, 1]}, ["$.list[1]: 1 is not of type boolean"]),
    ({"n": 3, "other": 1}, ["$: property 'other' is not allowed"]),
    ({"n": 3, "either": 4}, ["$.either: 4 matches none of anyOf",
                             "$.either: 4 is not of type null",
                             "$.either: 4 is not 5"]),
])
def test_the_validator_names_each_error_by_its_path(instance, expected):
    assert validate(instance, NUMBERS) == expected


def test_the_validator_reports_a_deep_error_in_a_plan_by_its_path(base_doc):
    doc = edited(base_doc, (*PORT, "trunk_vlans"), [10, 4095])
    assert validate(doc, SCHEMA) == [
        "$.devices[0].interfaces[0].trunk_vlans[1]: 4095 is above the maximum 4094"]


@pytest.mark.parametrize(("value", "const", "same"), [
    (1.0, 1, True),
    (True, 1, False),
    (1, True, False),
    (True, True, True),
    ([1, [True]], [1.0, [True]], True),
    ([1, [True]], [1, [1]], False),
    ({"a": [False]}, {"a": [0]}, False),
    ({"a": {"b": None}}, {"a": {"b": None}}, True),
    ({"a": 1}, {"a": 1, "b": 2}, False),
    ([1, 2], [1], False),
    ("1", 1, False),
    (None, False, False),
])
def test_const_and_enum_compare_with_json_equality_at_any_depth(value, const, same):
    assert (validate(value, {"const": const}) == []) is same
    assert (validate(value, {"enum": [const]}) == []) is same


def test_lengths_count_code_points():
    schema = {"minLength": 2, "maxLength": 3}
    assert validate("ab", schema) == []
    assert validate("\U0001f600\U0001f600", schema) == []  # two, not four
    assert validate("a", schema) == ["$: 'a' is shorter than 2"]
    assert validate("abcd", schema) == ["$: 'abcd' is longer than 3"]
    assert validate(5, schema) == []


def test_keywords_for_one_type_ignore_values_of_another():
    schema = {"pattern": "x", "minimum": 5, "items": False, "required": ["a"]}
    assert validate(None, schema) == []
    assert validate([1], {"items": False}) == ["$[0]: no value is allowed here"]
    assert validate({"a": 1}, {"additionalProperties": {"type": "string"}}) == [
        "$.a: 1 is not of type string"]


@pytest.mark.parametrize(("pattern", "matches", "misses"), [
    ("^#[0-9a-fA-F]{6}$", ["#00ff00", "#ABCDEF"], ["#00ff0", "#00ff00\n", " #00ff00"]),
    (NOT_BLANK_PATTERN, ["a", " a ", "\ufeff"], ["", " ", "\x1c\x85\v\u3000"]),
    ("a+b*c?d{2,}e{1,3}f{2}", ["addeff", "abcdddeeeff"], ["adeff"]),
    ("\\$\\.\\u0041[\\]\\-]", ["$.A]", "$.A-"], ["$xA]"]),
    ("[a-]", ["-"], ["b"]),
    ("[\\-a]", ["-", "a"], ["b"]),
    ("^a{2,2}$", ["aa"], ["aaa"]),
])
def test_patterns_are_read_as_ecma_262_reads_them(pattern, matches, misses):
    schema = {"type": "string", "pattern": pattern}
    for text in matches:
        assert validate(text, schema) == [], text
    for text in misses:
        assert validate(text, schema) != [], text


@pytest.mark.parametrize("pattern", [
    "a$b", "a^", "\\d", "\\w", "\\s", "\\S", "\\b", ".", "(a)", "a|b", "(?=a)", "(?<!a)",
    "a]", "a}", "*a", "a{x}", "\\u00g1", "\\", "[a", "[]", "[^]", "[[a]]", "[a&&b]",
    "[a--b]", "[\\d]", "\\-", "\\:", "\\#", "a{3,2}", "[z-a]", "\U0001f600",
    "[\U0001f600]", "\\ud800", "[\\udc00]",
])
def test_a_pattern_construct_the_validator_doesnt_translate_is_refused(pattern):
    with pytest.raises(SchemaError, match="pattern"):
        validate("a", {"pattern": pattern})


@pytest.mark.parametrize(("schema", "message"), [
    ({"minProperties": 1}, "unsupported keyword(s) minProperties"),
    ({"minLength": -1}, "minLength must be a whole number"),
    ({"maxLength": True}, "maxLength must be a whole number"),
    ({"$defs": {"x": {"oneOf": []}}}, "#/$defs/x: unsupported keyword(s) oneOf"),
    ({"$ref": "#/$defs/missing"}, "names no definition"),
    ({"$ref": "other.json#/x"}, "unsupported $ref"),
    ({"anyOf": [{"$ref": "#/definitions/x"}]}, "unsupported $ref"),
    ({"type": "float"}, "unknown type 'float'"),
    ({"enum": "a"}, "enum must be a list"),
    ({"required": "a"}, "required must be a list"),
    ({"minimum": "1"}, "minimum must be a number"),
    ({"pattern": 1}, "pattern must be a string"),
    ({"properties": []}, "properties must be an object"),
    ({"anyOf": []}, "anyOf must be a non-empty list"),
    ({"items": 1}, "must be an object or a boolean"),
    ([], "a schema must be an object"),
    ({"$ref": "#/$defs/a", "$defs": {"a": {"$ref": "#/$defs/a"}}}, "$ref cycle"),
    ({"$defs": {"a": {"anyOf": [{"type": "null"}, {"$ref": "#/$defs/b"}]},
                "b": {"$ref": "#/$defs/a"}}}, "$ref cycle"),
])
def test_the_validator_refuses_a_schema_it_cant_check(schema, message):
    with pytest.raises(SchemaError, match=re.escape(message)):
        validate({}, schema)


def test_a_ref_that_steps_into_the_instance_may_recur():
    """A tree: each level's children are checked one level down, so the
    recursion ends with the instance."""
    tree = {"$ref": "#/$defs/node", "$defs": {"node": {
        "type": "object", "properties": {"kids": {"type": "array",
                                                  "items": {"$ref": "#/$defs/node"}}}}}}
    assert validate({"kids": [{"kids": []}, {}]}, tree) == []
    assert validate({"kids": [{"kids": [1]}]}, tree) == [
        "$.kids[0].kids[0]: 1 is not of type object"]


def test_the_validator_checks_unreached_branches_too():
    """A bad keyword in a definition nothing refers to still fails."""
    with pytest.raises(SchemaError):
        validate(1, {"type": "integer", "$defs": {"unused": {"format": "ipv4"}}})


# --------------------------------------- what the user is told, word for word
def _raw(base: dict, path: tuple, value: Any) -> str:
    return json.dumps(edited(base, path, value))


# (what, the file's text from the base plan, the reason the message
# quotes). These are the loader's own checks, so the reason is quoted
# whole rather than cut short with the error's class in front.
MESSAGES = [
    ("a repeated key",
     lambda doc: json.dumps(doc)[:-1] + ', "name": "again"}',
     "a JSON object repeats the key 'name'"),
    ("text that isn't valid Unicode",
     lambda doc: _raw(doc, (*SWITCH, "name"), "a\ud800"),
     "a string under the key 'name' is not valid Unicode text: 'a\\ud800'"),
    ("a key that isn't valid Unicode",
     lambda doc: _raw(doc, ("x\udfff",), 1),
     "a JSON object key is not valid Unicode text: 'x\\udfff'"),
    ("devices that aren't a list",
     lambda doc: _raw(doc, ("devices",), {}),
     "plan field 'devices' is not a list: {}"),
    ("ports that aren't a list",
     lambda doc: _raw(doc, (*SWITCH, "interfaces"), {}),
     "device field 'interfaces' is not a list: {}"),
    ("a whole float out of range",
     lambda doc: _raw(doc, (*SWITCH, "native_vlan"), 4095.0),
     "device field 'native_vlan' is not a whole number from 1 to 4094: 4095.0"),
    ("a number with too many digits",
     lambda doc: _with_number(doc, ("generator",), LONG),
     "a number in the file has more than 4300 digits"),
    ("a fractional VLAN",
     lambda doc: _raw(doc, (*PORT, "trunk_vlans"), [10, 1.5]),
     "port field 'trunk_vlans' is not a whole number from 1 to 4094: 1.5"),
    ("a numeric legacy media class",
     lambda doc: _raw(doc, (*PORT, "interface_type"), 10),
     "port field 'interface_type' is not text: 10"),
    ("a legacy override as text",
     lambda doc: _raw(doc, (*PORT, "speed_mbps_override"), "fast"),
     "port field 'speed_mbps_override' is not a number from 0 to 1000000000: 'fast'"),
]


@pytest.mark.parametrize(("what", "text_of", "expected"), MESSAGES,
                         ids=[case[0] for case in MESSAGES])
def test_each_new_check_is_quoted_whole_to_the_user(base_doc, tmp_path, what, text_of,
                                                    expected):
    path = tmp_path / "plan.netplan"
    path.write_text(text_of(base_doc), encoding="utf-8")
    with pytest.raises(ProjectFileError) as caught:
        load_project(path)
    assert str(caught.value).endswith(f"(missing or malformed field: {expected})"), what
    assert caught.value.__cause__ is None and caught.value.__context__ is None


@pytest.mark.parametrize(("field", "value", "expected"), [
    ("name", "a\ud800", "device field 'name' is not valid Unicode text: 'a\\ud800'"),
    ("interfaces", {}, "device field 'interfaces' is not a list: {}"),
    ("native_vlan", 4095.0, "device field 'native_vlan' is not a whole number from 1 to 4094: "
                            "4095.0"),
])
def test_a_stored_plan_with_a_bad_field_is_quoted_whole(tmp_path, field, value, expected):
    """The same checks, and the same whole reason, for a plan read back
    from the database."""
    plan = full_plan()
    with repository.PlanRepository(db_path=tmp_path / "plans.db") as repo:
        repo.save(plan)
        with repo._session_factory() as session:
            row = session.get(DeviceRow, plan.devices[0].id)
            row.payload = {**row.payload, field: value}
            session.commit()
        with pytest.raises(PersistenceError) as caught:
            repo.load(plan.id)
    assert str(caught.value).endswith(f"(malformed or unknown field: {expected})")
    assert caught.value.__cause__ is None and caught.value.__context__ is None


@pytest.mark.parametrize("digits", ["1" * 4300, "-" + "1" * 4300])
def test_a_number_of_4300_digits_still_opens(base_doc, tmp_path, digits):
    path = tmp_path / "plan.netplan"
    path.write_text(_with_number(base_doc, ("generator",), digits), encoding="utf-8")
    load_project(path)


def test_a_long_number_is_not_quoted(base_doc, tmp_path):
    path = tmp_path / "plan.netplan"
    path.write_text(_with_number(base_doc, ("generator",), "9" * 5000), encoding="utf-8")
    with pytest.raises(ProjectFileError) as caught:
        load_project(path)
    assert "9" * 20 not in str(caught.value)


def test_a_bad_byte_after_a_byte_order_mark_is_placed_as_a_hex_editor_shows_it(tmp_path):
    raw = b"\xef\xbb\xbf" + b'{"format": "netplan", "name": "\xff"}'
    path = tmp_path / "plan.netplan"
    path.write_bytes(raw)
    with pytest.raises(ProjectFileError, match=f"byte 0xff at offset {raw.index(b'\xff')}"):
        load_project(path)


def _stored(tmp_path: Path) -> tuple[repository.PlanRepository, NetworkPlan]:
    plan = full_plan()
    repo = repository.PlanRepository(db_path=tmp_path / "plans.db")
    repo.save(plan)
    return repo, plan


def _tamper_device(device: dict) -> None:
    device["interfaces"][0]["transceiver"]["reach_m"]["om\ud800"] = 100


def _tamper_component(device: dict) -> None:
    device["components"] = [{"kind": "nic", "model": "x", "interface_ids": ["\udc00"]}]


# (what, which row, how to change its stored JSON). Each holds a lone
# surrogate somewhere a field check doesn't look.
STORED_TEXT = [
    ("a module reach key", "device 0", _tamper_device),
    ("a component port id", "device 2", _tamper_component),
    ("the device order", "meta", lambda meta: meta.update(device_order=["\ud800"])),
    ("the link order", "meta", lambda meta: meta.update(link_order=["\ud800"])),
    ("a VLAN name", "meta", lambda meta: meta["vlans"][0].update(name="\ud800")),
    ("a link label", "link", lambda link: link.update(label="\ud800")),
]


@pytest.mark.parametrize(("what", "which", "change"), STORED_TEXT,
                         ids=[case[0] for case in STORED_TEXT])
def test_the_database_refuses_text_a_file_would_refuse(tmp_path, what, which, change):
    """What the database loads must export to a file that opens again, so
    it refuses invalid Unicode text wherever a file would."""
    repo, plan = _stored(tmp_path)
    with repo, repo._session_factory() as session:
        if which == "meta":
            row = session.get(PlanRow, plan.id)
            data = copy.deepcopy(row.meta)
            change(data)
            row.meta = data
        else:
            entity = (plan.links[0] if which == "link"
                      else plan.devices[int(which.split()[1])])
            row = session.get(LinkRow if which == "link" else DeviceRow, entity.id)
            data = copy.deepcopy(row.payload)
            change(data)
            row.payload = data
        session.commit()
        with pytest.raises(PersistenceError, match="is not valid Unicode text") as caught:
            repo.load(plan.id)
    assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_what_the_database_loads_exports_to_a_file_that_opens(tmp_path):
    repo, plan = _stored(tmp_path)
    with repo:
        loaded = repo.load(plan.id)
    path = tmp_path / "plan.netplan"
    save_project(loaded, path)
    assert load_project(path).id == plan.id


@pytest.mark.parametrize(("meta", "kind"), [([1], "list"), ("x", "str"), (5, "int")])
def test_stored_meta_that_isnt_an_object_is_reported(tmp_path, meta, kind):
    repo, plan = _stored(tmp_path)
    with repo, repo._session_factory() as session:
        session.get(PlanRow, plan.id).meta = meta
        session.commit()
        with pytest.raises(PersistenceError) as caught:
            repo.load(plan.id)
    assert str(caught.value).endswith(
        f"(malformed or unknown field: a stored plan's meta is a {kind}, not an object)")
    assert caught.value.__cause__ is None and caught.value.__context__ is None
