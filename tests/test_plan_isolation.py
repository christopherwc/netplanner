"""Stored plans keep their own devices and links.

Device and link rows are keyed by the entity's own id, so a plan that
reused another stored plan's ids would take that plan's rows over on
save. The repository refuses such a save, and an import that would cause
one gives the imported devices and links fresh ids instead.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from netplanner.app.controller import AppController
from netplanner.domain.entities import Device, DeviceType, Link
from netplanner.domain.model import NetworkPlan
from netplanner.errors import IdConflictError, PlanExistsError
from netplanner.persistence.project_file import save_project
from netplanner.persistence.repository import PlanRepository


def _plan_a() -> NetworkPlan:
    plan = NetworkPlan(name="A")
    enclosure = plan.add_device(Device(name="frame", device_type=DeviceType.ENCLOSURE))
    node = plan.add_device(Device(name="node", device_type=DeviceType.SERVER,
                                  enclosure_id=enclosure.id, enclosure_bay="Bay 1"))
    switch = plan.add_device(Device(name="sw", device_type=DeviceType.SWITCH))
    plan.add_link(Link(a_device_id=node.id, b_device_id=switch.id))
    return plan


def _summary(plan: NetworkPlan) -> list:
    names = {d.id: d.name for d in plan.devices}
    return [
        sorted((d.name, names.get(d.enclosure_id)) for d in plan.devices),
        sorted(tuple(sorted((names[ln.a_device_id], names[ln.b_device_id])))
               for ln in plan.links),
    ]


def test_saving_a_plan_that_reuses_another_plans_ids_is_refused(tmp_path):
    a = _plan_a()
    b = NetworkPlan(name="B")
    b.add_device(Device(name="copy", device_type=DeviceType.SWITCH, id=a.devices[0].id))
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        with pytest.raises(IdConflictError, match="another stored plan owns"):
            repo.save(b)
        assert _summary(repo.load(a.id)) == _summary(a)  # A keeps all its rows
        repo.save(a)  # saving a plan over itself is still fine


def test_an_import_reusing_another_plans_ids_gets_fresh_ones(tmp_path):
    """A file whose devices and links carry another stored plan's ids
    (a copy saved under a new plan id, or a crafted file) imports with new
    ids; the stored plan is untouched and the import keeps its shape."""
    a = _plan_a()
    copy = NetworkPlan(name="Copy of A")
    for device in a.devices:
        copy.add_device(device)
    for link in a.links:
        copy.add_link(link)
    path = tmp_path / "copy.netplan"
    save_project(copy, path)

    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        controller.import_project(path)
        imported = controller.plan
        assert imported.id == copy.id
        assert not {d.id for d in imported.devices} & {d.id for d in a.devices}
        assert not {ln.id for ln in imported.links} & {ln.id for ln in a.links}
        assert _summary(imported) == _summary(a)  # seats and cables remapped
        assert _summary(repo.load(a.id)) == _summary(a)
        assert _summary(repo.load(copy.id)) == _summary(a)


def test_an_import_with_a_stored_plans_id_asks_before_replacing_it(tmp_path):
    """A file can carry any stored plan's id (every export contains one),
    and saving it would replace that plan whole. The import refuses unless
    told: "replace" saves over it, "copy" imports it beside it."""
    a = _plan_a()
    evil = NetworkPlan(name="other", plan_id=a.id)
    evil.add_device(Device(name="x", device_type=DeviceType.ROUTER))
    path = tmp_path / "same-id.netplan"
    save_project(evil, path)
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        before = controller.plan
        with pytest.raises(PlanExistsError) as exists:
            controller.import_project(path)
        assert exists.value.stored_name == "A"
        assert controller.plan is before  # nothing changed in memory
        assert _summary(repo.load(a.id)) == _summary(a)  # nor on disk

        controller.import_project(path, mode="copy")
        assert controller.plan.id != a.id
        assert _summary(repo.load(a.id)) == _summary(a)
        assert {name for _id, name in repo.list_plans()} == {"A", "other"}

        controller.import_project(path, mode="replace")
        assert controller.plan.id == a.id
        assert [d.name for d in repo.load(a.id).devices] == ["x"]


def test_reimporting_a_plans_own_export_as_a_replacement_keeps_its_ids(tmp_path):
    a = _plan_a()
    path = tmp_path / "a.netplan"
    save_project(a, path)
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        controller.import_project(path, mode="replace")
        assert [d.id for d in controller.plan.devices] == [d.id for d in a.devices]
        assert [ln.id for ln in controller.plan.links] == [ln.id for ln in a.links]


def test_an_import_reusing_only_link_ids_gets_fresh_ones(tmp_path):
    a = _plan_a()
    b = NetworkPlan(name="B")
    one = b.add_device(Device(name="one", device_type=DeviceType.SWITCH))
    two = b.add_device(Device(name="two", device_type=DeviceType.SWITCH))
    b.add_link(Link(a_device_id=one.id, b_device_id=two.id, id=a.links[0].id))
    path = tmp_path / "b.netplan"
    save_project(b, path)
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        controller.import_project(path)
        assert controller.plan.links[0].id != a.links[0].id
        assert _summary(repo.load(a.id)) == _summary(a)


def test_a_plain_save_reusing_another_plans_ids_is_refused(tmp_path):
    a = _plan_a()
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        controller.plan.add_device(a.devices[0])
        with pytest.raises(IdConflictError):
            controller.save()


def test_a_failed_import_save_leaves_the_current_plan(tmp_path):
    """The controller adopts an imported plan only once it is stored, so a
    save that fails (a locked database) leaves the user's plan in place."""
    from netplanner.errors import PersistenceError

    path = tmp_path / "a.netplan"
    save_project(_plan_a(), path)
    repository = MagicMock()
    repository.stored_name.return_value = None
    repository.save.side_effect = PersistenceError("database is locked")
    controller = AppController(repository=repository)
    before = controller.plan
    with pytest.raises(PersistenceError):
        controller.import_project(path)
    assert controller.plan is before


