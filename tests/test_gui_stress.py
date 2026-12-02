"""Phase 1: a regression guard for the PyQt6 GC/segfault class of bugs (#23).

Issue #23 was an intermittent native crash: Python's cyclic collector
reached a reference cycle between a closure and a live Qt object at an
unsafe moment. The fix resolves `self` through weakrefs, and the suite
collects only at safe points (conftest.py). These tests build and tear
down the whole main window many times, with a plan loaded and the menus,
docks and canvas exercised, and check after every round that each window
and dock was freed by refcounting alone: a cycle left anywhere would keep
one alive, the shape #23 needed to crash. One test also runs with the
collector on a hair trigger while windows are live, the conditions the
crash happened under.
"""

from __future__ import annotations

import gc
import os
import weakref
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QSettings
from PyQt6.QtWidgets import QApplication

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType, LinkType

ROUNDS = 25


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


def _controller() -> AppController:
    """A plan with something of everything the window draws."""
    c = AppController(repository=MagicMock())
    sw = c.add_device("sw1", DeviceType.SWITCH, 0, 0)
    rtr = c.add_device("rtr1", DeviceType.ROUTER, 400, 0)
    c.add_device("fw1", DeviceType.FIREWALL, 200, 300)
    c.add_link(sw.id, rtr.id, LinkType.FIBER,
               a_interface_id=sw.interfaces[0].id, b_interface_id=rtr.interfaces[0].id)
    c.add_site("Hall", -50, -50)
    c.add_textbox("note", 100, 200)
    return c


def _no_error_dialog(parent, title, text, *args, **kwargs):
    """A guarded action that fails shows a modal box nobody can close
    offscreen, so the test would hang; fail it at once instead."""
    raise AssertionError(f"a menu action failed: {text}")


def _round(app, settings) -> list[weakref.ref]:
    """Build a window, exercise it, tear it down; weakrefs to what it held."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.theme import Theme

    window = MainWindow(_controller(), settings=settings)
    window.show()
    for theme in (Theme.DARK, Theme.LIGHT):
        window._theme_actions[theme].trigger()
    window._populate_recent_menu()
    for menu in window.menuBar().findChildren(type(window._recent_menu)):
        menu.aboutToShow.emit()
    window.canvas.refresh()  # rebuild every item from the plan
    for item in window.canvas.scene().items():
        item.setSelected(True)  # selection drives the properties panel
    window.vlan_panel.refresh()
    app.processEvents()
    gc.collect()  # while everything is live: the moment #23 crashed in

    refs = [weakref.ref(o) for o in (window, window.canvas, window.palette_dock,
                                     window.vlan_panel, window.properties_panel)]
    window.controller.commands.mark_clean()  # no unsaved-changes question (#139)
    window.close()
    window.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    del window
    return refs


@pytest.fixture(autouse=True)
def fail_fast_on_error_dialogs(monkeypatch):
    from netplanner.gui import main_window

    monkeypatch.setattr(main_window.PlainMessageBox, "critical", _no_error_dialog)


def test_building_and_tearing_down_the_window_leaves_nothing_behind(app, tmp_path):
    """Every round's window and docks are freed by refcounting alone (no
    collection in between), and the top-level widget count doesn't grow."""
    assert not gc.isenabled()  # conftest's disable_automatic_gc is in effect
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    baseline = len(QApplication.topLevelWidgets())
    for i in range(ROUNDS):
        refs = _round(app, settings)
        alive = [r() for r in refs if r() is not None]
        assert not alive, f"round {i}: {[type(o).__name__ for o in alive]} survived teardown"
        gc.collect()  # between rounds, after teardown: must find nothing to crash on
    assert len(QApplication.topLevelWidgets()) <= baseline


def test_windows_survive_the_collector_running_constantly(app, tmp_path):
    """The crash needed the collector to run at an unlucky moment; with its
    threshold at 1 it runs at nearly every allocation, through every
    build, use and teardown."""
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    thresholds, was_enabled = gc.get_threshold(), gc.isenabled()
    gc.set_threshold(1, 1, 1)
    gc.enable()
    try:
        for i in range(ROUNDS // 5):
            refs = _round(app, settings)
            gc.collect()
            alive = [r() for r in refs if r() is not None]
            assert not alive, f"round {i}: {[type(o).__name__ for o in alive]} survived"
    finally:
        if not was_enabled:
            gc.disable()
        gc.set_threshold(*thresholds)


def test_a_guarded_slot_whose_object_has_gone_does_nothing(app, tmp_path):
    """_guarded holds another object's bound method weakly: once that
    object is gone, triggering the action is a no-op, not a crash."""
    from netplanner.gui.main_window import MainWindow

    class Target:
        calls = 0

        def act(self):
            Target.calls += 1

    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    window = MainWindow(_controller(), settings=settings)
    try:
        target = Target()
        wrapper = window._guarded(target.act)
        assert wrapper.__name__ == "act"
        wrapper()
        assert Target.calls == 1
        del target
        assert wrapper() is None
        assert Target.calls == 1
        assert window._guarded(window.close)  # a Qt built-in is held as before

        class Slotted:  # no __weakref__: its bound methods can't be held weakly
            __slots__ = ()

            def act(self):
                return "ran"

        held = window._guarded(Slotted().act)
        held()  # held strongly instead, so it still runs
    finally:
        window.close()
        window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
