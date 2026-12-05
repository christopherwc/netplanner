"""A preferences write that doesn't reach the disk is logged and worded
for the window, rather than lost at exit without a word (#202)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtCore import QSettings

from netplanner.gui.app_settings import restrict_settings_file, write_problem
from netplanner.gui.recent_files import add_recent_file
from netplanner.gui.theme import Theme, save_theme

LOGGER = "netplanner.gui.app_settings"


def _store(path: Path) -> QSettings:
    return QSettings(str(path), QSettings.Format.IniFormat)


@pytest.fixture()
def blocked(tmp_path) -> Path:
    """A settings path QSettings can't write: a directory sits there."""
    target = tmp_path / "prefs.ini"
    target.mkdir()
    return target


def test_a_write_that_lands_is_no_problem(tmp_path, caplog):
    store = _store(tmp_path / "prefs.ini")
    store.setValue("k", "v")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restrict_settings_file(store) is True
    assert write_problem() is None
    assert not caplog.records


def test_a_write_that_fails_is_logged_and_worded(blocked, caplog):
    store = _store(blocked)
    store.setValue("k", "v")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restrict_settings_file(store) is False

    problem = write_problem()
    assert problem is not None
    assert problem.startswith(f"Preferences not saved to {store.fileName()}: ")
    assert "it couldn't be written" in problem
    assert "next time NetPlanner starts" in problem
    (record,) = [r for r in caplog.records if r.name == LOGGER]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == f"{problem} (QSettings status: AccessError)"


def test_the_settings_path_is_named_on_one_line(tmp_path):
    """A line break in a folder's name can't split the message (#202)."""
    target = tmp_path / "odd\nname" / "prefs.ini"
    target.mkdir(parents=True)  # a directory where the file should be
    store = _store(target)
    store.setValue("k", "v")
    restrict_settings_file(store)
    problem = write_problem()
    assert problem is not None
    assert "\n" not in problem
    assert "odd\\nname" in problem


def test_a_write_that_lands_after_one_that_failed_is_no_problem(tmp_path, blocked):
    """Each write gets its own outcome: QSettings keeps its first error, so
    a later good write must not be reported as failed (review, #202)."""
    failing = _store(blocked)
    failing.setValue("k", "v")
    restrict_settings_file(failing)
    assert write_problem() is not None

    good = _store(tmp_path / "other.ini")
    good.setValue("k", "v")
    assert restrict_settings_file(good) is True
    assert write_problem() is None


def test_a_settings_file_with_unreadable_lines_is_still_saved(tmp_path, caplog):
    """Qt reports FormatError for a line it can't read, but still writes
    the file, dropping the line: logged, not reported as unsaved."""
    path = tmp_path / "prefs.ini"
    path.write_bytes(b"[a\n\x00\x01garbage=\n[[[\nfoo\n")
    store = _store(path)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        save_theme(Theme.DARK, store)
    assert write_problem() is None
    if store.status() is QSettings.Status.FormatError:
        assert any("had lines that couldn't be read" in r.getMessage()
                   for r in caplog.records)
    assert _store(path).value("ui/theme") == "dark"


def test_saving_a_theme_or_a_recent_file_reports_a_failed_write(blocked, tmp_path, caplog):
    project = tmp_path / "a.netplan"
    project.write_text("{}")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        save_theme(Theme.DARK, _store(blocked))
        assert write_problem() is not None
        add_recent_file(project, _store(blocked))
        assert write_problem() is not None
    assert [r.name for r in caplog.records].count(LOGGER) == 2


def test_a_read_only_folder_is_reported(tmp_path, caplog):
    folder = tmp_path / "ro"
    folder.mkdir()
    store = _store(folder / "prefs.ini")
    folder.chmod(0o500)
    try:
        if os.access(folder, os.W_OK):  # running as root
            pytest.skip("this user can write to any folder")
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            save_theme(Theme.LIGHT, store)
        assert write_problem() is not None
    finally:
        folder.chmod(0o700)


# ------------------------------------------------------------- the window
@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def _window(app, store: QSettings, tmp_path):
    from netplanner.app.controller import AppController
    from netplanner.gui.main_window import MainWindow
    from netplanner.persistence.repository import PlanRepository

    controller = AppController(repository=PlanRepository(tmp_path / "plans.db"))
    return MainWindow(controller, settings=store), controller


def test_the_window_warns_once_when_preferences_are_not_saved(app, blocked, tmp_path):
    from unittest.mock import patch

    window, controller = _window(app, _store(blocked), tmp_path)
    try:
        with patch("netplanner.gui.main_window.PlainMessageBox.warning") as warning:
            window._set_theme(Theme.DARK)
            window._set_theme(Theme.LIGHT)
        warning.assert_called_once()
        assert warning.call_args[0][1] == "Preferences not saved"
        assert warning.call_args[0][2] == write_problem()
    finally:
        window.close()
        window.deleteLater()
        controller.close()


def test_the_window_says_nothing_when_preferences_are_saved(app, tmp_path):
    from unittest.mock import patch

    window, controller = _window(app, _store(tmp_path / "prefs.ini"), tmp_path)
    try:
        with patch("netplanner.gui.main_window.PlainMessageBox.warning") as warning:
            window._set_theme(Theme.DARK)
        warning.assert_not_called()
    finally:
        window.close()
        window.deleteLater()
        controller.close()
