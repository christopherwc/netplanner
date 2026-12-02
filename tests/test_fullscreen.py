"""Full screen, and a window that fits the screen it is on (issue #151).

Two faults kept NetPlanner out of full screen. Nothing in the app could
enter it: no menu entry, and F11 did nothing. And the Palette dock laid
its ~28 buttons out in an unscrolled column, so the main window's
minimum height (about 1,200 to 1,260 px depending on platform) was
taller than ordinary screens. A compositor then can't fit the window to
the monitor, and when full screen is forced the bottom of the palette is
clipped off-screen.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyleFactory,
)

from netplanner.app.controller import AppController

# The smallest common laptop panel. The window, menu bar and title
# included, has to fit inside it.
SMALL_SCREEN_HEIGHT = 768


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    yield existing or QApplication([])


@pytest.fixture()
def window(app):
    from netplanner.gui.main_window import MainWindow

    win = MainWindow(AppController(repository=MagicMock()))
    yield win
    win.showNormal()
    win.close()
    win.deleteLater()


def _view_action(window, text):
    view = next(m.menu() for m in window.menuBar().actions() if m.text() == "&View")
    return next(a for a in view.actions() if a.text() == text)


def test_the_window_fits_a_small_screen(window):
    """Regression: the palette forced a minimum height of ~1,200 px."""
    assert window.minimumSizeHint().height() < SMALL_SCREEN_HEIGHT
    assert window.palette_dock.minimumSizeHint().height() < SMALL_SCREEN_HEIGHT // 2


def test_the_palette_scrolls_instead_of_growing(window):
    scroll = window.palette_dock.widget()
    assert isinstance(scroll, QScrollArea)
    assert scroll.widgetResizable()
    # Every tool is still there, only now inside the scroll area.
    texts = [b.text() for b in window.palette_dock.findChildren(QPushButton)]
    assert any("Router" in t for t in texts)
    assert any("Site" in t for t in texts)


def _assert_buttons_fit(window):
    """The column, margins and widest button included, fits beside the
    bar at the current style's sizes."""
    scroll = window.palette_dock.widget()
    bar = scroll.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, scroll)
    widest = max(
        b.minimumSizeHint().width() for b in window.palette_dock.findChildren(QPushButton)
    )
    assert scroll.minimumWidth() - bar >= widest
    assert scroll.minimumWidth() >= scroll.widget().minimumSizeHint().width() + bar


def test_the_palette_is_wide_enough_for_its_buttons_and_a_scrollbar(window):
    """No horizontal scrolling, so the vertical bar must not squeeze the
    buttons below the width their labels need."""
    _assert_buttons_fit(window)


def test_the_palette_width_follows_a_style_change(app, window):
    """Review: the width was fixed once, so a theme switch (which calls
    setStyle) to a style with wider buttons or bars clipped them."""
    original = app.style().name()
    try:
        app.setStyle(QStyleFactory.create("Windows"))
        _assert_buttons_fit(window)
    finally:
        app.setStyle(QStyleFactory.create(original))


def test_view_menu_offers_full_screen_with_the_standard_shortcut(window):
    action = _view_action(window, "&Full Screen")
    assert action.isCheckable()
    assert not action.isChecked()
    keys = [k.toString() for k in action.shortcuts()]
    assert "F11" in keys  # Linux, as CI and the offscreen platform report it
    assert keys == [
        k.toString() for k in QKeySequence.keyBindings(QKeySequence.StandardKey.FullScreen)
    ]


def test_full_screen_falls_back_to_f11_when_the_platform_binds_nothing():
    """Review: some desktops (KDE without its platform theme) bind no
    full-screen key, which left the action with no shortcut at all."""
    from netplanner.gui import main_window

    with patch.object(main_window.QKeySequence, "keyBindings", return_value=[]):
        keys = main_window.full_screen_shortcuts()
    assert [k.toString() for k in keys] == ["F11"]


def test_full_screen_action_toggles_the_window(window):
    action = _view_action(window, "&Full Screen")
    window.show()

    action.trigger()
    assert window.isFullScreen()
    assert action.isChecked()

    action.trigger()
    assert not window.isFullScreen()
    assert not action.isChecked()


def test_full_screen_check_follows_state_changes_made_elsewhere(window):
    """The window manager or a keyboard shortcut outside the menu can
    leave full screen; the menu's tick must not go stale."""
    action = _view_action(window, "&Full Screen")
    window.showFullScreen()
    assert action.isChecked()
    window.showNormal()
    assert not action.isChecked()
