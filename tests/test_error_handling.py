"""Error-path coverage for the boundaries that touch the outside world.

Each test here drives a real failure rather than asserting on a mock:
an unwritable directory, a database row edited behind the app's back, a
file of bytes that are not UTF-8. The point is that every one of them
arrives as a NetPlannerError whose message names what was being done
and to what, because that message is all a user sees in the dialog.
"""

from __future__ import annotations

import contextlib
import json
import logging
import logging.handlers
import os
import sqlite3
import sys
import traceback
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netplanner.domain.entities import ConfigFile, Device, DeviceType, Interface, VlanMode
from netplanner.domain.model import NetworkPlan
from netplanner.errors import ConfigImportError, PersistenceError, ProjectFileError
from netplanner.persistence.checks import REASON_LIMIT, brief, failure_summary
from netplanner.persistence.db import (
    DeviceRow,
    PlanRow,
    default_db_path,
    describe_failure,
    make_session_factory,
)
from netplanner.persistence.project_file import load_project, save_project
from netplanner.persistence.repository import PlanRepository


@pytest.fixture(scope="module")
def app():
    """Keep one QApplication alive for the whole module.

    Widgets built without a live QApplication abort the process rather
    than raising, and a QApplication created by another module's fixture
    can be collected once that module finishes.
    """
    pytest.importorskip("PyQt6", reason="PyQt6 not installed")
    from PyQt6.QtWidgets import QApplication

    existing = QApplication.instance()
    yield existing or QApplication([])


def _plan_with_device() -> tuple[NetworkPlan, Device]:
    plan = NetworkPlan("error paths")
    device = Device(name="sw1", device_type=DeviceType.SWITCH)
    plan.add_device(device)
    return plan, device


# ----------------------------------------------------------- database setup
def test_data_directory_that_cannot_be_created(tmp_path, monkeypatch):
    """A read-only or occupied data path fails before any window exists."""
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("this is a file, so mkdir underneath it cannot work")
    monkeypatch.setenv("XDG_DATA_HOME", str(blocker))

    with pytest.raises(PersistenceError) as excinfo:
        default_db_path()
    assert "data directory" in str(excinfo.value)
    assert str(blocker) in str(excinfo.value)


def test_database_that_cannot_be_opened(tmp_path):
    """SQLite reports an unreachable file only when the schema is created."""
    unreachable = tmp_path / "missing-dir" / "plans.db"

    with pytest.raises(PersistenceError) as excinfo:
        make_session_factory(unreachable)
    assert str(unreachable) in str(excinfo.value)


# --------------------------------------------------------------- repository
def test_load_reports_a_payload_it_cannot_understand(tmp_path):
    """A plan written by a newer build must not surface as a bare ValueError.

    Simulated by editing the stored device type to something this
    version has no enum member for, which is exactly what a forward
    format change looks like from here.
    """
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, device = _plan_with_device()
    repo.save(plan)

    with repo._session_factory() as session:
        row = session.get(DeviceRow, device.id)
        payload = dict(row.payload)
        payload["device_type"] = "quantum-toaster"
        row.payload = payload
        session.commit()

    with pytest.raises(PersistenceError) as excinfo:
        repo.load(plan.id)
    message = str(excinfo.value)
    assert plan.id in message
    assert "cannot read" in message
    # Not chained: the log records a short reason instead (see
    # test_an_unreadable_plan_is_logged_short).
    assert excinfo.value.__cause__ is None


def test_load_tolerates_a_row_with_no_meta(tmp_path):
    """Rows predating the meta column store NULL, not an empty object."""
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, _ = _plan_with_device()
    repo.save(plan)

    with repo._session_factory() as session:
        row = session.get(PlanRow, plan.id)
        row.meta = None
        session.commit()

    loaded = repo.load(plan.id)
    assert len(loaded.devices) == 1
    assert loaded.sites == {}


def test_list_plans_wraps_database_failure(tmp_path):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    from sqlalchemy.exc import OperationalError

    def boom():
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    repo._session_factory = boom
    with pytest.raises(PersistenceError) as excinfo:
        repo.list_plans()
    assert "list stored plans" in str(excinfo.value)
    assert "SELECT" not in str(excinfo.value)


def test_delete_wraps_database_failure(tmp_path):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    from sqlalchemy.exc import OperationalError

    def boom():
        raise OperationalError("DELETE", {}, Exception("database is locked"))

    repo._session_factory = boom
    with pytest.raises(PersistenceError) as excinfo:
        repo.delete("some-id")
    assert "some-id" in str(excinfo.value)
    assert "DELETE" not in str(excinfo.value)
    assert "database is locked" in str(excinfo.value)


# Placed in the device's notes and in an attached config, then looked
# for in the error message and the log after a statement fails.
NOTES_MARKER = "MARKER-notes-7f3a"
CONFIG_MARKER = "MARKER-config-c91e"


def _plan_with_marked_device() -> NetworkPlan:
    plan = NetworkPlan("statement failures")
    device = Device(name="sw1", device_type=DeviceType.SWITCH, notes=NOTES_MARKER)
    device.configs.append(ConfigFile(filename="sw1.cfg", content=CONFIG_MARKER))
    plan.add_device(device)
    return plan


@pytest.mark.parametrize("statement", ["INSERT", "UPDATE"])
def test_a_failed_save_names_what_failed_without_the_statement(tmp_path, caplog, statement):
    """Error messages name what failed without the statement and its values.

    A trigger makes SQLite refuse the write, so the failure comes from
    a real statement carrying the device payload. UPDATE is the re-save
    of a plan already stored; INSERT its first save.
    """
    db_path = tmp_path / "plans.db"
    repo = PlanRepository(db_path=db_path)
    plan = _plan_with_marked_device()
    if statement == "UPDATE":
        repo.save(plan)
        plan.devices[0].name = "sw1-renamed"
    with repo._engine.begin() as conn:
        conn.exec_driver_sql(
            f"CREATE TRIGGER refuse BEFORE {statement} ON devices "
            "BEGIN SELECT RAISE(ABORT, 'writes refused'); END"
        )

    with (
        caplog.at_level(logging.DEBUG, logger="netplanner"),
        pytest.raises(PersistenceError) as excinfo,
    ):
        repo.save(plan)
    repo.close()

    message = str(excinfo.value)
    assert message.startswith("Could not save plan 'statement failures'")
    assert str(db_path) in message
    assert "IntegrityError: writes refused" in message
    for absent in (NOTES_MARKER, CONFIG_MARKER, statement, "[SQL"):
        assert absent not in message

    # The log keeps the class, the reason and the traceback with the
    # statement, but not the values bound to it.
    formatter = logging.Formatter()
    logged = "\n".join(formatter.format(r) for r in caplog.records)
    assert "Traceback" in logged
    assert "IntegrityError" in logged
    assert "writes refused" in logged
    assert NOTES_MARKER not in logged
    assert CONFIG_MARKER not in logged


