"""Desktop logout or shutdown with unsaved changes (#159).

Qt 6 has no fallback session management, so logging out never closes
the window through closeEvent; the window answers the application's
commitDataRequest instead. A real QSessionManager can't be built from
Python, so a stand-in records what the window asks of it.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMessageBox

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType
from netplanner.gui.main_window import MainWindow
from netplanner.persistence.repository import PlanRepository

MW = "netplanner.gui.main_window"
Button = QMessageBox.StandardButton


class FakeSessionManager:
    def __init__(self, interactive: bool):
        self.interactive = interactive
        self.calls: list[str] = []

    def allowsInteraction(self) -> bool:
        self.calls.append("allowsInteraction")
        return self.interactive

    def cancel(self) -> None:
        self.calls.append("cancel")

    def release(self) -> None:
        self.calls.append("release")


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    controller = AppController(repository=PlanRepository(db_path=tmp_path / "plans.db"))
    win = MainWindow(controller)
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    yield win
    win.close()
    controller.close()
    win.deleteLater()


def _saved(window) -> bool:
    return window.controller.plan.id in {
        p.plan_id for p in window.controller.repository.list_plans()}


def _logout(window, interactive: bool, *answers):
    manager = FakeSessionManager(interactive)
    with patch(f"{MW}.PlainMessageBox.question", side_effect=list(answers)) as asked:
        window._commit_data(manager)
    return manager, [c.args[1] for c in asked.call_args_list]


def test_the_window_listens_for_logout(window, app):
    # The signal takes only a real QSessionManager, so the connection is
    # checked by counting what listens to it.
    before = app.receivers(app.commitDataRequest)
    win = MainWindow(window.controller)
    assert app.receivers(app.commitDataRequest) == before + 1
    win.deleteLater()


def test_nothing_unsaved_asks_nothing(window):
    window._save()
    manager, asked = _logout(window, True)
    assert asked == [] and manager.calls == []


def test_save_saves_and_lets_the_logout_go_on(window):
    manager, asked = _logout(window, True, Button.Save)
    assert asked == ["Unsaved changes"]
    assert _saved(window) and not window.controller.has_unsaved_changes
    assert manager.calls == ["allowsInteraction", "release"]


def test_discard_lets_the_logout_go_on_unsaved(window):
    manager, _ = _logout(window, True, Button.Discard)
    assert not _saved(window)
    assert manager.calls == ["allowsInteraction", "release"]


def test_cancel_cancels_the_logout(window):
    manager, _ = _logout(window, True, Button.Cancel)
    assert not _saved(window)
    assert manager.calls == ["allowsInteraction", "cancel", "release"]


def test_a_failed_save_cancels_the_logout_and_says_why(window):
    with patch.object(window.controller, "save", side_effect=OSError("disk full")), \
         patch(f"{MW}.PlainMessageBox.critical") as told:
        manager, _ = _logout(window, True, Button.Save)
    assert manager.calls == ["allowsInteraction", "cancel", "release"]
    assert told.call_args.args[1] == "Not saved"
    assert "logout was cancelled" in told.call_args.args[2]


def test_with_no_one_to_ask_it_saves(window):
    manager, asked = _logout(window, False)
    assert asked == [] and _saved(window)
    assert manager.calls == ["allowsInteraction"]


def test_with_no_one_to_ask_a_failed_save_is_logged(window, caplog):
    with patch.object(window.controller, "save", side_effect=OSError("disk full")):
        manager, _ = _logout(window, False)
    assert "Couldn't save the plan at logout" in caplog.text
    assert manager.calls == ["allowsInteraction"]
