"""The published .netplan JSON Schema (ROADMAP 1.2) matches the code.

netplanner/schemas/netplan-v1.schema.json is what other tools read and
write plans by, so it has to describe the files this app writes and the
files it will open, no more and no less. Three kinds of check here:

- Every plan the app writes validates: a plan with every kind of
  object, the maximal rendering plan, an empty one, Hypothesis's
  round-trip plans, and any .netplan fixture kept in tests/.
- The schema follows the code: its enums are the code's enums, each
  object's properties are its dataclass's fields, and the envelope's
  are the keys save_project writes. Adding a field or an enum value
  without updating the schema fails here.
- The schema agrees with the loader: for a table of edited files,
  load_project refuses a file exactly when the schema does.

The validator, tests/schema_check.py, is tested at the end.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import re
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings

from netplanner.domain.catalog.optics import transceivers_for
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
from netplanner.errors import ProjectFileError
from netplanner.persistence.project_file import FORMAT_VERSION, load_project, save_project
from tests.schema_check import SUPPORTED, SchemaError, check_schema, validate
from tests.test_coverage_export import maximal_plan
from tests.test_round_trip import _tiny_png, plans

TESTS = Path(__file__).resolve().parent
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


# ------------------------------------------------------------- the file
def test_the_schema_file_is_draft_2020_12_with_a_stable_id():
    assert SCHEMA["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert SCHEMA["$id"] == (
        "https://github.com/christopherwc/netplanner/schemas/netplan-v1.schema.json")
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


def test_every_netplan_fixture_in_the_tests_validates():
    for path in sorted(TESTS.rglob("*.netplan")):
        assert validate(json.loads(path.read_text(encoding="utf-8")), SCHEMA) == [], path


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
PORT = (*SWITCH, "interfaces", 0)

# (what, path, new value, whether the loader opens it)
EDITS = [
    ("an unknown key on the plan", ("generator",), "other tool", True),
    ("no version", ("version",), DELETE, True),
    ("no plan id", ("id",), DELETE, True),
    ("a null plan id", ("id",), None, True),
    ("a blank plan id", ("id",), "  ", False),
    ("no name", ("name",), DELETE, False),
    ("a wrong format", ("format",), "other", False),
    ("no text boxes", ("textboxes",), DELETE, True),
    ("a device without an id", (*FRAME, "id"), DELETE, True),
    ("a device without a status", (*SWITCH, "status"), DELETE, True),
    ("an unknown status", (*SWITCH, "status"), "retired", False),
    ("a device without a type", (*SWITCH, "device_type"), DELETE, False),
    ("an unknown device type", (*SWITCH, "device_type"), "toaster", False),
    ("an unknown key on a device", (*SWITCH, "colour"), "red", False),
    ("a coordinate as text", (*SWITCH, "x"), "10", False),
    ("a coordinate as true", (*SWITCH, "y"), True, False),
    ("a coordinate out of reach", (*SWITCH, "x"), 1e8, False),
    ("a NaN coordinate", (*SWITCH, "x"), float("nan"), False),
    ("an infinite coordinate", (*SWITCH, "y"), float("inf"), False),
    ("a huge integer coordinate", (*SWITCH, "x"), 10**400, False),
    ("native VLAN 4095", (*SWITCH, "native_vlan"), 4095, False),
    ("native VLAN 0", (*SWITCH, "native_vlan"), 0, False),
    ("native VLAN 1.0", (*SWITCH, "native_vlan"), 1.0, False),
    ("a null site", (*SWITCH, "site_id"), None, True),
    ("a numeric loopback", (*SWITCH, "loopback_ip"), 5, False),
    ("no configs", (*SWITCH, "configs"), DELETE, True),
    ("access VLAN 1.0", (*PORT, "access_vlan"), 1.0, False),
    ("a trunk VLAN 4095", (*PORT, "trunk_vlans"), [10, 4095], False),
    ("a repeated trunk VLAN", (*PORT, "trunk_vlans"), [10, 10], True),
    ("an unknown VLAN mode", (*PORT, "vlan_mode"), "hybrid", False),
    ("a port without a VLAN mode", (*PORT, "vlan_mode"), DELETE, True),
    ("a fractional port speed", (*PORT, "max_speed_mbps"), 2.5, True),
    ("a negative port speed", (*PORT, "max_speed_mbps"), -1, False),
    ("a null MAC", (*PORT, "mac_address"), None, True),
    ("terminal as 1", (*PORT, "terminal"), 1, False),
    ("an unknown key on a port", (*PORT, "speed"), 1000, False),
    ("a null module", (*PORT, "transceiver"), None, True),
    ("a module as text", (*PORT, "transceiver"), "SFP-10G-SR", False),
    ("a module without a model", (*PORT, "transceiver", "model"), DELETE, False),
    ("a module rate of 1.0", (*PORT, "transceiver", "rate_mbps"), 1.0, False),
    ("a module reach as text", (*PORT, "transceiver", "reach_m"), {"om4": "400"}, False),
    ("a module with an id", (*PORT, "transceiver", "id"), "x", False),
    ("a config format from a newer build",
     (*SWITCH, "configs", 0, "config_format"), "junos", True),
    ("a config without a format", (*SWITCH, "configs", 0, "config_format"), DELETE, True),
    ("a config without a filename", (*SWITCH, "configs", 0, "filename"), DELETE, False),
    ("a config path", (*SWITCH, "configs", 0, "source_path"), "core.cfg", True),
    ("a component quantity of 0", (*BLADE, "components", 0, "quantity"), 0, False),
    ("component cores as text", (*BLADE, "components", 0, "cores"), "32", False),
    ("an unknown component kind", (*BLADE, "components", 0, "kind"), "fan", True),
    ("component port ids as text",
     (*BLADE, "components", 2, "interface_ids"), "eth0", False),
    ("a link without a type", ("links", 0, "link_type"), DELETE, True),
    ("an unknown link type", ("links", 0, "link_type"), "carrier pigeon", False),
    ("a link without an A end", ("links", 0, "a_device_id"), DELETE, False),
    ("a negative cable length", ("links", 0, "length_m"), -1, False),
    ("a link without auto speed", ("links", 0, "bandwidth_auto"), DELETE, True),
    ("a site color by name", ("sites", 0, "color"), "red", False),
    ("a site color with a newline", ("sites", 0, "color"), "#00838f\n", False),
    ("a site color in capitals", ("sites", 0, "color"), "#00838F", True),
    ("a negative site width", ("sites", 0, "width"), -1, False),
    ("an empty site", ("sites", 0), {}, True),
    ("VLAN 4095", ("vlans", 0, "vlan_id"), 4095, False),
    ("a VLAN without a name", ("vlans", 0, "name"), DELETE, False),
    ("a subnet without a CIDR", ("subnets", 0, "cidr"), DELETE, False),
    ("a subnet VLAN number", ("subnets", 0, "vlan_id"), 10, False),
    ("a font size of 0", ("textboxes", 0, "font_size"), 0, False),
    ("bold as text", ("textboxes", 0, "bold"), "yes", False),
    ("an underlay opacity of 1.5", ("underlays", 0, "opacity"), 1.5, False),
    ("an underlay width of 0", ("underlays", 0, "width"), 0, False),
    ("an underlay without a picture", ("underlays", 0, "image_png_b64"), DELETE, False),
    ("a device that isn't an object", SWITCH, "core-sw", False),
]


@pytest.fixture(scope="module")
def base_doc(tmp_path_factory) -> dict:
    return exported(full_plan(), tmp_path_factory.mktemp("base"))


@pytest.mark.parametrize(("what", "path", "value", "opens"), EDITS,
                         ids=[edit[0] for edit in EDITS])
def test_the_loader_refuses_a_file_exactly_when_the_schema_does(
        base_doc, tmp_path, what, path, value, opens):
    doc = edited(base_doc, path, value)
    file = tmp_path / "edited.netplan"
    file.write_text(json.dumps(doc), encoding="utf-8")
    try:
        load_project(file)
        loaded = True
    except ProjectFileError:
        loaded = False
    assert loaded is opens, f"the loader {'opens' if loaded else 'refuses'} {what}"
    errors = validate(doc, SCHEMA)
    assert (errors == []) is opens, errors


def test_a_port_from_an_older_build_validates_and_opens(base_doc, tmp_path):
    """Ports written before the rate became its own field carried a media
    class and an override instead; both are still read."""
    doc = copy.deepcopy(base_doc)
    port = doc["devices"][0]["interfaces"][1]
    for name in ("max_speed_mbps", "vlan_mode", "access_vlan", "mac_address"):
        del port[name]
    port.update(interface_type="10g", speed_mbps_override=None, type_label_override="SFP+")
    assert validate(doc, SCHEMA) == []
    file = tmp_path / "old.netplan"
    file.write_text(json.dumps(doc), encoding="utf-8")
    assert load_project(file).devices[0].interfaces[1].max_speed_mbps == 10_000


def test_a_negative_legacy_speed_is_refused_by_both(base_doc, tmp_path):
    doc = copy.deepcopy(base_doc)
    port = doc["devices"][0]["interfaces"][1]
    del port["max_speed_mbps"]
    port["speed_mbps_override"] = -1
    assert validate(doc, SCHEMA) == [
        "$.devices[0].interfaces[1].speed_mbps_override: -1 is below the minimum 0"]
    file = tmp_path / "old.netplan"
    file.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ProjectFileError):
        load_project(file)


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
    ({}, ["$: required property 'n' is missing"]),
    ({"n": "3"}, ["$.n: '3' is not of type integer"]),
    ({"n": True}, ["$.n: True is not of type integer"]),
    ({"n": 3.0}, ["$.n: 3.0 is not of type integer"]),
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


def test_json_equality_tells_true_from_1_but_not_1_from_1_0():
    assert validate(1.0, {"const": 1}) == []
    assert validate(True, {"const": 1}) == ["$: True is not 1"]
    assert validate(1, {"enum": [True]}) == ["$: 1 is not one of [True]"]
    assert validate(True, {"enum": [True]}) == []


def test_keywords_for_one_type_ignore_values_of_another():
    schema = {"pattern": "x", "minimum": 5, "items": False, "required": ["a"]}
    assert validate(None, schema) == []
    assert validate([1], {"items": False}) == ["$[0]: no value is allowed here"]
    assert validate({"a": 1}, {"additionalProperties": {"type": "string"}}) == [
        "$.a: 1 is not of type string"]


@pytest.mark.parametrize(("schema", "message"), [
    ({"minLength": 1}, "unsupported keyword(s) minLength"),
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
])
def test_the_validator_refuses_a_schema_it_cant_check(schema, message):
    with pytest.raises(SchemaError, match=re.escape(message)):
        validate({}, schema)


def test_the_validator_checks_unreached_branches_too():
    """A bad keyword in a definition nothing refers to still fails."""
    with pytest.raises(SchemaError):
        validate(1, {"type": "integer", "$defs": {"unused": {"format": "ipv4"}}})