def test_a_failed_read_names_the_reason_without_the_statement(tmp_path):
    """A query that fails reports the driver's reason, not the SQL."""
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    with repo._engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE links")
        conn.exec_driver_sql("DROP TABLE devices")
        conn.exec_driver_sql("DROP TABLE plans")

    for call, what in ((lambda: repo.list_plans(), "Could not list stored plans"),
                       (lambda: repo.stored_name("some-id"), "Could not read"),
                       (lambda: repo.load("some-id"), "Could not load plan id='some-id'"),
                       (lambda: repo.delete("some-id"), "Could not delete plan id='some-id'")):
        with pytest.raises(PersistenceError) as excinfo:
            call()
        message = str(excinfo.value)
        assert message.startswith(what)
        assert "OperationalError: no such table: plans" in message
        assert "SELECT" not in message
        assert "[SQL" not in message
    repo.close()


# ------------------------------------------------------------- project files
def test_saving_leaves_no_temporary_files_behind(tmp_path):
    plan, _ = _plan_with_device()
    path = tmp_path / "plan.netplan"
    save_project(plan, path)
    assert [p.name for p in tmp_path.iterdir()] == ["plan.netplan"]


def test_a_failed_save_does_not_destroy_the_previous_file(tmp_path):
    """The whole point of writing through a temporary file."""
    plan, _ = _plan_with_device()
    path = tmp_path / "plan.netplan"
    save_project(plan, path)
    original = path.read_text(encoding="utf-8")

    plan.name = "second attempt"
    with (
        patch("os.replace", side_effect=OSError("No space left on device")),
        pytest.raises(PersistenceError) as excinfo,
    ):
        save_project(plan, path)

    assert "No space left" in str(excinfo.value)
    assert path.read_text(encoding="utf-8") == original  # untouched
    assert [p.name for p in tmp_path.iterdir()] == ["plan.netplan"]  # temp cleaned up


def test_project_file_that_is_not_utf8(tmp_path):
    path = tmp_path / "binary.netplan"
    path.write_bytes(b'{"name": "ok\xe9"}')

    with pytest.raises(PersistenceError) as excinfo:
        load_project(path)
    # The byte itself and where it is: 0xe9 at offset 12.
    assert "not UTF-8 text (byte 0xe9 at offset 12)" in str(excinfo.value)


def test_project_file_holding_json_that_is_not_an_object(tmp_path):
    """Valid JSON, wrong shape: previously an AttributeError from .get()."""
    path = tmp_path / "list.netplan"
    path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")

    with pytest.raises(PersistenceError) as excinfo:
        load_project(path)
    assert "does not look like a NetPlanner plan" in str(excinfo.value)


