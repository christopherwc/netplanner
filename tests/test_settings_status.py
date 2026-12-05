"""A preferences write that doesn't reach the disk is logged and worded
for the window, rather than lost at exit without a word (#202)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtCore import QSettings

from netplanner.gui.app_settings import restrict_settings_file, settings_problem
from netplanner.gui.recent_files import add_recent_file
from netplanner.gui.theme import Theme, save_theme

LOGGER = "netplanner.gui.app_settings"


def _store(path: Path) -> QSettings:
    return QSettings(str(path), QSettings.Format.IniFormat)


@pytest.fixture()
def unwritable(tmp_path) -> QSettings:
    """A settings file QSettings can't write: a directory sits at its path."""
    target = tmp_path / "prefs.ini"
    target.mkdir()
    return _store(target)


def test_a_write_that_lands_is_no_problem(tmp_path, caplog):
    store = _store(tmp_path / "prefs.ini")
    store.setValue("k", "v")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restrict_settings_file(store) is True
    assert settings_problem(store) is None
    assert not caplog.records


def test_a_write_that_fails_is_logged_and_worded(unwritable, caplog):
    unwritable.setValue("k", "v")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        assert restrict_settings_file(unwritable) is False

    problem = settings_problem(unwritable)
    assert problem is not None
    assert problem.startswith(f"Preferences not saved to {unwritable.fileName()}: ")
    assert "it couldn't be written" in problem
    assert "next time NetPlanner starts" in problem
    (record,) = [r for r in caplog.records if r.name == LOGGER]
    assert record.levelno == logging.WARNING
    assert record.getMessage() == f"{problem} (QSettings status: AccessError)"


def test_a_settings_file_that_cant_be_read_says_so():
    store = MagicMock()
    store.status.return_value = QSettings.Status.FormatError
    store.fileName.return_value = "prefs.ini"
    problem = settings_problem(store)
    assert problem is not None
    assert problem.startswith("Preferences not saved to prefs.ini: it couldn't be read.")


def test_saving_a_theme_or_a_recent_file_reports_a_failed_write(unwritable, tmp_path, caplog):
    project = tmp_path / "a.netplan"
    project.write_text("{}")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        save_theme(Theme.DARK, unwritable)
        add_recent_file(project, unwritable)
    assert [r.name for r in caplog.records].count(LOGGER) == 2
    assert settings_problem(unwritable) is not None


def test_a_read_only_folder_is_reported(tmp_path, caplog):
    folder = tmp_path / "ro"
    folder.mkdir()
    store = _store(folder / "prefs.ini")
    folder.chmod(0o500)
    try:
        if os.access(folder, os.W_OK):  # pragma: no cover - running as root
            pytest.skip("this user can write to any folder")
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            save_theme(Theme.LIGHT, store)
        assert settings_problem(store) is not None
    finally:
        folder.chmod(0o700)
