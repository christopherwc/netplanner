"""#202: what the catch-all dialogs and the name prompts say.

- The menu guard names the action, and shows a NetPlanner error as
  written; anything else keeps its class and says the app is still
  running but the action may not have finished.
- The dialogs name the log file only when one is open.
- A failed save on close gives the reason.
- A blank device name is refused with a word, not ignored.
"""

from __future__ import annotations

import logging
import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QMessageBox

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType
from netplanner.errors import CLOSING_NOTE, UNFINISHED_NOTE, ExportError, failure_text
from netplanner.gui.qtutil import PlainMessageBox
from netplanner.persistence.repository import PlanRepository

MW = "netplanner.gui.main_window"


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture()
def controller(tmp_path):
    c = AppController(repository=PlanRepository(tmp_path / "plans.db"))
    yield c
    c.close()


@pytest.fixture()
def window(app, controller, tmp_path):
    from netplanner.gui.main_window import MainWindow

    w = MainWindow(controller, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    yield w
    controller.commands.mark_clean()
    w.close()
    w.deleteLater()


# --------------------------------------------------------- failure_text
def test_a_netplanner_error_is_shown_as_written():
    text = failure_text(ExportError("Could not write out.pdf: disk full"), "Export PDF failed:",
                        "DETAILS")
    assert text == "Export PDF failed:\n\nCould not write out.pdf: disk full\n\nDETAILS"


def test_any_other_error_is_named_and_may_not_have_finished():
    text = failure_text(KeyError("x"), "Export PDF failed:", "DETAILS")
    assert text == f"Export PDF failed:\n\nKeyError: 'x'\n\n{UNFINISHED_NOTE}\n\nDETAILS"


# ------------------------------------------------------------ the log line
def test_details_name_the_open_log_file(tmp_path):
    from netplanner.log import active_log_file, details_text, setup_logging

    setup_logging(log_dir=tmp_path)
    try:
        assert active_log_file() == tmp_path / "netplanner.log"
        assert details_text() == f"Details were written to:\n{tmp_path / 'netplanner.log'}"
    finally:
        setup_logging(log_dir=tmp_path)  # leave one handler set up, as before


def test_details_say_when_no_log_file_is_open(tmp_path):
    from netplanner.log import active_log_file, details_text, setup_logging

    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the log folder should be")
    setup_logging(log_dir=blocked)
    try:
        assert active_log_file() is None
        assert details_text() == (
            "The log file couldn't be opened, so the details weren't saved; they went "
            "to the terminal NetPlanner was started from, if any.")
    finally:
        setup_logging(log_dir=tmp_path)


# -------------------------------------------------------------- the guard
@pytest.mark.parametrize(("text", "named"), [
    ("E&xport PDF…", "Export PDF"),
    ("&Save", "Save"),
    ("Rock && roll", "Rock & roll"),
])
def test_an_action_is_named_as_its_menu_reads(text, named):
    from netplanner.gui.main_window import _action_name

    assert _action_name(text) == named


def test_the_guard_names_the_action(window):
    def failing():
        raise ExportError("Could not write out.pdf: disk full")

    with patch.object(PlainMessageBox, "critical") as critical:
        window._action("E&xport PDF…", None, failing).trigger()
    text = critical.call_args.args[2]
    assert text.startswith("Export PDF failed:\n\nCould not write out.pdf: disk full\n\n")
    assert "ExportError" not in text
    assert UNFINISHED_NOTE not in text


def test_an_auto_layout_failure_names_its_menu(window, monkeypatch):
    monkeypatch.setattr(window, "_auto_layout",
                        lambda algorithm: (_ for _ in ()).throw(ExportError("no room")))
    menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "&Plan")
    layouts = next(a.menu() for a in menu.actions() if a.text() == "&Auto layout")
    with patch.object(PlainMessageBox, "critical") as critical:
        next(a for a in layouts.actions() if a.text() == "&Kamada-Kawai").trigger()
    assert critical.call_args.args[2].startswith("Auto layout (Kamada-Kawai) failed:")


def test_the_guard_says_an_unforeseen_error_may_have_stopped_partway(window):
    def failing():
        raise ZeroDivisionError("division by zero")

    with patch.object(PlainMessageBox, "critical") as critical:
        window._guarded(failing)()
    text = critical.call_args.args[2]
    assert text.startswith("That action failed:\n\nZeroDivisionError: division by zero\n\n")
    assert UNFINISHED_NOTE in text


def _hook_text(exc):
    import netplanner.main as main_mod

    try:
        raise exc
    except Exception as caught:
        exc_info = (type(caught), caught, caught.__traceback__)
    with patch("netplanner.gui.qtutil.PlainMessageBox.critical") as critical:
        main_mod._report_unhandled(*exc_info)
    return critical.call_args.args[2]


def test_the_hook_outside_the_event_loop_says_the_app_will_close(app, monkeypatch):
    """An error escaping main() itself, before app.exec() or in its
    cleanup, ends the process: the dialog mustn't say it is running."""
    monkeypatch.setattr("netplanner.main._event_loop_running", False)
    text = _hook_text(RuntimeError("close failed"))
    assert CLOSING_NOTE in text
    assert UNFINISHED_NOTE not in text


def test_the_hook_says_even_a_netplanner_error_may_have_stopped_partway(app, monkeypatch):
    monkeypatch.setattr("netplanner.main._event_loop_running", True)
    text = _hook_text(ExportError("Could not write out.pdf"))
    assert text.startswith("An unexpected error occurred:\n\nCould not write out.pdf\n\n")
    assert UNFINISHED_NOTE in text


