"""#202: Undo and Redo are enabled only when there is something to undo
or redo, whichever way the edit reached the history."""

from __future__ import annotations

import gc
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from netplanner.app.commands import CommandStack
from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType
from netplanner.persistence.repository import PlanRepository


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


def _enabled(window) -> tuple[bool, bool]:
    return window._undo_action.isEnabled(), window._redo_action.isEnabled()


# ------------------------------------------------------------ CommandStack
class _Noop:
    description = "noop"

    def execute(self) -> None:
        pass

    def undo(self) -> None:
        pass


def test_the_stack_reports_each_push_undo_and_redo():
    stack = CommandStack()
    calls: list[tuple[bool, bool]] = []
    stack.on_change = lambda: calls.append((stack.can_undo, stack.can_redo))

    stack.undo()  # nothing to undo: nothing changed, nothing reported
    stack.redo()
    stack.push(_Noop())
    stack.undo()
    stack.redo()

    assert calls == [(True, False), (False, True), (True, False)]


def test_a_stack_without_a_listener_still_works():
    stack = CommandStack()
    stack.push(_Noop())
    stack.undo()
    assert stack.can_redo


def test_the_controller_reports_a_replaced_history(controller):
    calls: list[bool] = []
    controller.on_commands_changed = lambda: calls.append(controller.commands.can_undo)
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    controller.new_plan()
    assert calls == [True, False]


# ------------------------------------------------------------- the window
def test_a_fresh_plan_has_nothing_to_undo_or_redo(window):
    assert _enabled(window) == (False, False)


def test_the_actions_follow_edits_made_outside_the_menus(window, controller):
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)  # as the canvas does
    assert _enabled(window) == (True, False)

    window._undo()
    assert _enabled(window) == (False, True)

    window._redo()
    assert _enabled(window) == (True, False)


def test_starting_a_new_plan_clears_both(window, controller):
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    window._undo()
    controller.new_plan()
    assert _enabled(window) == (False, False)


def test_a_closed_window_is_no_longer_told(app, controller, tmp_path):
    from netplanner.gui.main_window import MainWindow

    w = MainWindow(controller, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    w.close()
    w.deleteLater()
    QApplication.sendPostedEvents(None, 0)
    del w
    gc.collect()
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)  # must not raise
    assert controller.commands.can_undo
