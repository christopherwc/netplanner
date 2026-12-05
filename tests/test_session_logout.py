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
    win.show()  # only a window on screen answers, as only one asks on close
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    yield win
    win.hide()  # closing here mustn't ask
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
    assert told.call_args.args[1] == "Logout stopped"
    assert "asked to stop the logout" in told.call_args.args[2]


def test_with_no_one_to_ask_it_saves(window):
    manager, asked = _logout(window, False)
    assert asked == [] and _saved(window)
    assert manager.calls == ["allowsInteraction"]


def test_with_no_one_to_ask_a_failed_save_is_logged(window, caplog):
    with patch.object(window.controller, "save", side_effect=OSError("disk full")):
        manager, _ = _logout(window, False)
    assert "Couldn't save the plan as the desktop session ends" in caplog.text
    assert manager.calls == ["allowsInteraction"]


def _close_asks(window) -> list[str]:
    with patch(f"{MW}.PlainMessageBox.question", return_value=Button.Cancel) as asked:
        window.close()
    return [c.args[1] for c in asked.call_args_list]


def test_after_discard_the_close_as_the_session_ends_doesnt_ask_again(window):
    """Review: the session quits the app after a logout goes on, closing
    the window; asking again there could refuse a logout already agreed."""
    _logout(window, True, Button.Discard)
    assert _close_asks(window) == [] and not window.isVisible()


def test_after_an_automatic_save_the_close_doesnt_ask_either(window):
    with patch.object(window.controller, "save", side_effect=OSError("disk full")):
        _logout(window, False)
    assert _close_asks(window) == []


def test_an_edit_after_the_logout_was_answered_asks_again(window):
    """The logout was stopped elsewhere and the user went on working."""
    _logout(window, True, Button.Discard)
    window.controller.add_device("sw2", DeviceType.SWITCH, 200, 0)
    assert _close_asks(window) == ["Unsaved changes"]
    assert window.isVisible()


def test_a_cancelled_logout_still_asks_on_close(window):
    _logout(window, True, Button.Cancel)
    assert _close_asks(window) == ["Unsaved changes"]


def test_a_window_not_on_screen_doesnt_answer(window):
    window.hide()
    manager, asked = _logout(window, False)
    assert asked == [] and manager.calls == [] and not _saved(window)


def test_with_a_dialog_open_the_logout_is_asked_to_wait(window, app):
    with patch.object(app, "activeModalWidget", return_value=window):
        manager, asked = _logout(window, True)
    assert asked == [] and not _saved(window)
    assert manager.calls == ["allowsInteraction", "cancel", "release"]
