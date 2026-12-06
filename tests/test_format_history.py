"""Every on-disk format NetPlanner has written still opens (ROADMAP 1.2).

tests/fixtures/history holds a .netplan file for each shape the file
format has had, and a plans.db sample for each database schema, each
written by the build of its day and kept forever. README.md there lists
them. The tests here:

- open each .netplan fixture and check what comes back: names, ports,
  rates, VLANs, a link's ends, and the defaults filled in for fields
  the file predates; then save it and check it reads back the same and
  carries the current FORMAT_VERSION;
- open each plans.db sample, always a copy, through the repository:
  list the plans, load them, add any column the file predates, and
  save into it;
- fail when FORMAT_VERSION moves, or what save_project writes changes
  (the newest fixture must save back byte for byte), or a column or
  table is added, without a fixture for it: each _ADDED_COLUMNS entry
  is mapped to the sample from just before it (SAMPLE_BEFORE_COLUMN);
- check every fixture against MANIFEST.sha256, so none is edited or
  deleted, and the .db files against the script that made them.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from types import ModuleType

import pytest

from netplanner.domain.entities import (
    ConfigFormat,
    DeviceStatus,
    LinkType,
    Site,
    VlanMode,
)
from netplanner.domain.model import NetworkPlan
from netplanner.persistence.db import _ADDED_COLUMNS, Base
from netplanner.persistence.project_file import FORMAT_VERSION, load_project, save_project
from netplanner.persistence.repository import PlanRepository, StoredPlan
from tests.test_round_trip import exported, snapshot

HISTORY = Path(__file__).resolve().parent / "fixtures" / "history"
MANIFEST = HISTORY / "MANIFEST.sha256"
NETPLANS = sorted(HISTORY.glob("*.netplan"))
DBS = sorted(HISTORY.glob("*.db"))

BEFORE_SAVED_AT = "plans-2026-08-19-before-saved-at.db"
SAVED_AT = "plans-2026-12-05-saved-at.db"

NEVER_EDITED = (
    "Fixtures in tests/fixtures/history are never edited or deleted: each is "
    "the record of a format a past build wrote. Restore the committed file "
    "(git checkout -- tests/fixtures/history) and add a new fixture instead, "
    "with its digest in MANIFEST.sha256 and a line in README.md."
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def by_name(items) -> dict:
    return {item.name: item for item in items}


def ports(device) -> dict:
    return {port.name: port for port in device.interfaces}


# ------------------------------------------------------------- permanence
class ManifestError(ValueError):
    """MANIFEST.sha256 itself is malformed: not a fixture changing."""


# sha256sum's two forms: "<digest>  <name>" (text) and "<digest> *<name>" (binary).
_MANIFEST_LINE = re.compile(r"(?P<digest>[0-9a-f]{64}) [ *](?P<name>\S.*)")


def parse_manifest(text: str) -> dict[str, str]:
    """Fixture name to digest, from sha256sum output; blank lines skipped.

    Each name is a bare file name in tests/fixtures/history: a line with
    a directory in it, or that isn't a digest and a name, is refused.
    """
    entries: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        match = _MANIFEST_LINE.fullmatch(line)
        if match is None:
            raise ManifestError(f"MANIFEST.sha256 line {number} isn't a SHA-256 digest "
                                f"and a file name, as sha256sum writes: {line!r}")
        name = match["name"]
        if "/" in name or "\\" in name or name in (".", ".."):
            raise ManifestError(f"MANIFEST.sha256 line {number} names {name!r}: give the "
                                f"bare file name, run from tests/fixtures/history")
        if name in entries:
            raise ManifestError(f"MANIFEST.sha256 lists {name!r} twice (line {number})")
        entries[name] = match["digest"]
    return entries


def manifest() -> dict[str, str]:
    return parse_manifest(MANIFEST.read_text(encoding="utf-8"))


DIGEST = "0123456789abcdef" * 4


def test_the_manifest_reads_both_sha256sum_forms_and_skips_blank_lines():
    text = f"\n{DIGEST}  a.netplan\n  \n{DIGEST} *b.db\n"
    assert parse_manifest(text) == {"a.netplan": DIGEST, "b.db": DIGEST}


@pytest.mark.parametrize(("text", "says"), [
    (f"{DIGEST}  history/a.netplan", "bare file name"),
    (f"{DIGEST}  ..\\a.netplan", "bare file name"),
    (f"{DIGEST}  ..", "bare file name"),
    (f"{DIGEST[:-1]}  a.netplan", "isn't a SHA-256 digest"),
    (f"{DIGEST.upper()}  a.netplan", "isn't a SHA-256 digest"),
    (f"{DIGEST} a.netplan", "isn't a SHA-256 digest"),
    ("a.netplan", "isn't a SHA-256 digest"),
    (f"{DIGEST}  a.netplan\n{DIGEST}  a.netplan", "twice"),
])
def test_a_malformed_manifest_line_is_refused_as_such(text, says):
    with pytest.raises(ManifestError, match=says) as raised:
        parse_manifest(text)
    assert "never edited" not in str(raised.value)


def test_every_fixture_matches_its_committed_digest():
    listed = manifest()
    present = {path.name: digest(path) for path in (*NETPLANS, *DBS)}
    missing = sorted(set(listed) - set(present))
    changed = sorted(name for name in set(listed) & set(present)
                     if listed[name] != present[name])
    assert not missing, f"Deleted: {', '.join(missing)}. {NEVER_EDITED}"
    assert not changed, f"Changed: {', '.join(changed)}. {NEVER_EDITED}"


def test_every_fixture_is_listed_in_the_manifest():
    unlisted = sorted({path.name for path in (*NETPLANS, *DBS)} - set(manifest()))
    assert not unlisted, (
        f"Not in MANIFEST.sha256: {', '.join(unlisted)}. Add each new fixture's "
        f"digest (sha256sum <file> >> MANIFEST.sha256) and a line in README.md, "
        f"so it is kept as it is from now on.")


def test_the_readme_lists_every_fixture():
    readme = (HISTORY / "README.md").read_text(encoding="utf-8")
    unlisted = [path.name for path in (*NETPLANS, *DBS) if f"`{path.name}`" not in readme]
    assert not unlisted, f"README.md doesn't describe {', '.join(unlisted)}"


# ------------------------------------------------------------------ guards
def file_version(path: Path) -> int:
    """The format version a fixture says it is; none, as early files, is 1."""
    return json.loads(path.read_text(encoding="utf-8")).get("version", 1)


def test_every_format_version_has_a_fixture():
    have = {file_version(path) for path in NETPLANS}
    missing = [v for v in range(1, FORMAT_VERSION + 1) if v not in have]
    assert not missing, (
        f"FORMAT_VERSION is {FORMAT_VERSION}, but no .netplan fixture in "
        f"tests/fixtures/history is format version {missing}. Add one saved by the "
        f"build that writes it (see README.md); don't edit an older one.")


def test_a_file_with_no_version_is_kept():
    unversioned = [path for path in NETPLANS
                   if "version" not in json.loads(path.read_text(encoding="utf-8"))]
    assert [path.name for path in unversioned] == ["v1-unversioned.netplan"]


def columns(db: Path) -> dict[str, set[str]]:
    """Each table's columns in `db`, read without the app's code."""
    with closing(sqlite3.connect(db)) as con:
        tables = [name for (name,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {table: {row[1] for row in con.execute(
            "SELECT * FROM pragma_table_info(?)", (table,))} for table in tables}


@pytest.fixture
def copies(tmp_path) -> dict[str, Path]:
    """Every .db sample, copied: a sample is never opened in place."""
    before = {path.name: digest(path) for path in DBS}
    result = {}
    for path in DBS:
        result[path.name] = tmp_path / path.name
        shutil.copyfile(path, result[path.name])
    yield result
    assert {path.name: digest(path) for path in DBS} == before, NEVER_EDITED


# Each _ADDED_COLUMNS entry, and the sample made just before it: the
# schema with every earlier entry's column and without this one. A new
# entry needs a new sample, and a line here naming it.
SAMPLE_BEFORE_COLUMN = {
    ("plans", "saved_at"): BEFORE_SAVED_AT,
}


def check_samples_before_columns(added, samples: dict[str, Path]) -> None:
    """Fail unless each entry of `added` has its sample from just before it."""
    for index, (table, column, _) in enumerate(added):
        name = SAMPLE_BEFORE_COLUMN.get((table, column))
        assert name is not None and name in samples, (
            f"No plans.db sample from before {table}.{column}, which _ADDED_COLUMNS "
            f"adds. Add a sample from before this column: built with the DDL just "
            f"before it (make_db_samples.py, README.md), named in SAMPLE_BEFORE_COLUMN.")
        schema = columns(samples[name])
        assert column not in schema.get(table, set()), (
            f"{name} already has {table}.{column}, so it can't stand for the schema "
            f"before it")
        earlier = [(t, c) for t, c, _ in added[:index] if c not in schema.get(t, set())]
        assert not earlier, (
            f"{name}, the sample from before {table}.{column}, lacks earlier added "
            f"columns {earlier}: it must be the schema just before this one")


def test_every_added_column_has_a_sample_from_just_before_it(copies):
    check_samples_before_columns(_ADDED_COLUMNS, copies)


def test_a_new_added_column_without_a_sample_fails(copies):
    """The guard above can fail: one more column, and no sample for it."""
    added = (*_ADDED_COLUMNS, ("devices", "rack", "ALTER TABLE devices ADD COLUMN rack"))
    with pytest.raises(AssertionError, match=r"Add a sample from before this column"):
        check_samples_before_columns(added, copies)


def test_a_sample_has_every_current_table_and_column(copies):
    current = {table.name: {column.name for column in table.columns}
               for table in Base.metadata.sorted_tables}
    assert any(columns(copy) == current for copy in copies.values()), (
        f"No plans.db sample in tests/fixtures/history has the current schema "
        f"{current}. A table or column was added: add a sample built with the new "
        f"DDL (make_db_samples.py, README.md); don't change an older one.")


# --------------------------------------------------------- the .netplan files
def test_a_file_without_a_version_opens_as_version_1():
    plan = load_project(HISTORY / "v1-unversioned.netplan")
    assert plan.name == "Unversioned lab"
    assert [device.name for device in plan.devices] == ["lab-rtr", "lab-host"]
    assert [vlan.vlan_id for vlan in plan.vlans.values()] == [1]
    port = plan.devices[0].interfaces[0]
    assert (port.ip_address, port.max_speed_mbps) == ("203.0.113.1/24", 1000)
    (link,) = plan.links
    assert link.label == "lab" and link.bandwidth_auto is True


def test_the_scaffold_file_opens_with_every_later_field_defaulted():
    plan = load_project(HISTORY / "v1-2026-08-19-scaffold.netplan")
    assert plan.name == "Branch office"
    devices = by_name(plan.devices)
    assert list(devices) == ["branch-rtr", "branch-sw", "desk-01"]
    assert [len(d.interfaces) for d in plan.devices] == [2, 2, 1]
    for device in plan.devices:
        assert device.status is DeviceStatus.ACTIVE
        assert (device.configs, device.components, device.native_vlan) == ([], [], 1)
        assert (device.device_model, device.manufacturer, device.loopback_ip) == ("", "", None)
        for port in device.interfaces:
            # No media class, so the "1g" the class defaulted to.
            assert port.max_speed_mbps == 1000
            assert (port.vlan_mode, port.access_vlan, port.trunk_vlans) == (
                VlanMode.ACCESS, 1, [])
            assert port.mac_address == "00:00:00:00:00:00"
            assert (port.terminal, port.cage, port.transceiver) == (False, None, None)
    rtr = devices["branch-rtr"]
    assert ports(rtr)["ge-0/0/0"].ip_address == "192.0.2.1/24"
    uplink, desk = plan.links
    assert (uplink.a_interface_id, uplink.b_interface_id) == (
        ports(rtr)["ge-0/0/0"].id, ports(devices["branch-sw"])["gi1"].id)
    assert uplink.link_type is LinkType.ETHERNET
    # A recorded figure is kept as deliberate; no figure starts tracking.
    assert (uplink.bandwidth_mbps, uplink.bandwidth_auto) == (1000, False)
    assert (desk.bandwidth_mbps, desk.bandwidth_auto) == (None, True)
    assert (uplink.cable, uplink.length_m) == (None, None)
    (vlan,) = plan.vlans.values()
    assert (vlan.vlan_id, vlan.name) == (10, "Users")
    assert plan.subnets[ports(rtr)["ge-0/0/0"].subnet_id].vlan_id == vlan.id
    (site,) = plan.sites.values()
    # A site from before boxes had a place and a size gets the defaults.
    default = Site(name="")
    assert (site.name, site.notes) == ("Branch office", "Ground floor comms room")
    assert (site.x, site.y, site.width, site.height, site.color) == (
        default.x, default.y, default.width, default.height, default.color)
    assert devices["branch-sw"].site_id == site.id
    assert (plan.textboxes, plan.underlays) == ({}, {})


def test_the_media_class_file_keeps_each_ports_rate():
    plan = load_project(HISTORY / "v1-2026-08-26-media-class.netplan")
    devices = by_name(plan.devices)
    rates = {name: {port.name: port.max_speed_mbps for port in device.interfaces}
             for name, device in devices.items()}
    assert rates == {
        "edge-rtr": {"Te0/0/0": 10_000, "Serial0/1/0": 2},  # the override wins
        "core-sw": {"Te1/1/1": 10_000, "Gi1/0/1": 1000},
        "north-dish": {"eth0": 25_000, "radio0": None},  # a radio had no rate
    }
    sw = ports(devices["core-sw"])
    # The repeated VLAN an older build stored is dropped, order kept.
    assert (sw["Te1/1/1"].vlan_mode, sw["Te1/1/1"].trunk_vlans) == (VlanMode.TRUNK, [10, 20])
    assert (sw["Gi1/0/1"].vlan_mode, sw["Gi1/0/1"].access_vlan) == (VlanMode.ACCESS, 20)
    assert sw["Te1/1/1"].mac_address == "02:00:00:00:02:01"
    assert not hasattr(sw["Te1/1/1"], "type_label_override")
    assert [d.status for d in plan.devices] == [
        DeviceStatus.ACTIVE, DeviceStatus.PLANNED, DeviceStatus.BROKEN]
    assert devices["core-sw"].native_vlan == 10
    (config,) = devices["edge-rtr"].configs
    assert (config.filename, config.config_format) == ("edge-rtr.cfg", ConfigFormat.CISCO_IOS)
    assert config.source_path == "configs/edge-rtr.cfg"  # this era's export kept it
    assert sorted(v.vlan_id for v in plan.vlans.values()) == [10, 20]
    (box,) = plan.textboxes.values()
    assert (box.text, box.bold) == ("Phase 2: radio backhaul", True)
    core, radio = plan.links
    assert (core.link_type, core.bandwidth_mbps, core.bandwidth_auto) == (
        LinkType.FIBER, 10_000, False)
    assert radio.b_interface_id == ports(devices["north-dish"])["eth0"].id
    assert plan.underlays == {}


def test_a_stated_rate_beside_a_media_class_wins():
    plan = load_project(HISTORY / "v1-2026-08-27-rate-beside-class.netplan")
    fw, sw = plan.devices
    assert [(p.name, p.max_speed_mbps) for p in fw.interfaces] == [("x1", 2500), ("wlan0", None)]
    assert [(p.name, p.max_speed_mbps, p.access_vlan) for p in sw.interfaces] == [
        ("te1", 10_000, 99)]
    assert sw.native_vlan == 99
    (link,) = plan.links
    assert (link.a_interface_id, link.b_interface_id) == (fw.interfaces[0].id, sw.interfaces[0].id)


def test_the_stated_rate_file_opens_with_its_underlay():
    plan = load_project(HISTORY / "v1-2026-08-27-stated-rate.netplan")
    gw, ap = plan.devices
    assert [(p.name, p.max_speed_mbps) for p in gw.interfaces] == [
        ("ether1", 1000), ("sfp1", 10_000)]
    assert [(p.name, p.max_speed_mbps) for p in ap.interfaces] == [
        ("eth0", 2500), ("radio0", None)]
    assert ports(ap)["eth0"].trunk_vlans == [30, 40]
    assert ap.status is DeviceStatus.PLANNED
    (config,) = gw.configs
    # Exported without its local path, which reads back as "none".
    assert (config.config_format, config.source_path) == (ConfigFormat.MIKROTIK, "")
    (underlay,) = plan.underlays.values()
    assert (underlay.name, underlay.opacity, underlay.locked) == (
        "warehouse-floor.png", 0.35, True)
    (link,) = plan.links
    assert (link.bandwidth_mbps, link.bandwidth_auto, link.label) == (1000, True, "poe")
    assert (gw.manufacturer, gw.components, gw.enclosure_id) == ("", [], None)
    assert sorted(v.name for v in plan.vlans.values()) == ["Guest", "Staff"]


def test_the_hardware_and_optics_file_opens_with_everything_in_it():
    plan = load_project(HISTORY / "v1-2026-11-26-hardware-and-optics.netplan")
    devices = by_name(plan.devices)
    assert list(devices) == ["dc-core", "chassis-1", "blade-1", "cam-dock-1"]
    core = ports(devices["dc-core"])
    assert core["Serial0/0"].max_speed_mbps == 1.544
    assert core["Console"].terminal is True
    assert core["Ethernet1/1"].cage == "SFP+"
    assert core["Ethernet1/1"].transceiver.standard == "10GBASE-SR"
    assert core["Ethernet1/1"].transceiver.reach_m == {"om3": 300.0, "om4": 400.0}
    blade = devices["blade-1"]
    assert (blade.enclosure_id, blade.enclosure_bay) == (devices["chassis-1"].id, "Bay 1")
    assert [(c.kind, c.quantity) for c in blade.components] == [
        ("cpu", 2), ("drive", 1), ("nic", 1)]
    assert blade.components[2].interface_ids == [blade.interfaces[0].id]
    assert devices["cam-dock-1"].status is DeviceStatus.BROKEN
    assert ports(devices["cam-dock-1"])["eth0"].access_vlan == 200
    uplink, t1 = plan.links
    assert (uplink.link_type, uplink.cable, uplink.length_m) == (LinkType.FIBER, "om4", 30.0)
    assert (t1.link_type, t1.bandwidth_mbps) == (LinkType.SERIAL, 1.544)
    assert devices["dc-core"].configs[0].config_format is ConfigFormat.UBIQUITI
    assert len(plan.textboxes) == len(plan.underlays) == 1


@pytest.mark.parametrize("path", NETPLANS, ids=[path.name for path in NETPLANS])
def test_each_file_saves_as_the_current_version_and_reads_back_the_same(path, tmp_path):
    plan = load_project(path)
    saved = tmp_path / "saved.netplan"
    save_project(plan, saved)
    doc = json.loads(saved.read_text(encoding="utf-8"))
    assert doc["version"] == FORMAT_VERSION
    assert snapshot(load_project(saved)) == exported(snapshot(plan))


def newest_fixture() -> Path:
    """The .netplan fixture with the latest date in its name."""
    dated = [path for path in NETPLANS if re.match(r"v\d+-\d{4}-\d{2}-\d{2}-", path.name)]
    return max(dated, key=lambda path: (file_version(path), path.name.split("-", 1)[1]))


def test_todays_saver_writes_the_newest_fixture_byte_for_byte(tmp_path):
    """A change to what save_project writes needs a fixture of its own."""
    newest = newest_fixture()
    saved = tmp_path / newest.name
    save_project(load_project(newest), saved)
    assert saved.read_bytes() == newest.read_bytes(), (
        f"save_project no longer writes {newest.name} as it was saved: the saver's "
        f"output shape changed. Add a new fixture saved by this build (see "
        f"tests/fixtures/history/README.md), dated in its name so it becomes the "
        f"newest, rather than editing this one.")


# ------------------------------------------------------------ the plans.db
def test_a_database_from_before_saved_at_lists_and_loads_its_plans(copies, caplog):
    copy = copies[BEFORE_SAVED_AT]
    assert "saved_at" not in columns(copy)["plans"]
    with caplog.at_level(logging.INFO, logger="netplanner.persistence.db"), \
            PlanRepository(copy) as repository:
        assert sorted(repository.list_plans()) == [
            StoredPlan("11000000000000000000000000000001",
                       "Head office (stored 2026-08-19)", None),
            StoredPlan("14000000000000000000000000000001",
                       "Warehouse (stored 2026-10-28)", None),
        ]
        head = repository.load("11000000000000000000000000000001")
        warehouse = repository.load("14000000000000000000000000000001")
    assert "Adding column plans.saved_at to the database" in caplog.text
    assert "saved_at" in columns(copy)["plans"]

    assert [d.name for d in head.devices] == ["branch-rtr", "branch-sw", "desk-01"]
    rtr = head.devices[0]
    assert [(p.name, p.max_speed_mbps, p.vlan_mode) for p in rtr.interfaces] == [
        ("ge-0/0/0", 1000, VlanMode.ACCESS), ("ge-0/0/1", 1000, VlanMode.ACCESS)]
    assert rtr.status is DeviceStatus.ACTIVE
    assert head.links[0].a_interface_id == rtr.interfaces[0].id
    assert head.links[0].bandwidth_auto is False
    assert [v.vlan_id for v in head.vlans.values()] == [10]
    (site,) = head.sites.values()
    assert site.width == Site(name="").width
    assert (head.textboxes, head.underlays) == ({}, {})

    # No device_order: the rows' own order.
    assert [d.name for d in warehouse.devices] == ["wh-gw", "wh-ap-1"]
    (config,) = warehouse.devices[0].configs
    assert config.source_path == "configs/wh-gw.rsc"  # the database keeps it
    assert [(p.name, p.max_speed_mbps) for p in warehouse.devices[1].interfaces] == [
        ("eth0", 2500), ("radio0", None)]
    assert len(warehouse.underlays) == len(warehouse.textboxes) == 1


def test_opening_a_migrated_database_again_changes_nothing(copies, caplog):
    copy = copies[BEFORE_SAVED_AT]
    PlanRepository(copy).close()
    with closing(sqlite3.connect(copy)) as con:
        schema = con.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="netplanner.persistence.db"), \
            PlanRepository(copy) as repository:
        assert [stored.saved_at for stored in repository.list_plans()] == [None, None]
    assert "Adding column" not in caplog.text
    with closing(sqlite3.connect(copy)) as con:
        assert con.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall() == schema


def test_a_plan_saves_into_a_migrated_database(copies):
    copy = copies[BEFORE_SAVED_AT]
    head_id = "11000000000000000000000000000001"
    with PlanRepository(copy) as repository:
        plan = repository.load(head_id)
        plan.name = "Head office (saved again)"
        repository.save(plan)
        stored = {s.plan_id: s for s in repository.list_plans()}
        again = repository.load(head_id)
        fresh = NetworkPlan(name="New plan")
        repository.save(fresh)
        assert repository.load(fresh.id).name == "New plan"
    assert stored[head_id].name == "Head office (saved again)"
    assert stored[head_id].saved_at is not None
    assert stored["14000000000000000000000000000001"].saved_at is None
    assert snapshot(again) == snapshot(plan)


def test_a_database_with_saved_at_opens_unchanged(copies, caplog):
    copy = copies[SAVED_AT]
    with caplog.at_level(logging.INFO, logger="netplanner.persistence.db"), \
            PlanRepository(copy) as repository:
        assert sorted(repository.list_plans()) == [
            StoredPlan("15000000000000000000000000000001",
                       "Data room (stored 2026-12-05)", "2026-12-05T16:20:00+00:00"),
            StoredPlan("16000000000000000000000000000001",
                       "Rack row (stored 2026-12-05)", "2026-12-05T16:45:00+00:00"),
        ]
        room = repository.load("15000000000000000000000000000001")
        rack = repository.load("16000000000000000000000000000001")
        room.name = "Data room (saved again)"
        repository.save(room)
        assert repository.load(room.id).name == "Data room (saved again)"
    assert "Adding column" not in caplog.text
    core = ports(room.devices[0])
    assert (core["Serial0/0"].max_speed_mbps, room.links[1].bandwidth_mbps) == (1.544, 1.544)
    assert core["Ethernet1/1"].transceiver.form == "SFP+"
    assert room.devices[0].configs[0].source_path == "configs/dc-core.cfg"
    # Rows in the order first inserted; device_order is the stacking.
    assert [d.name for d in rack.devices] == ["rack-sw-3", "rack-sw-1", "rack-sw-2"]


# ------------------------------------------------- the script behind the .db
def builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_db_samples", HISTORY / "make_db_samples.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dump(db: Path) -> list[str]:
    with closing(sqlite3.connect(db)) as con:
        return list(con.iterdump())


def test_the_script_describes_each_committed_sample(copies, tmp_path):
    made = tmp_path / "made"
    made.mkdir()
    assert builder().main(["make_db_samples.py", str(made)]) == 0
    assert sorted(path.name for path in made.iterdir()) == sorted(copies)
    for name, copy in copies.items():
        assert dump(made / name) == dump(copy), f"{name} isn't what make_db_samples.py says"


def test_the_script_never_overwrites_a_sample(tmp_path):
    module = builder()
    target = tmp_path / BEFORE_SAVED_AT
    target.write_bytes(b"kept")
    with pytest.raises(FileExistsError, match="never rebuilt"):
        module.build(target, module.DDL_BEFORE_SAVED_AT, module.PLANS_BEFORE_SAVED_AT)
    assert target.read_bytes() == b"kept"


def test_the_script_needs_a_directory_and_refuses_the_fixtures_own(capsys):
    module = builder()
    digests = {path.name: digest(path) for path in DBS}
    assert module.main(["make_db_samples.py"]) == 2
    assert "usage" in capsys.readouterr().err
    assert module.main(["make_db_samples.py", str(HISTORY)]) == 2
    assert "never rebuilt" in capsys.readouterr().err
    assert {path.name: digest(path) for path in DBS} == digests


def test_a_failed_build_leaves_no_file(tmp_path):
    module = builder()
    target = tmp_path / "broken.db"
    with pytest.raises(sqlite3.OperationalError):
        module.build(target, ("CREATE TABLE plans (",), [])
    assert not target.exists()