def test_the_event_loop_flag_is_set_only_while_it_runs(app, monkeypatch):
    import sys

    import netplanner.main as main_mod

    seen = []
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr("netplanner.log.setup_logging", lambda *a, **k: None)
    monkeypatch.setattr("netplanner.app.controller.AppController.__init__",
                        lambda self, *a, **k: None)
    monkeypatch.setattr("netplanner.app.controller.AppController.close", lambda self: None)
    monkeypatch.setattr("netplanner.gui.main_window.MainWindow",
                        lambda controller: MagicMock())
    fake_app = MagicMock()
    fake_app.exec.side_effect = lambda: seen.append(main_mod._event_loop_running) or 0
    monkeypatch.setattr("PyQt6.QtWidgets.QApplication", lambda *a: fake_app)
    assert main_mod.main() == 0
    assert seen == [True]
    assert main_mod._event_loop_running is False


def test_the_unhandled_error_hook_says_the_app_is_still_running(app, monkeypatch):
    import netplanner.main as main_mod

    monkeypatch.setattr("netplanner.main._event_loop_running", True)
    try:
        raise RuntimeError("canvas failed")
    except RuntimeError as exc:
        exc_info = (type(exc), exc, exc.__traceback__)
    with patch("netplanner.gui.qtutil.PlainMessageBox.critical") as critical:
        main_mod._report_unhandled(*exc_info)
    text = critical.call_args.args[2]
    assert text.startswith("An unexpected error occurred:\n\nRuntimeError: canvas failed\n\n")
    assert UNFINISHED_NOTE in text


# ------------------------------------------------------- saving on close
def test_a_failed_save_on_close_gives_the_reason(window, controller):
    from PyQt6.QtGui import QCloseEvent
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.errors import PersistenceError

    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    window.show()
    event = QCloseEvent()
    with patch.object(PlainMessageBox, "question", return_value=QMessageBox.StandardButton.Save), \
            patch.object(controller, "save", side_effect=PersistenceError("database is locked")), \
            patch.object(PlainMessageBox, "critical") as critical:
        window.closeEvent(event)
    assert not event.isAccepted()
    text = critical.call_args.args[2]
    assert text.startswith(
        "Closing failed, so the window stays open:\n\ndatabase is locked\n\n")
    window.hide()


# ------------------------------------------------------------- startup
def test_the_startup_failure_dialog_says_where_the_details_went(app, monkeypatch):
    import sys

    import netplanner.main as main_mod

    # main() installs its excepthook; put the suite's back afterwards, or a
    # later failing slot would open an unanswered dialog and hang the run.
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr("netplanner.log.setup_logging", lambda *a, **k: None)
    monkeypatch.setattr("netplanner.app.controller.AppController.__init__",
                        lambda self, *a, **k: (_ for _ in ()).throw(OSError("read-only")))
    monkeypatch.setattr("PyQt6.QtWidgets.QApplication", lambda *a: QApplication.instance())
    monkeypatch.setattr("netplanner.log.details_text", lambda: "WHERE THE DETAILS WENT")
    with patch("netplanner.gui.qtutil.PlainMessageBox.critical") as critical:
        assert main_mod.main() == 1
    text = critical.call_args.args[2]
    assert text.startswith("OSError: read-only\n\nWHERE THE DETAILS WENT")


# ------------------------------------------------------------ name prompts
def _ask(controller, answers):
    from netplanner.gui.canvas import _ask_free_name

    with patch("netplanner.gui.canvas.QInputDialog.getText", side_effect=answers) as prompt, \
            patch("netplanner.gui.canvas.PlainMessageBox.warning") as warning:
        name = _ask_free_name(controller, "New device", "")
    return name, prompt, warning


@pytest.mark.parametrize("blank", ["", "   "])
def test_a_blank_name_is_refused_and_asked_again(app, controller, blank):
    name, prompt, warning = _ask(controller, [(blank, True), ("cam-1", True)])
    assert name == "cam-1"
    assert prompt.call_count == 2
    warning.assert_called_once()
    assert warning.call_args.args[1:] == (
        "Name needed", "A device needs a name. Type one, or press Cancel.")


def test_cancel_after_a_blank_name_still_cancels(app, controller):
    name, _prompt, warning = _ask(controller, [("", True), ("", False)])
    assert name == ""
    warning.assert_called_once()


def test_renaming_a_device_to_blank_keeps_its_name(app, controller):
    from netplanner.gui.canvas import _ask_free_name

    device = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    with patch("netplanner.gui.canvas.QInputDialog.getText",
               side_effect=[("  ", True), ("sw1", False)]) as prompt, \
            patch("netplanner.gui.canvas.PlainMessageBox.warning") as warning:
        assert _ask_free_name(controller, "Rename device", device.name,
                              except_id=device.id) == ""
    warning.assert_called_once()
    # Asked again with the name it had, not a blank field (review, #202).
    assert prompt.call_args_list[1].kwargs["text"] == "sw1"
    assert controller.plan.get_device(device.id).name == "sw1"


# ----------------------------------------------------------- log levels
def test_a_recent_project_that_wont_open_is_logged_once_as_a_warning(window, tmp_path, caplog):
    path = tmp_path / "broken.netplan"
    path.write_text("{not json")
    with caplog.at_level(logging.INFO, logger="netplanner"), \
            patch.object(PlainMessageBox, "question",
                         return_value=QMessageBox.StandardButton.No):
        window._open_recent(path)
    serious = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(serious) == 1 and serious[0].name == "netplanner.persistence.project_file"
    assert any(r.levelno == logging.INFO and "offering to remove it" in r.getMessage()
               for r in caplog.records)