@pytest.mark.parametrize(("patch_doc", "message"), [
    (lambda d: d.update(id=["x"]), "the plan's id is not a non-empty string"),
    (lambda d: d.update(id="  "), "the plan's id is not a non-empty string"),
    (lambda d: d.update(name=7), "the plan's name is missing or not text"),
    (lambda d: d["devices"].append(dict(d["devices"][0])), "two devices share an id"),
    (lambda d: d["links"].append(dict(d["links"][0])), "two links share an id"),
])
def test_the_loader_refuses_malformed_ids(tmp_path, patch_doc, message):
    import json

    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project

    path = tmp_path / "a.netplan"
    save_project(_plan_a(), path)
    doc = json.loads(path.read_text())
    patch_doc(doc)
    path.write_text(json.dumps(doc))
    with pytest.raises(PersistenceError, match=message):
        load_project(path)


def _plan_with_everything() -> NetworkPlan:
    """_plan_a plus one of each object a plan keeps in a dict by id."""
    from netplanner.domain.entities import Site, Subnet, TextBox, Underlay, Vlan

    plan = _plan_a()
    plan.add_site(Site(name="Server Room"))
    plan.add_vlan(Vlan(vlan_id=10, name="users"))
    plan.add_subnet(Subnet(cidr="10.0.10.0/24", name="users"))
    plan.add_textbox(TextBox(text="DMZ"))
    plan.add_underlay(Underlay(image_png_b64="", name="floor.png"))
    return plan


_STORED = [
    ("sites", "two sites share an id"),
    ("vlans", "two VLANs share an id"),
    ("subnets", "two subnets share an id"),
    ("textboxes", "two text boxes share an id"),
    ("underlays", "two underlays share an id"),
]


def _tampered_file(tmp_path, change) -> Path:
    import json

    path = tmp_path / "a.netplan"
    save_project(_plan_with_everything(), path)
    doc = json.loads(path.read_text())
    change(doc)
    path.write_text(json.dumps(doc))
    return path


def _tampered_row(tmp_path, change) -> tuple[PlanRepository, str]:
    from netplanner.persistence.db import PlanRow

    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan = _plan_with_everything()
    repo.save(plan)
    with repo._session_factory() as session:
        row = session.get(PlanRow, plan.id)
        meta = dict(row.meta)
        change(meta)
        row.meta = meta  # a new object, so SQLAlchemy sees the change
        session.commit()
    return repo, plan.id


def _repeat_first(key):
    def change(doc):
        doc[key] = [*doc[key], dict(doc[key][0], name="copy")]
    return change


def _repeat_first_without_id(key):
    def change(doc):
        bare = {k: v for k, v in doc[key][0].items() if k != "id"}
        doc[key] = [*doc[key], bare, dict(bare)]
    return change