def _server_file(tmp_path, component) -> Path:
    """A .netplan holding one server fitted with `component`."""
    plan = NetworkPlan("Hardware")
    plan.add_device(Device(name="srv1", device_type=DeviceType.SERVER))
    path = tmp_path / "server.netplan"
    save_project(plan, path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["devices"][0]["components"] = [component]
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


DRIVE = {"kind": "drive", "model": "NVMe SSD", "quantity": 4, "capacity_gb": 3840}


@pytest.mark.parametrize(("change", "field"), [
    ({"capacity_gb": "3840"}, "capacity_gb"),  # the crash this guards against
    ({"capacity_gb": -1}, "capacity_gb"),
    ({"capacity_gb": float("inf")}, "capacity_gb"),
    ({"capacity_gb": float("nan")}, "capacity_gb"),
    ({"capacity_gb": 10**400}, "capacity_gb"),  # too big to be a float at all
    ({"capacity_gb": 10**308}, "capacity_gb"),  # the card's totals would overflow
    ({"quantity": 0}, "quantity"),
    ({"quantity": 10**400}, "quantity"),
    ({"quantity": "4"}, "quantity"),
    ({"quantity": 2.5}, "quantity"),
    ({"quantity": True}, "quantity"),
    ({"quantity": None}, "quantity"),
    ({"cores": "32"}, "cores"),
    ({"slot": 3}, "slot"),
    ({"model": None}, "model"),
    ({"interface_ids": "eth0"}, "interface_ids"),
    ({"interface_ids": [1]}, "interface_ids"),
])
def test_a_component_with_a_wrong_field_is_reported_on_load(tmp_path, change, field):
    """Such a file used to load, then crash the Hardware tab when it opened."""
    with pytest.raises(PersistenceError) as excinfo:
        load_project(_server_file(tmp_path, {**DRIVE, **change}))
    assert "does not look like a NetPlanner plan" in str(excinfo.value)
    assert repr(field) in str(excinfo.value)


def test_a_component_that_is_not_an_object_is_reported_on_load(tmp_path):
    with pytest.raises(PersistenceError) as excinfo:
        load_project(_server_file(tmp_path, "NVMe SSD"))
    assert "not an object" in str(excinfo.value)


def test_well_formed_components_still_load(tmp_path):
    # Optional fields may be absent or null, and a whole-number size is fine.
    sparse = {"kind": "psu", "model": "800W PSU", "capacity_gb": None, "cores": None}
    assert load_project(_server_file(tmp_path, sparse)).devices[0].components[0].quantity == 1
    drive = load_project(_server_file(tmp_path, {**DRIVE, "capacity_gb": 960.5}))
    assert drive.devices[0].components[0].capacity_gb == 960.5
    # The largest values allowed still make a card summary, not an OverflowError.
    from netplanner.domain.entities import hardware_summary
    from netplanner.persistence.repository import _MAX_CAPACITY_GB, _MAX_COUNT
    biggest = {"quantity": _MAX_COUNT, "capacity_gb": _MAX_CAPACITY_GB}
    for kind in ("memory", "drive"):
        loaded = load_project(_server_file(tmp_path, {**DRIVE, **biggest, "kind": kind}))
        assert "TB" in hardware_summary(loaded.devices[0].components)


def test_the_database_refuses_a_malformed_component_too(tmp_path):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, device = _plan_with_device()
    repo.save(plan)
    with repo._session_factory() as session:
        row = session.get(DeviceRow, device.id)
        row.payload = {**row.payload, "components": [{**DRIVE, "capacity_gb": "3840"}]}
        session.commit()

    with pytest.raises(PersistenceError) as excinfo:
        repo.load(plan.id)
    assert "cannot read" in str(excinfo.value) and "'capacity_gb'" in str(excinfo.value)


def _annotated_file(tmp_path, key, change) -> Path:
    """A .netplan with one site, text box, underlay and device; `change`
    is merged into the first object under `key`."""
    from netplanner.domain.entities import Site, TextBox, Underlay

    plan = NetworkPlan("Annotated")
    plan.add_site(Site(name="Server Room"))
    plan.add_textbox(TextBox(text="DMZ"))
    plan.add_underlay(Underlay(image_png_b64="iVBORw0KGgo=", name="floor.png"))
    plan.add_device(Device(name="sw1", device_type=DeviceType.SWITCH))
    path = tmp_path / "annotated.netplan"
    save_project(plan, path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc[key][0] = {**doc[key][0], **change}
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


@pytest.mark.parametrize(("key", "change", "field"), [
    ("sites", {"x": "10"}, "x"),
    ("sites", {"width": -1}, "width"),
    ("sites", {"height": 10**400}, "height"),
    ("sites", {"color": "red"}, "color"),  # the PNG exporter reads #rrggbb only
    ("sites", {"color": None}, "color"),
    ("sites", {"name": 7}, "name"),
    ("textboxes", {"font_size": 0}, "font_size"),  # it divides the wrap width
    ("textboxes", {"font_size": "11"}, "font_size"),
    ("textboxes", {"y": float("nan")}, "y"),
    ("textboxes", {"bold": "yes"}, "bold"),
    ("textboxes", {"text": None}, "text"),
    ("underlays", {"opacity": 2}, "opacity"),
    ("underlays", {"locked": 1}, "locked"),
    ("underlays", {"width": 0}, "width"),  # resizing scales by the starting width
    ("underlays", {"image_png_b64": 12}, "image_png_b64"),
    ("devices", {"x": [1]}, "x"),
    ("devices", {"y": float("inf")}, "y"),
    ("devices", {"native_vlan": 5000}, "native_vlan"),
    ("devices", {"native_vlan": "10"}, "native_vlan"),
    ("devices", {"name": None}, "name"),
    ("devices", {"site_id": 3}, "site_id"),
])
def test_a_plan_object_with_a_wrong_field_is_reported_on_load(tmp_path, key, change, field):
    """Such a file used to load, then crash the canvas, a card or an export."""
    with pytest.raises(PersistenceError) as excinfo:
        load_project(_annotated_file(tmp_path, key, change))
    assert "does not look like a NetPlanner plan" in str(excinfo.value)
    assert repr(field) in str(excinfo.value)


@pytest.mark.parametrize("key", ["sites", "textboxes", "underlays", "devices"])
def test_a_plan_object_that_is_not_an_object_is_reported_on_load(tmp_path, key):
    path = _annotated_file(tmp_path, key, {})
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc[key][0] = "Server Room"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(PersistenceError) as excinfo:
        load_project(path)
    assert "not an object" in str(excinfo.value)


def test_well_formed_plan_objects_still_load(tmp_path):
    # Optional fields may be null, whole numbers are fine as coordinates,
    # and a device outside any site keeps site_id null.
    plan = load_project(_annotated_file(tmp_path, "devices", {"x": 120, "site_id": None}))
    assert plan.devices[0].x == 120 and plan.devices[0].site_id is None
    [site], [box], [underlay] = (list(d.values()) for d in (
        plan.sites, plan.textboxes, plan.underlays))
    assert site.color == "#1a73e8" and box.text == "DMZ" and underlay.name == "floor.png"


def test_a_damaged_underlay_picture_still_opens_the_plan(tmp_path):
    """The canvas draws a placeholder for it, so the user can delete it;
    refusing the plan would lock them out of everything else in it."""
    plan = load_project(_annotated_file(tmp_path, "underlays", {"image_png_b64": "!!!"}))
    assert [u.image_png_b64 for u in plan.underlays.values()] == ["!!!"]
    assert plan.devices[0].name == "sw1"


def test_the_database_refuses_a_malformed_site_too(tmp_path):
    from netplanner.domain.entities import Site

    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, _device = _plan_with_device()
    plan.add_site(Site(name="Server Room"))
    repo.save(plan)
    with repo._session_factory() as session:
        row = session.get(PlanRow, plan.id)
        row.meta = {**row.meta, "sites": [{**row.meta["sites"][0], "color": "red"}]}
        session.commit()

    with pytest.raises(PersistenceError) as excinfo:
        repo.load(plan.id)
    assert "cannot read" in str(excinfo.value) and "'color'" in str(excinfo.value)


def _networked_file(tmp_path, where, change) -> Path:
    """A .netplan with two cabled switches (one port fitted with a
    module, one with a config), a VLAN and a subnet. `where` picks the
    object `change` is merged into."""
    from netplanner.domain.entities import (
        ConfigFile,
        Interface,
        Link,
        Subnet,
        Transceiver,
        Vlan,
    )

    module = Transceiver(model="SFP-10G-SR", standard="10GBASE-SR", form="SFP+",
                         rate_mbps=10_000, media="mmf", reach_m={"om4": 400.0})
    a = Device(name="sw1", device_type=DeviceType.SWITCH, interfaces=[
        Interface(name="Te1/1", cage="SFP+", transceiver=module, trunk_vlans=[10, 20])])
    b = Device(name="sw2", device_type=DeviceType.SWITCH,
               interfaces=[Interface(name="Te1/1")],
               configs=[ConfigFile(filename="sw2.cfg", content="hostname sw2")])
    plan = NetworkPlan("Networked")
    plan.add_device(a)
    plan.add_device(b)
    plan.add_link(Link(a_device_id=a.id, b_device_id=b.id, a_interface_id=a.interfaces[0].id,
                       b_interface_id=b.interfaces[0].id, bandwidth_mbps=10_000))
    plan.add_vlan(Vlan(vlan_id=10, name="Users"))
    plan.add_subnet(Subnet(cidr="10.10.10.0/24", name="Users"))
    path = tmp_path / "networked.netplan"
    save_project(plan, path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    target = {
        "port": lambda: doc["devices"][0]["interfaces"][0],
        "module": lambda: doc["devices"][0]["interfaces"][0]["transceiver"],
        "config": lambda: doc["devices"][1]["configs"][0],
        "link": lambda: doc["links"][0],
        "VLAN": lambda: doc["vlans"][0],
        "subnet": lambda: doc["subnets"][0],
    }[where]()
    target.update(change)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


@pytest.mark.parametrize(("where", "change", "field"), [
    ("port", {"access_vlan": "10"}, "access_vlan"),  # the crash this guards against
    ("port", {"access_vlan": 0}, "access_vlan"),
    ("port", {"trunk_vlans": "10,20"}, "trunk_vlans"),
    ("port", {"trunk_vlans": [10, 5000]}, "trunk_vlans"),
    ("port", {"max_speed_mbps": "1000"}, "max_speed_mbps"),
    ("port", {"max_speed_mbps": 10**400}, "max_speed_mbps"),
    ("port", {"terminal": "no"}, "terminal"),
    ("port", {"ip_address": 10}, "ip_address"),
    ("port", {"mac_address": 0x0011}, "mac_address"),
    ("module", {"rate_mbps": "10G"}, "rate_mbps"),
    ("module", {"reach_m": [400]}, "reach_m"),
    ("module", {"reach_m": {"om4": "400 m"}}, "reach_m"),
    ("module", {"wavelength_nm": 850.5}, "wavelength_nm"),
    ("config", {"content": None}, "content"),
    ("config", {"filename": 7}, "filename"),
    ("link", {"bandwidth_mbps": "fast"}, "bandwidth_mbps"),
    ("link", {"length_m": -3}, "length_m"),
    ("link", {"bandwidth_auto": "yes"}, "bandwidth_auto"),
    ("link", {"a_device_id": None}, "a_device_id"),
    ("VLAN", {"vlan_id": "10"}, "vlan_id"),
    ("VLAN", {"vlan_id": 4095}, "vlan_id"),
    ("subnet", {"cidr": 10}, "cidr"),
])
def test_a_network_object_with_a_wrong_field_is_reported_on_load(tmp_path, where, change, field):
    """Such a file used to load, then fail where the field was used."""
    with pytest.raises(PersistenceError) as excinfo:
        load_project(_networked_file(tmp_path, where, change))
    assert "does not look like a NetPlanner plan" in str(excinfo.value)
    assert repr(field) in str(excinfo.value)


def test_a_rejected_value_is_quoted_short(tmp_path):
    """The error reaches the log and the user, and a corrupt field can
    hold a whole running-config, so the value it quotes is cut short."""
    lines = ["enable secret 5 $1$placeholder$"] * 5000
    with pytest.raises(PersistenceError) as excinfo:
        load_project(_networked_file(tmp_path, "config", {"content": lines}))
    message = str(excinfo.value)
    assert "'content'" in message and "…" in message
    assert message.count("enable secret") < 5 and len(message) < 600  # not 5000


# A stored value far longer than any message should quote.
LONG_MARKER = "MARKER-long-" + "x" * 2000


def _project_with_device(tmp_path, change) -> Path:
    plan, _ = _plan_with_device()
    path = tmp_path / "one-device.netplan"
    save_project(plan, path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["devices"][0].update(change)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


@pytest.mark.parametrize(("where", "change", "field"), [
    ("device", {"device_type": LONG_MARKER}, "'device_type'"),
    ("device", {"status": LONG_MARKER}, "'status'"),
    ("port", {"vlan_mode": LONG_MARKER}, "'vlan_mode'"),
    ("link", {"link_type": LONG_MARKER}, "'link_type'"),
])
def test_an_unknown_choice_is_quoted_short(tmp_path, where, change, field):
    """An unknown device type, status, VLAN mode or link type is named
    with its field, and the stored value is quoted at most 80 long."""
    path = (_project_with_device(tmp_path, change) if where == "device"
            else _networked_file(tmp_path, where, change))
    with pytest.raises(PersistenceError) as excinfo:
        load_project(path)
    message = str(excinfo.value)
    assert field in message and "is not a known" in message
    assert "MARKER-long-" in message and LONG_MARKER not in message
    assert "\n" not in message and message.count("x") < 100


def test_a_device_with_no_type_is_refused(tmp_path):
    path = _project_with_device(tmp_path, {})
    doc = json.loads(path.read_text(encoding="utf-8"))
    del doc["devices"][0]["device_type"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(PersistenceError) as excinfo:
        load_project(path)
    assert "'device_type' is not a known DeviceType: None" in str(excinfo.value)


def test_the_database_quotes_an_unknown_choice_short(tmp_path):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, device = _plan_with_device()
    repo.save(plan)
    with repo._session_factory() as session:
        row = session.get(DeviceRow, device.id)
        row.payload = {**row.payload, "device_type": LONG_MARKER}
        session.commit()

    with pytest.raises(PersistenceError) as excinfo:
        repo.load(plan.id)
    repo.close()
    message = str(excinfo.value)
    assert "'device_type'" in message
    assert LONG_MARKER not in message and message.count("x") < 100


@pytest.mark.parametrize("load", ["file", "database"])
def test_any_rebuild_error_is_quoted_on_one_short_line(tmp_path, load):
    """Errors the field checks don't raise, such as an unexpected
    keyword naming a stored field, are cut to one short line too."""
    extra = {LONG_MARKER + "\nsecond line": 1}
    if load == "file":
        with pytest.raises(PersistenceError) as excinfo:
            load_project(_project_with_device(tmp_path, extra))
    else:
        repo = PlanRepository(db_path=tmp_path / "plans.db")
        plan, device = _plan_with_device()
        repo.save(plan)
        with repo._session_factory() as session:
            row = session.get(DeviceRow, device.id)
            row.payload = {**row.payload, **extra}
            session.commit()
        with pytest.raises(PersistenceError) as excinfo:
            repo.load(plan.id)
        repo.close()
    message = str(excinfo.value)
    assert "unexpected keyword" in message
    assert "…" in message and "second line" not in message
    assert message.count("x") < 200


def test_brief_keeps_a_short_first_line_whole():
    assert brief("one line") == "one line"
    assert brief("first\nsecond") == "first"
    assert brief("y" * 500) == "y" * 159 + "…"


def test_a_long_stored_order_is_logged_short(tmp_path, caplog):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, _ = _plan_with_device()
    repo.save(plan)
    with repo._session_factory() as session:
        row = session.get(PlanRow, plan.id)
        row.meta = {**row.meta, "device_order": LONG_MARKER}
        session.commit()

    with caplog.at_level(logging.WARNING, logger="netplanner"):
        loaded = repo.load(plan.id)
    repo.close()
    assert len(loaded.devices) == 1
    assert "not a list of ids" in caplog.text
    assert "MARKER-long-" in caplog.text and LONG_MARKER not in caplog.text


# ------------------------------------------ unreadable plans: a short log
# A stored key the device builder doesn't know: Device(**data) names it
# in full in its TypeError, which is the traceback's last line.
HUGE_KEY = "MARKER-key-" + "k" * 5000 + "-TAIL"
MULTILINE_KEY = "MARKER-lines-" + "k" * 5000 + "\nSECOND-LINE-of-the-key"


@contextlib.contextmanager
def _netplanner_log():
    """Every record the netplanner loggers emit, whatever else is set up."""
    handler = logging.handlers.BufferingHandler(capacity=1_000_000)
    root = logging.getLogger("netplanner")
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler.buffer
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


def _as_written(records) -> str:
    """The records as a log file holds them: tracebacks and chained causes."""
    formatter = logging.Formatter("%(levelname)s %(name)s %(funcName)s: %(message)s")
    return "\n".join(formatter.format(record) for record in records)


def _unreadable_plan(tmp_path, where, key):
    """A plan whose one device holds `key`; returns what reads it back."""
    if where == "file":
        path = _project_with_device(tmp_path, {key: 1})
        return lambda: load_project(path)
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, device = _plan_with_device()
    repo.save(plan)
    with repo._session_factory() as session:
        row = session.get(DeviceRow, device.id)
        row.payload = {**row.payload, key: 1}
        session.commit()
    return lambda: repo.load(plan.id)


def _assert_short(text: str, key: str) -> None:
    assert key not in text
    assert "-TAIL" not in text and "SECOND-LINE" not in text
    assert "k" * 100 not in text
    assert "TypeError: " in text and "unexpected keyword" in text
    assert ("(at netplanner/persistence/repository.py:" in text
            and " in _device_from_dict)" in text)
    # The frames, without the error text: code only.
    assert "error text left out" in text and "return Device(**data)" in text


def _assert_unattached(error: BaseException) -> None:
    """Nothing in the error leads back to the original or its frames."""
    assert error.__cause__ is None and error.__context__ is None


@pytest.mark.parametrize("key", [HUGE_KEY, MULTILINE_KEY])
@pytest.mark.parametrize("where", ["file", "database"])
def test_an_unreadable_plan_is_logged_short(tmp_path, where, key):
    """The log records the class, the short reason, where it failed and
    the frames, never the error's full text, which quotes the stored key."""
    load = _unreadable_plan(tmp_path, where, key)
    with _netplanner_log() as records:
        with pytest.raises(PersistenceError) as excinfo:
            load()
        # As a caller logging the error with its traceback would write it.
        logging.getLogger("netplanner.test").error("caller", exc_info=excinfo.value)
    error = excinfo.value
    _assert_unattached(error)
    handled = [r for r in records if r.funcName in ("load", "load_project")
               and r.levelno == logging.ERROR]
    assert len(handled) == 1 and handled[0].exc_info is None
    text = _as_written(records)
    _assert_short(text, key)
    assert f"{type(error).__name__}: {error}" in text


@contextlib.contextmanager
def _window(tmp_path):
    """A main window over the database in tmp_path, torn down after."""
    from PyQt6.QtCore import QSettings

    from netplanner.app.controller import AppController
    from netplanner.gui.main_window import MainWindow

    controller = AppController(repository=PlanRepository(db_path=tmp_path / "plans.db"))
    window = MainWindow(controller, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    try:
        yield window, controller
    finally:
        controller.commands.mark_clean()
        window.close()
        window.deleteLater()
        controller.close()


MW = "netplanner.gui.main_window"


def _menu_action(window, text):
    menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "&File")
    return next(a for a in menu.actions() if a.text() == text)


def _open_saved(window, plan_id):
    """Trigger Open saved plan… answering with `plan_id`; the error box."""
    from netplanner.gui.qtutil import PlainMessageBox

    with (
        patch(f"{MW}.SavedPlansDialog.exec", return_value=1),
        patch(f"{MW}.SavedPlansDialog.selected_plan_id", return_value=plan_id),
        patch.object(PlainMessageBox, "critical") as critical,
    ):
        _menu_action(window, "Open sa&ved plan…").trigger()
    return critical


def _open_file(window, path):
    """Trigger Open project… answering with `path`; the error box."""
    from netplanner.gui.qtutil import PlainMessageBox

    with (
        patch(f"{MW}.QFileDialog.getOpenFileName", return_value=(str(path), "")),
        patch.object(PlainMessageBox, "critical") as critical,
    ):
        _menu_action(window, "&Open project…").trigger()
    return critical


def _assert_guarded(records, critical, expected: str) -> str:
    """The guarded action showed `expected` and logged it with its
    traceback; returns the log as written."""
    critical.assert_called_once()
    # NetPlanner's own message, shown as written under the action's
    # name, with no class name before it (#202).
    assert f" failed:\n\n{expected}\n\n" in critical.call_args.args[2]
    guarded = [r for r in records if r.getMessage().startswith("Menu action")]
    assert len(guarded) == 1 and guarded[0].exc_info is not None
    text = _as_written(records)
    assert expected in text
    return text


@pytest.mark.parametrize("where", ["file", "database"])
def test_an_unreadable_plan_opened_from_the_menu_is_logged_short(app, tmp_path, where):
    """Through the guarded menu action, which logs the raised error with
    its traceback and any chained cause, and shows it in a dialog."""
    key = MULTILINE_KEY
    load = _unreadable_plan(tmp_path, where, key)
    with pytest.raises(PersistenceError) as direct:
        load()
    expected = str(direct.value)

    with _window(tmp_path) as (window, controller), _netplanner_log() as records:
        if where == "file":
            critical = _open_file(window, tmp_path / "one-device.netplan")
        else:
            critical = _open_saved(window, controller.saved_plans()[0][0])
    _assert_short(_assert_guarded(records, critical, expected), key)


# A key that tries to forge a log line and restyle a terminal.
FORGING_KEY = "\r\x1b[31mINFO forged\nINFO netplanner forged line " + "f" * 300


@pytest.mark.parametrize("where", ["file", "database"])
def test_control_characters_in_a_stored_key_are_escaped(tmp_path, where):
    load = _unreadable_plan(tmp_path, where, FORGING_KEY)
    with _netplanner_log() as records, pytest.raises(PersistenceError) as excinfo:
        load()
    for text in (str(excinfo.value), _as_written(records)):
        assert "\r" not in text and "\x1b" not in text
        assert "\nINFO netplanner forged" not in text and "f" * 100 not in text
        assert "argument \\'\\r" in text  # escaped, as repr writes it


def test_brief_escapes_control_characters():
    assert brief("a\rb\x1b[0mc\u202e") == "a\\rb\\x1b[0mc\\u202e"
    assert brief("plain é text") == "plain é text"


def test_brief_cuts_between_whole_escapes():
    # The escape would run past the limit: it is dropped whole, never
    # left as a dangling backslash.
    assert brief("x" * 158 + "\x1b") == "x" * 158 + "…"
    assert brief("x" * 150 + "\x1b" * 5) == "x" * 150 + "\\x1b" * 2 + "…"
    assert brief("x" * 156 + "\x1b") == "x" * 156 + "\\x1b"  # fits: 160


def test_generated_code_is_not_netplanner_code(monkeypatch):
    """"<string>" names no file; resolved from inside the package it
    would look like one."""
    from netplanner.persistence.checks import _PACKAGE_DIR, _in_package

    monkeypatch.chdir(_PACKAGE_DIR)
    assert not _in_package("<string>")
    assert _in_package(str(_PACKAGE_DIR / "errors.py"))


@pytest.mark.parametrize("where", ["file", "database"])
def test_a_check_error_is_quoted_whole(tmp_path, where):
    """A check's own message names the range and quotes the value short
    already, so it is not cut to REASON_LIMIT like other errors."""
    if where == "file":
        path = _project_with_device(tmp_path, {"native_vlan": 5000})
        load = lambda: load_project(path)  # noqa: E731
    else:
        repo = PlanRepository(db_path=tmp_path / "plans.db")
        plan, device = _plan_with_device()
        repo.save(plan)
        with repo._session_factory() as session:
            row = session.get(DeviceRow, device.id)
            row.payload = {**row.payload, "native_vlan": 5000}
            session.commit()
        load = lambda: repo.load(plan.id)  # noqa: E731
    with _netplanner_log() as records, pytest.raises(PersistenceError) as excinfo:
        load()
    whole = "device field 'native_vlan' is not a whole number from 1 to 4094: 5000"
    assert whole in str(excinfo.value)
    assert whole in _as_written(records)


def test_a_project_file_attribute_error_is_a_malformed_plan(tmp_path):
    """As in the repository's load(): same errors, same report."""
    path = _project_with_device(tmp_path, {})
    with (
        patch("netplanner.persistence.project_file._load_project_impl",
              side_effect=AttributeError("'list' object has no attribute 'get'")),
        pytest.raises(ProjectFileError) as excinfo,
    ):
        load_project(path)
    assert "does not look like a NetPlanner plan" in str(excinfo.value)
    assert "AttributeError" in str(excinfo.value)
    _assert_unattached(excinfo.value)


def test_failure_summary_names_the_class_the_reason_and_the_frame():
    def reject():
        raise ValueError("first line " + "z" * 300 + "\nsecond line")

    with pytest.raises(ValueError) as excinfo:
        reject()
    summary = failure_summary(excinfo.value)
    assert summary.startswith("ValueError: 'first line z")
    assert "z" * 60 not in summary and "second line" not in summary
    # No frame is NetPlanner's own: the innermost one is named.
    assert summary.endswith("(at tests/test_error_handling.py:"
                            f"{excinfo.value.__traceback__.tb_next.tb_lineno} in reject)")


def test_failure_summary_names_netplanner_code_not_the_library_frame(tmp_path):
    """The failing call in NetPlanner's code, not the line in the
    standard library it failed in."""
    from netplanner.persistence.project_file import _load_project_impl

    path = tmp_path / "bad.netplan"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError) as excinfo:
        _load_project_impl(path)
    summary = failure_summary(excinfo.value)
    assert "decoder.py" not in summary
    assert "(at netplanner/persistence/project_file.py:" in summary
    assert summary.endswith(" in _load_project_impl)")


def test_failure_summary_names_a_library_frame_by_file_name_alone():
    def parse():
        json.loads("{not json")

    # Called from here: none of the frames is NetPlanner's.
    with pytest.raises(json.JSONDecodeError) as excinfo:
        parse()
    assert failure_summary(excinfo.value).endswith(
        f"(at decoder.py:{traceback.extract_tb(excinfo.value.__traceback__)[-1].lineno}"
        f" in {traceback.extract_tb(excinfo.value.__traceback__)[-1].name})")


# ------------------------------------------- undecodable database text
DB_MARKER = "MARKER-db-" + "d" * 5000 + "\nSECOND-LINE-db-TAIL"


def _undecodable(db_path, statement: str, row_id: str) -> None:
    """Store DB_MARKER plus a byte that isn't UTF-8 as TEXT, as a damaged
    or hand-edited database can hold; sqlite3 refuses to decode it and
    quotes the whole column in its error."""
    raw = DB_MARKER.encode() + b"\xff"
    with contextlib.closing(sqlite3.connect(db_path)) as con:
        con.execute(statement, (raw, row_id))
        con.commit()


_BAD_PAYLOAD = "UPDATE devices SET payload = CAST(? AS TEXT) WHERE id = ?"
_BAD_NAME = "UPDATE plans SET name = CAST(? AS TEXT) WHERE id = ?"


def _assert_db_short(text: str) -> None:
    assert DB_MARKER not in text and "SECOND-LINE-db" not in text
    assert "d" * 200 not in text
    assert "OperationalError" in text and "Could not decode" in text


@pytest.mark.parametrize(("statement", "operation", "doing"), [
    (_BAD_PAYLOAD, "load", "Could not load plan id="),
    (_BAD_NAME, "list_plans", "Could not list stored plans"),
])
def test_undecodable_database_text_is_reported_short(tmp_path, statement, operation, doing):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, device = _plan_with_device()
    repo.save(plan)
    _undecodable(tmp_path / "plans.db",
                 statement, device.id if statement == _BAD_PAYLOAD else plan.id)
    with _netplanner_log() as records:
        with pytest.raises(PersistenceError) as excinfo:
            if operation == "load":
                repo.load(plan.id)
            else:
                repo.list_plans()
        logging.getLogger("netplanner.test").error("caller", exc_info=excinfo.value)
    repo.close()
    error = excinfo.value
    _assert_unattached(error)
    assert doing in str(error)
    assert all(r.exc_info is None for r in records if r.name.startswith("netplanner.persistence"))
    text = _as_written(records)
    _assert_db_short(text)
    _assert_db_short(str(error))
    assert "error text left out" in text  # the frames are kept


@pytest.mark.parametrize("statement", [_BAD_PAYLOAD, _BAD_NAME])
def test_undecodable_database_text_opened_from_the_menu_is_short(app, tmp_path, statement):
    """Open saved plan… lists the plans (a bad name fails there) and
    loads the one chosen (a bad payload fails there)."""
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, device = _plan_with_device()
    repo.save(plan)
    repo.close()
    _undecodable(tmp_path / "plans.db",
                 statement, device.id if statement == _BAD_PAYLOAD else plan.id)
    with _window(tmp_path) as (window, controller):
        with pytest.raises(PersistenceError) as direct:
            if statement == _BAD_PAYLOAD:
                controller.repository.load(plan.id)
            else:
                controller.repository.list_plans()
        expected = str(direct.value)
        with _netplanner_log() as records:
            critical = _open_saved(window, plan.id)
    _assert_db_short(_assert_guarded(records, critical, expected))


def test_a_failed_stored_name_lookup_is_logged_short(tmp_path):
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, _ = _plan_with_device()
    repo.save(plan)
    _undecodable(tmp_path / "plans.db", _BAD_NAME, plan.id)
    with _netplanner_log() as records, pytest.raises(PersistenceError) as excinfo:
        repo.stored_name(plan.id)
    repo.close()
    _assert_unattached(excinfo.value)
    logged = [r for r in records if r.funcName == "_log_failure"]
    assert len(logged) == 1 and logged[0].exc_info is None
    assert f"Could not read plan id='{plan.id}'" in logged[0].getMessage()
    _assert_db_short(_as_written(records))
    _assert_db_short(str(excinfo.value))


def test_a_database_reason_is_one_short_escaped_line():
    from sqlalchemy.exc import OperationalError

    exc = OperationalError("SELECT 1", {}, sqlite3.OperationalError(
        "Could not decode to UTF-8 column 'payload' with text '\r\x1b[2J" + "q" * 5000))
    described = describe_failure(exc)
    assert described.startswith("OperationalError: Could not decode")
    assert "\r" not in described and "\x1b" not in described
    # At most REASON_LIMIT of the reason, cut between whole escapes.
    assert len(described) <= len("OperationalError: ") + REASON_LIMIT
    assert described.endswith("…")


# ------------------------------------------------------- long plan names
LONG_NAME = "Plan-" + "n" * 5000 + "\nSECOND-LINE-name-TAIL"


def _assert_name_short(text: str) -> None:
    # Cut in the middle, so the end shows, on the same line: the line
    # break before it is escaped.
    assert LONG_NAME not in text and "\nSECOND-LINE-name" not in text
    assert "n" * 200 not in text


def test_a_long_plan_name_is_quoted_short_in_the_log_and_the_question(app, tmp_path):
    """Imported, saved, loaded and renamed: neither the log nor the
    "Plan already saved" question quotes the name in full."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.qtutil import PlainMessageBox

    plan, _ = _plan_with_device()
    plan.name = LONG_NAME
    path = tmp_path / "long-name.netplan"
    with _window(tmp_path) as (window, controller), _netplanner_log() as records:
        save_project(plan, path)
        controller.repository.save(plan)
        controller.repository.load(plan.id)
        with patch.object(PlainMessageBox, "question",
                          return_value=QMessageBox.StandardButton.Cancel) as question:
            _open_file(window, path).assert_not_called()
        controller.rename_plan(LONG_NAME + " again")
    question.assert_called_once()
    shown_question = question.call_args.args[2]
    # Shortened in the middle, as the status bar shows a plan's name.
    assert LONG_NAME not in shown_question and "n" * 200 not in shown_question
    assert "already saved, as 'Plan-nnn" in shown_question
    text = _as_written(records)
    _assert_name_short(text)
    assert "Saving plan 'Plan-nnn" in text and "Loaded plan 'Plan-nnn" in text


def test_long_plan_names_are_quoted_short_in_errors(tmp_path):
    from netplanner.errors import PlanExistsError

    plan, _ = _plan_with_device()
    plan.name = LONG_NAME
    _assert_name_short(str(PlanExistsError(plan, LONG_NAME)))
    with patch("netplanner.persistence.project_file._write_atomic",
               side_effect=OSError("disk full")), pytest.raises(PersistenceError) as excinfo:
        save_project(plan, tmp_path / "x.netplan")
    _assert_name_short(str(excinfo.value))


def test_a_statement_error_without_orig_keeps_only_its_first_line():
    from sqlalchemy.exc import StatementError

    exc = StatementError("could not bind", "SELECT 1", {"a": NOTES_MARKER}, None)
    assert describe_failure(exc) == "StatementError: could not bind"


def test_an_orig_with_no_message_is_named_by_its_class():
    from sqlalchemy.exc import OperationalError

    exc = OperationalError("SELECT 1", {}, RuntimeError())
    assert describe_failure(exc) == "OperationalError: RuntimeError"


@pytest.mark.parametrize(("key", "pick"), [
    ("port", lambda d: d["devices"][0]["interfaces"]),
    ("config", lambda d: d["devices"][1]["configs"]),
    ("link", lambda d: d["links"]),
    ("VLAN", lambda d: d["vlans"]),
    ("subnet", lambda d: d["subnets"]),
])
def test_a_network_object_that_is_not_an_object_is_reported_on_load(tmp_path, key, pick):
    path = _networked_file(tmp_path, "subnet", {})
    doc = json.loads(path.read_text(encoding="utf-8"))
    pick(doc)[0] = "Te1/1"
    path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(PersistenceError) as excinfo:
        load_project(path)
    assert f"a {key} is a str, not an object" in str(excinfo.value)


def test_well_formed_network_objects_still_load(tmp_path):
    # An exported config's source path is null, a speed may be fractional,
    # and a module needn't state a wavelength.
    path = _networked_file(tmp_path, "port", {"max_speed_mbps": 1.5})
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["devices"][1]["configs"][0]["source_path"] = None
    doc["devices"][0]["interfaces"][0]["transceiver"]["wavelength_nm"] = None
    path.write_text(json.dumps(doc), encoding="utf-8")
    plan = load_project(path)
    port = next(d for d in plan.devices if d.name == "sw1").interfaces[0]
    assert port.max_speed_mbps == 1.5 and port.transceiver.reach_m == {"om4": 400.0}
    assert port.trunk_vlans == [10, 20]
    assert [v.vlan_id for v in plan.vlans.values()] == [10]

    # The port editor's top speed (1,000,000 Gbps) saves, so it loads; a
    # config format from a newer build opens as plain text; a link that
    # doesn't state its type is Ethernet, the Link default.
    from netplanner.domain.entities import ConfigFormat, LinkType

    doc["devices"][0]["interfaces"][0]["max_speed_mbps"] = 1_000_000_000
    doc["devices"][1]["configs"][0]["config_format"] = "juniper"
    del doc["links"][0]["link_type"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    plan = load_project(path)
    assert [c.config_format for d in plan.devices for c in d.configs] == [
        ConfigFormat.PLAIN_TEXT]
    assert [link.link_type for link in plan.links] == [LinkType.ETHERNET]

    # A module saved before reaches were recorded has none.
    del doc["devices"][0]["interfaces"][0]["transceiver"]["reach_m"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    plan = load_project(path)
    port = next(d for d in plan.devices if d.name == "sw1").interfaces[0]
    assert port.transceiver.reach_m == {}


def test_project_file_roundtrip_survives_non_ascii(tmp_path):
    """UTF-8 is pinned on both sides, so this no longer depends on locale."""
    plan = NetworkPlan("Zürich ↔ København")
    plan.add_device(Device(name="rtr-café", device_type=DeviceType.ROUTER))
    path = tmp_path / "accents.netplan"
    save_project(plan, path)
    assert load_project(path).name == "Zürich ↔ København"


# ---------------------------------------------------------------- GUI import
def test_config_import_failure_reaches_the_user(app, tmp_path):
    """Regression: the handler caught OSError, but the controller raises
    ConfigImportError, so a failed import escaped uncaught."""
    from netplanner.gui.dialogs import _ConfigsTab
    from netplanner.gui.qtutil import PlainMessageBox

    tab = _ConfigsTab(Device(name="sw1", device_type=DeviceType.SWITCH))
    missing = str(tmp_path / "gone.cfg")

    with (
        patch(
            "netplanner.gui.dialogs.QFileDialog.getOpenFileNames",
            return_value=([missing], ""),
        ),
        patch(
            "netplanner.app.controller.AppController.read_config_file",
            side_effect=ConfigImportError(f"Could not read config file {missing}"),
        ),
        patch.object(PlainMessageBox, "warning") as warning,
    ):
        tab._import_configs()

    warning.assert_called_once()
    assert missing in warning.call_args.args[2]
    assert tab.result_configs() == []
    tab.deleteLater()


# ------------------------------------------------------------------ startup
def test_startup_failure_shows_a_dialog_instead_of_a_traceback(app, monkeypatch, tmp_path):
    """An unwritable data directory must not kill the app silently."""
    import PyQt6.QtWidgets as qtw

    import netplanner.main as main_mod
    from netplanner.gui.qtutil import PlainMessageBox

    monkeypatch.setenv("NETPLANNER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)  # restored afterwards

    fake_app = MagicMock()
    monkeypatch.setattr(qtw, "QApplication", MagicMock(return_value=fake_app))
    monkeypatch.setattr(
        "netplanner.app.controller.AppController",
        MagicMock(side_effect=PersistenceError("Could not open the database /nowhere")),
    )
    with patch.object(PlainMessageBox, "critical") as critical:
        assert main_mod.main() == 1

    critical.assert_called_once()
    assert "Could not open the database" in critical.call_args.args[2]
    fake_app.exec.assert_not_called()  # never reached the event loop


def test_a_failed_startup_also_names_the_files_not_made_private(app, monkeypatch, tmp_path):
    """The window that would show the notice never opens, so the startup
    error carries it instead."""
    import PyQt6.QtWidgets as qtw

    import netplanner.main as main_mod
    from netplanner.gui.qtutil import PlainMessageBox
    from netplanner.permissions import PRIVATE_FILE_MODE, restrict_to_owner

    monkeypatch.setenv("NETPLANNER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)  # restored afterwards
    readable = tmp_path / "plans\u200b.db"
    readable.write_text("")
    readable.chmod(0o644)

    def refuse(self, mode):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(Path, "chmod", refuse)
    restrict_to_owner(readable, PRIVATE_FILE_MODE)
    monkeypatch.setattr(qtw, "QApplication", MagicMock(return_value=MagicMock()))
    monkeypatch.setattr(
        "netplanner.app.controller.AppController",
        MagicMock(side_effect=PersistenceError("Could not open the database /nowhere")),
    )
    with patch.object(PlainMessageBox, "critical") as critical:
        assert main_mod.main() == 1

    text = critical.call_args.args[2]
    assert "Could not open the database" in text
    assert "couldn't make these files private" in text
    assert "plans⟨U+200B⟩.db" in text  # escaped, as in the notice


def test_unhandled_exception_is_logged_and_shown(app, caplog):
    """Qt aborts after this hook returns, so it is the only chance to speak."""
    import logging

    import netplanner.main as main_mod
    from netplanner.gui.qtutil import PlainMessageBox

    try:
        raise RuntimeError("canvas exploded")
    except RuntimeError as exc:
        exc_info = (type(exc), exc, exc.__traceback__)

    with (
        caplog.at_level(logging.CRITICAL, logger="netplanner.main"),
        patch.object(PlainMessageBox, "critical") as critical,
    ):
        main_mod._report_unhandled(*exc_info)

    critical.assert_called_once()
    shown = critical.call_args.args[2]
    assert "RuntimeError: canvas exploded" in shown
    assert "netplanner.log" in shown  # points at the file holding the traceback
    assert any("Unhandled exception" in r.message for r in caplog.records)


def test_main_installs_the_excepthook(app, monkeypatch, tmp_path):
    import PyQt6.QtWidgets as qtw

    import netplanner.main as main_mod

    monkeypatch.setenv("NETPLANNER_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)

    fake_app = MagicMock()
    fake_app.exec.return_value = 0
    monkeypatch.setattr(qtw, "QApplication", MagicMock(return_value=fake_app))
    assert main_mod.main() == 0
    assert sys.excepthook is main_mod._report_unhandled


# --------------------------------------------------------------- validation
def test_validation_reports_a_malformed_ip_instead_of_raising():
    """Before: ValueError escaped and the Validate action showed a crash
    dialog — the one feature meant to report bad data failed on it."""
    from netplanner.app.validation import Severity, validate
    from netplanner.domain.entities import Interface

    plan = NetworkPlan("typos")
    device = Device(name="sw1", device_type=DeviceType.SWITCH)
    device.interfaces.append(Interface(name="eth0", ip_address="10.0.0.256/24"))
    plan.add_device(device)

    issues = validate(plan)
    bad_ip = [i for i in issues if "unreadable IP" in i.message]
    assert len(bad_ip) == 1
    assert bad_ip[0].severity is Severity.ERROR
    assert bad_ip[0].device_id == device.id


def test_validation_reports_a_malformed_subnet_and_still_compares_the_rest():
    from netplanner.app.validation import validate
    from netplanner.domain.entities import Subnet

    plan = NetworkPlan("subnets")
    plan.add_subnet(Subnet(cidr="not-a-network", name="typo"))
    plan.add_subnet(Subnet(cidr="10.0.0.0/24", name="a"))
    plan.add_subnet(Subnet(cidr="10.0.0.0/25", name="b"))

    messages = [i.message for i in validate(plan)]
    assert any("is not a valid network" in m for m in messages)
    # The bad entry does not stop the good ones being compared.
    assert any("overlap" in m for m in messages)


# ---------------------------------------------------------- resource cleanup
def test_closing_a_repository_releases_its_pooled_connections(tmp_path):
    """The pool keeps SQLite files open until the engine is disposed.

    Left undisposed, those connections are eventually finalized by the
    garbage collector, which on Python 3.13+ reports each one as an
    unclosed database.
    """
    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan, _ = _plan_with_device()
    repo.save(plan)
    assert repo._engine.pool.checkedin() == 1  # idle, still open

    repo.close()
    assert repo._engine.pool.checkedin() == 0


def test_repository_works_as_a_context_manager(tmp_path):
    plan, _ = _plan_with_device()
    with PlanRepository(db_path=tmp_path / "plans.db") as repo:
        repo.save(plan)
        assert repo.load(plan.id).name == plan.name
    assert repo._engine.pool.checkedin() == 0


def test_controller_close_releases_the_repository():
    repository = MagicMock()
    from netplanner.app.controller import AppController

    AppController(repository=repository).close()
    repository.close.assert_called_once()


def test_a_failed_open_does_not_leak_the_engine(tmp_path):
    """The engine exists before create_all runs, so the error path has
    to dispose it on the way out."""
    from netplanner.persistence import db as db_module

    created = []
    real_create_engine = db_module.create_engine

    def tracking_create_engine(*args, **kwargs):
        engine = real_create_engine(*args, **kwargs)
        created.append(engine)
        return engine

    with (
        patch.object(db_module, "create_engine", tracking_create_engine),
        pytest.raises(PersistenceError),
    ):
        db_module.make_engine(tmp_path / "missing-dir" / "plans.db")

    assert len(created) == 1
    assert created[0].pool.checkedin() == 0


def test_a_trunk_list_with_repeats_loads_with_each_vlan_once(tmp_path):
    """Older syncs, and a pasted VLAN cell, could store a VLAN many times
    over. Such a plan still opens, from the database or a file, with each
    VLAN listed once in first-seen order, so no port holds more than the
    4094 IDs there are and nothing counts it twice."""
    from netplanner.persistence.project_file import load_project, save_project
    from netplanner.persistence.repository import PlanRepository

    plan = NetworkPlan(name="older")
    plan.add_device(Device(name="sw1", device_type=DeviceType.SWITCH, interfaces=[
        Interface(name="Gi0/1", vlan_mode=VlanMode.TRUNK,
                  trunk_vlans=[20, 10] * 3000 + list(range(1, 4095)) * 5)]))
    expected = [20, 10] + [v for v in range(1, 4095) if v not in (10, 20)]
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(plan)
        assert repo.load(plan.id).devices[0].interfaces[0].trunk_vlans == expected
    save_project(plan, tmp_path / "p.netplan")
    loaded = load_project(tmp_path / "p.netplan")
    assert loaded.devices[0].interfaces[0].trunk_vlans == expected
