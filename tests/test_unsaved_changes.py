"""#139: replacing or closing a plan with unsaved changes asks first.

The command stack marks where the plan was last saved; the plan has
unsaved changes whenever its top command differs, so undoing back to the
saved state counts as saved again. New plan, Open project, Open Recent
and closing the window ask to save, discard or cancel.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QMessageBox

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType
from netplanner.errors import PersistenceError

Button = QMessageBox.StandardButton
QUESTION = "netplanner.gui.main_window.PlainMessageBox.question"


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture()
def controller():
    return AppController(repository=MagicMock())


@pytest.fixture()
def window(app, controller, tmp_path):
    from netplanner.gui.main_window import MainWindow

    w = MainWindow(controller, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    yield w
    controller.commands.mark_clean()
    w.close()
    w.deleteLater()


def test_the_stack_knows_when_the_plan_matches_the_last_save(controller):
    assert not controller.has_unsaved_changes  # a fresh plan
    controller.add_device("a", DeviceType.SWITCH, 0, 0)
    assert controller.has_unsaved_changes
    controller.undo()
    assert not controller.has_unsaved_changes  # back where it started
    controller.redo()
    controller.save()
    assert not controller.has_unsaved_changes
    controller.undo()
    assert controller.has_unsaved_changes  # before the save
    controller.redo()
    assert not controller.has_unsaved_changes  # at the save again
    controller.undo()
    controller.add_device("b", DeviceType.SWITCH, 0, 0)
    assert controller.has_unsaved_changes  # the saved state can't come back
    controller.undo()
    assert controller.has_unsaved_changes


def test_a_new_or_opened_plan_starts_saved(controller, tmp_path):
    controller.add_device("a", DeviceType.SWITCH, 0, 0)
    controller.new_plan()
    assert not controller.has_unsaved_changes
    controller.add_device("a", DeviceType.SWITCH, 0, 0)
    path = tmp_path / "p.netplan"
    controller.export_project(path)
    controller.repository.stored_name.return_value = None
    controller.import_project(path)
    assert not controller.has_unsaved_changes


@pytest.mark.parametrize("answer, replaced", [
    (Button.Cancel, False), (Button.Discard, True), (Button.Save, True)])
def test_new_plan_asks_about_unsaved_changes(window, controller, answer, replaced):
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    with patch(QUESTION, return_value=answer) as question:
        window._new_plan()
    question.assert_called_once()
    assert question.call_args.args[1:2] == ("Unsaved changes", )
    assert (controller.plan.devices == []) is replaced
    assert controller.repository.save.called is (answer == Button.Save)


def test_no_question_when_nothing_is_unsaved(window, controller):
    with patch(QUESTION) as question:
        window._new_plan()
    question.assert_not_called()


def test_a_failed_save_keeps_the_plan(window, controller):
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    controller.repository.save.side_effect = PersistenceError("disk full")
    with patch(QUESTION, return_value=Button.Save), pytest.raises(PersistenceError):
        window._new_plan()
    assert [d.name for d in controller.plan.devices] == ["kept"]
    assert controller.has_unsaved_changes


def test_cancel_before_opening_skips_the_file_dialog(window, controller):
    from PyQt6.QtWidgets import QFileDialog

    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    with patch(QUESTION, return_value=Button.Cancel), patch.object(
            QFileDialog, "getOpenFileName") as dialog:
        window._import_project()
    dialog.assert_not_called()


def test_cancel_before_open_recent_opens_nothing(window, controller, tmp_path):
    from netplanner.gui.main_window import MainWindow

    path = tmp_path / "other.netplan"
    controller.export_project(path)
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    with patch(QUESTION, return_value=Button.Cancel), patch.object(
            MainWindow, "_open_project_path") as opened:
        window._open_recent(path)
    opened.assert_not_called()
    assert [d.name for d in controller.plan.devices] == ["kept"]


@pytest.mark.parametrize("answer, closes", [(Button.Cancel, False), (Button.Discard, True)])
def test_closing_a_shown_window_asks(window, controller, answer, closes):
    window.show()
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    with patch(QUESTION, return_value=answer) as question:
        window.close()
    question.assert_called_once()
    assert window.isVisible() is not closes


def test_closing_stays_open_when_the_save_fails(window, controller):
    window.show()
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    controller.repository.save.side_effect = PersistenceError("disk full")
    with patch(QUESTION, return_value=Button.Save), patch(
            "netplanner.gui.main_window.PlainMessageBox.critical") as critical:
        window.close()
    assert window.isVisible()
    critical.assert_called_once()
    assert critical.call_args.args[2].startswith(
        "Closing failed, so the window stays open:\n\ndisk full")


def test_a_window_never_shown_closes_without_asking(window, controller):
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    with patch(QUESTION) as question:
        window.close()
    question.assert_not_called()


def test_closing_stays_open_on_any_failure_while_saving(window, controller):
    """Not only a storage error: anything raised while saving keeps the
    window open, as an exception escaping closeEvent would abort the app."""
    window.show()
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    controller.repository.save.side_effect = ValueError("unexpected")
    with patch(QUESTION, return_value=Button.Save), patch(
            "netplanner.gui.main_window.PlainMessageBox.critical") as critical:
        window.close()
    assert window.isVisible()
    critical.assert_called_once()


def test_the_question_shows_the_plan_name_on_one_line(window, controller):
    """A name from a crafted file can't add lines to the question."""
    controller.rename_plan("Lab\nDiscard keeps them")
    with patch(QUESTION, return_value=Button.Cancel) as question:
        window._new_plan()
    text = question.call_args.args[2]
    assert "'Lab\\nDiscard keeps them'" in text
    assert text.count("\n") == 2  # only the question's own break


def test_renaming_a_config_reaches_the_plan_only_through_ok(app, controller):
    """The configs tab renamed the plan's own ConfigFile at once, even on
    Cancel, outside undo and the unsaved-changes tracking. It works on
    copies now: the plan changes only when OK commits the edit."""
    from netplanner.domain.entities import ConfigFile
    from netplanner.gui.dialogs import _ConfigsTab

    device = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    controller.edit_configs(device.id, [ConfigFile(filename="old.cfg", content="x")])
    controller.save()
    tab = _ConfigsTab(device)
    tab.table.selectRow(0)
    with patch("netplanner.gui.dialogs.QInputDialog.getText",
               return_value=("renamed.cfg", True)):
        tab._rename_selected()
    assert device.configs[0].filename == "old.cfg"  # Cancel would keep this
    assert not controller.has_unsaved_changes
    assert tab.result_configs() != device.configs  # so OK pushes an edit
    controller.edit_configs(device.id, tab.result_configs())
    assert device.configs[0].filename == "renamed.cfg"
    assert controller.has_unsaved_changes
    controller.undo()
    assert device.configs[0].filename == "old.cfg"
    tab.deleteLater()