@pytest.mark.parametrize(("key", "message"), _STORED)
def test_the_file_loader_refuses_a_repeated_id(tmp_path, key, message):
    """A plan keeps these in a dict by id, so a repeat would silently
    drop the earlier one."""
    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project

    with pytest.raises(PersistenceError, match=message):
        load_project(_tampered_file(tmp_path, _repeat_first(key)))


@pytest.mark.parametrize(("key", "message"), _STORED)
def test_the_database_refuses_a_repeated_id(tmp_path, key, message):
    from netplanner.errors import PersistenceError

    repo, plan_id = _tampered_row(tmp_path, _repeat_first(key))
    with repo, pytest.raises(PersistenceError, match=message):
        repo.load(plan_id)


@pytest.mark.parametrize("key", [key for key, _ in _STORED])
def test_entries_without_an_id_are_not_repeats(tmp_path, key):
    """Each is given a fresh id when it is rebuilt, so all three load."""
    from netplanner.persistence.project_file import load_project

    change = _repeat_first_without_id(key)
    assert len(getattr(load_project(_tampered_file(tmp_path, change)), key)) == 3
    repo, plan_id = _tampered_row(tmp_path, change)
    with repo:
        assert len(getattr(repo.load(plan_id), key)) == 3


def test_with_fresh_ids_keeps_everything_but_device_and_link_ids():
    a = _plan_a()
    assert a.with_fresh_ids(new_plan_id=True).id != a.id
    fresh = a.with_fresh_ids()
    assert fresh.id == a.id and fresh.name == a.name
    assert _summary(fresh) == _summary(a)
    assert not {d.id for d in fresh.devices} & {d.id for d in a.devices}
    assert [d.interfaces for d in fresh.devices] == [d.interfaces for d in a.devices]
    assert fresh.sites is a.sites and fresh.subnets is a.subnets



