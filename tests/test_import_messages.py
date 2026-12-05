"""#202: what a .netplan import and export say.

- A link to a device the plan doesn't hold names the link and the device.
- An import whose ids another stored plan uses says it was imported as a
  copy, instead of only logging the renumbering.
- Export project confirms, as the PDF and PNG exports do.
"""

from __future__ import annotations

import json
import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from netplanner.app.controller import AppController
from netplanner.domain.entities import Device, DeviceType, Link
from netplanner.domain.model import NetworkPlan
from netplanner.errors import ProjectFileError
from netplanner.persistence.project_file import load_project, save_project
from netplanner.persistence.repository import PlanRepository

MW = "netplanner.gui.main_window"


def _plan() -> NetworkPlan:
    plan = NetworkPlan(name="A")
    a = plan.add_device(Device(name="sw1", device_type=DeviceType.SWITCH, id="dev-a"))
    b = plan.add_device(Device(name="sw2", device_type=DeviceType.SWITCH, id="dev-b"))
    plan.add_link(Link(a_device_id=a.id, b_device_id=b.id, id="link-1"))
    return plan


# ------------------------------------------------- a link to a missing device
def _file_with_link_ends(tmp_path, a: str, b: str):
    path = tmp_path / "a.netplan"
    save_project(_plan(), path)
    doc = json.loads(path.read_text())
    doc["links"][0].update(a_device_id=a, b_device_id=b)
    path.write_text(json.dumps(doc))
    return path


def test_a_link_to_a_missing_device_names_both(tmp_path):
    path = _file_with_link_ends(tmp_path, "dev-a", "gone")
    with pytest.raises(ProjectFileError) as raised:
        load_project(path)
    assert ("link 'link-1' connects device 'gone', which isn't in the plan"
            in str(raised.value))


def test_a_link_between_two_missing_devices_names_all_three(tmp_path):
    path = _file_with_link_ends(tmp_path, "gone-1", "gone-2")
    with pytest.raises(ProjectFileError) as raised:
        load_project(path)
    assert ("link 'link-1' connects devices 'gone-1' and 'gone-2', neither of "
            "which is in the plan" in str(raised.value))


def test_a_link_from_a_missing_device_to_itself_names_it_once():
    from netplanner.persistence.checks import CheckError, add_checked_link

    with pytest.raises(CheckError) as raised:
        add_checked_link(_plan(), Link(a_device_id="ghost", b_device_id="ghost", id="L1"))
    assert str(raised.value) == "link 'L1' connects device 'ghost', which isn't in the plan"


def test_a_stored_plan_still_loads_its_links(tmp_path):
    plan = _plan()
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(plan)
        assert [ln.id for ln in repo.load(plan.id).links] == ["link-1"]


# ------------------------------------------------------- imported as a copy
def _copy_of(plan: NetworkPlan, tmp_path):
    """A file that is `plan` saved under another plan id: its devices and
    links carry ids the stored `plan` already owns."""
    copy = NetworkPlan(name="Copy of A")
    for device in plan.devices:
        copy.add_device(device)
    for link in plan.links:
        copy.add_link(link)
    path = tmp_path / "copy.netplan"
    save_project(copy, path)
    return path


def test_import_project_reports_a_renumbered_import(tmp_path):
    plan = _plan()
    path = _copy_of(plan, tmp_path)
    fresh = tmp_path / "fresh.netplan"
    save_project(NetworkPlan(name="Fresh"), fresh)
    with PlanRepository(db_path=tmp_path / "p.db") as repo:
        repo.save(plan)
        controller = AppController(repository=repo)
        assert controller.import_project(fresh) is False
        assert controller.import_project(path) is True


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture()
def window(app, tmp_path):
    from netplanner.gui.main_window import MainWindow

    controller = AppController(repository=PlanRepository(tmp_path / "plans.db"))
    w = MainWindow(controller, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    yield w
    controller.commands.mark_clean()
    w.close()
    w.deleteLater()
    controller.close()


def test_the_window_says_an_import_became_a_copy(window, tmp_path):
    plan = _plan()
    window.controller.repository.save(plan)
    path = _copy_of(plan, tmp_path)
    with patch(f"{MW}.PlainMessageBox.information") as info:
        window._open_project_path(path)
    info.assert_called_once()
    assert info.call_args[0][1] == "Imported with new ids"
    assert "so they were given new ids as the plan was stored" in info.call_args[0][2]
    assert window.controller.plan.name == "Copy of A"


def test_the_window_says_nothing_for_a_plain_import(window, tmp_path):
    path = tmp_path / "a.netplan"
    save_project(_plan(), path)
    with patch(f"{MW}.PlainMessageBox.information") as info:
        window._open_project_path(path)
    info.assert_not_called()


def test_a_newer_recent_project_keeps_its_place(window, tmp_path):
    """A newer file isn't broken: it opens after an update, so Open
    Recent says why and doesn't offer to drop it (review, #237)."""
    import json

    path = tmp_path / "newer.netplan"
    save_project(_plan(), path)
    doc = json.loads(path.read_text())
    doc["version"] = 99
    path.write_text(json.dumps(doc))
    with patch(f"{MW}.PlainMessageBox.warning") as warning, \
            patch.object(window, "_offer_to_forget") as offer:
        window._open_recent(path)
    offer.assert_not_called()
    assert warning.call_args[0][1] == "Newer project file"
    assert "format version 99" in warning.call_args[0][2]


# ------------------------------------------------------------ export project
def test_export_project_confirms_in_the_status_bar(window, tmp_path):
    target = tmp_path / "out.netplan"
    with patch(f"{MW}.QFileDialog.getSaveFileName", return_value=(str(target), "")):
        window._export_project()
    assert target.exists()
    assert window.statusBar().currentMessage().startswith("Exported ")
    assert "out.netplan" in window.statusBar().currentMessage()


def test_export_project_cancelled_says_nothing(window):
    with patch(f"{MW}.QFileDialog.getSaveFileName", return_value=("", "")):
        window._export_project()
    assert window.statusBar().currentMessage() == ""