@pytest.fixture(scope="module")
def app():
    """One QApplication for the module's window tests, kept alive between
    them: Qt aborts if a second one is built after the first is collected."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def test_the_window_asks_and_honours_each_answer(app, tmp_path):
    """Open project on a file that is a saved plan: Cancel changes nothing,
    No imports it as a copy beside the saved plan."""
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.main_window import MainWindow

    a = _plan_a()
    path = tmp_path / "a.netplan"
    save_project(a, path)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        window = MainWindow(controller, settings=settings)
        try:
            before = controller.plan
            for answer in (QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.No):
                with patch("netplanner.gui.main_window.PlainMessageBox.question",
                           return_value=answer):
                    window._open_project_path(path)
                app.processEvents()
                if answer == QMessageBox.StandardButton.Cancel:
                    assert controller.plan is before
            assert controller.plan.id != a.id  # No: a separate copy
            assert sorted(name for _id, name in repo.list_plans()) == ["A", "A"]
        finally:
            window.close()
            window.deleteLater()


def test_a_database_error_looking_up_a_stored_plan_is_reported(tmp_path):
    from sqlalchemy.exc import OperationalError

    from netplanner.errors import PersistenceError

    with PlanRepository(db_path=tmp_path / "p.db") as repo, patch.object(
        repo, "_session_factory", side_effect=OperationalError("SELECT", {}, Exception("locked"))
    ), pytest.raises(PersistenceError, match="Could not read"):
        repo.stored_name("any")


def test_replacing_uses_the_plan_the_question_was_about(app, tmp_path):
    """The file is read once: if it changes while the user is asked (a
    sync folder, a share), Yes still replaces only the plan it named."""
    import json

    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.main_window import MainWindow

    lab, prod = _plan_a(), NetworkPlan(name="Production")
    prod.add_device(Device(name="core", device_type=DeviceType.ROUTER))
    path = tmp_path / "lab.netplan"
    save_project(lab, path)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)

    def swap_then_yes(*args, **kwargs):
        doc = json.loads(path.read_text())
        doc.update(id=prod.id, name="swapped", devices=[], links=[])
        path.write_text(json.dumps(doc))
        return QMessageBox.StandardButton.Yes

    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(lab)
        repo.save(prod)
        controller = AppController(repository=repo)
        window = MainWindow(controller, settings=settings)
        try:
            with patch("netplanner.gui.main_window.PlainMessageBox.question",
                       side_effect=swap_then_yes):
                window._open_project_path(path)
            assert [d.name for d in repo.load(prod.id).devices] == ["core"]
            assert controller.plan.id == lab.id and _summary(controller.plan) == _summary(lab)
        finally:
            window.close()
            window.deleteLater()


def test_devices_and_links_without_ids_still_load(tmp_path):
    """An entry without an id gets a fresh one; two such entries are not
    "sharing" an id."""
    import json

    from netplanner.persistence.project_file import load_project

    path = tmp_path / "hand.netplan"
    save_project(_plan_a(), path)
    doc = json.loads(path.read_text())
    for device in doc["devices"]:
        if device["name"] != "frame":
            device.pop("id")
    doc["links"] = []
    path.write_text(json.dumps(doc))
    assert sorted(d.name for d in load_project(path).devices) == ["frame", "node", "sw"]


def test_an_unknown_import_mode_fails_rather_than_overwriting(tmp_path):
    a = _plan_a()
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        with pytest.raises(ValueError, match="unknown import mode 'Copy'"):
            controller.adopt_plan(NetworkPlan(name="B", plan_id=a.id), "Copy")
        assert repo.stored_name(a.id) == "A"


def test_a_save_failure_is_reported_even_if_the_file_went_meanwhile(app, tmp_path):
    """Open Recent drops a file that went before it could be read. A save
    that fails after the question is a different failure: it is reported,
    not passed off as "no longer there", even if the file went too."""
    from PyQt6.QtCore import QSettings
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.errors import PersistenceError
    from netplanner.gui.main_window import MainWindow

    a = _plan_a()
    path = tmp_path / "a.netplan"
    save_project(a, path)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)

    def delete_then_yes(*args, **kwargs):
        path.unlink()
        return QMessageBox.StandardButton.Yes

    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(a)
        controller = AppController(repository=repo)
        window = MainWindow(controller, settings=settings)
        try:
            with patch("netplanner.gui.main_window.PlainMessageBox.question",
                       side_effect=delete_then_yes), patch.object(
                repo, "save", side_effect=PersistenceError("database is locked")
            ), pytest.raises(PersistenceError, match="locked"):
                window._open_recent(path.resolve())
        finally:
            window.close()
            window.deleteLater()


def test_the_size_limit_holds_on_the_one_read(tmp_path, monkeypatch):
    """The size is checked on what is read, not by a separate stat that a
    file growing in between could pass."""
    from pathlib import Path

    from netplanner.errors import PersistenceError
    from netplanner.persistence import project_file
    from netplanner.persistence.project_file import load_project

    path = tmp_path / "big.netplan"
    save_project(_plan_a(), path)
    monkeypatch.setattr(project_file, "MAX_PROJECT_BYTES", 100)
    monkeypatch.setattr(Path, "stat", lambda self, **kw: (_ for _ in ()).throw(
        AssertionError("size must not come from a separate stat")))
    with pytest.raises(PersistenceError, match="over the 100-byte limit"):
        load_project(path)


@pytest.mark.parametrize(("rows", "message"), [
    ("devices", "two devices share an id"),
    ("links", "two links share an id"),
])
def test_the_database_refuses_device_or_link_rows_with_one_id(tmp_path, rows, message):
    """Devices and links are rebuilt from the id in each row's payload,
    not the row's key, so two rows naming one id would otherwise merge
    into one object without a word."""
    from netplanner.domain.entities import Link
    from netplanner.errors import PersistenceError
    from netplanner.persistence.db import PlanRow

    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan = _plan_with_everything()
    a, b = plan.devices[1], plan.devices[2]
    plan.add_link(Link(a_device_id=a.id, b_device_id=b.id))
    repo.save(plan)
    with repo._session_factory() as session:
        row = session.get(PlanRow, plan.id)
        first, *_, last = getattr(row, rows)
        last.payload = dict(last.payload, id=first.payload["id"])
        session.commit()
    with repo, pytest.raises(PersistenceError, match=message):
        repo.load(plan.id)


def test_every_kind_a_plan_keeps_by_id_is_checked():
    """A new dict of objects on NetworkPlan must join STORED_KINDS, or a
    repeated id in it would silently drop an object on load."""
    from netplanner.persistence.checks import STORED_KINDS

    kept = {name for name, value in vars(NetworkPlan(name="x")).items()
            if isinstance(value, dict)}
    assert kept == {key for key, _ in STORED_KINDS}


def test_a_non_text_id_is_reported_as_such_not_as_a_repeat(tmp_path):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project

    def two_numeric_ids(doc):
        doc["sites"] = [dict(doc["sites"][0], id=5), dict(doc["sites"][0], id=5)]

    with pytest.raises(PersistenceError, match="not text"):
        load_project(_tampered_file(tmp_path, two_numeric_ids))
