"""Tests for the light/dark/system theme.

Every test drives QSettings through an explicit .ini file under
tmp_path, never the real per-user config Qt would otherwise write to
under $HOME/.config — the same reason setup_logging() takes a log_dir
in test_logging.py.
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from netplanner.gui.theme import (
    SystemDefaults,
    Theme,
    apply_theme,
    capture_system_defaults,
    load_saved_theme,
    save_theme,
)


@pytest.fixture(scope="module")
def app():
    """One QApplication for the module; Qt forbids more than one."""
    existing = QApplication.instance()
    yield existing or QApplication([])


@pytest.fixture()
def settings(tmp_path):
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    yield store
    store.clear()


# ------------------------------------------------------------- persistence
def test_default_theme_is_system_when_nothing_saved(settings):
    assert load_saved_theme(settings) is Theme.SYSTEM


def test_saved_theme_round_trips(settings):
    save_theme(Theme.DARK, settings)
    assert load_saved_theme(settings) is Theme.DARK

    save_theme(Theme.LIGHT, settings)
    assert load_saved_theme(settings) is Theme.LIGHT


def test_a_settings_file_with_an_unknown_value_falls_back_to_system(settings):
    """A future version's theme name, or a hand-edited file — anything
    that is not one of the three known strings must not crash startup."""
    settings.setValue("ui/theme", "solarized")
    assert load_saved_theme(settings) is Theme.SYSTEM


def test_a_non_string_stored_value_falls_back_to_system(settings):
    settings.setValue("ui/theme", 12345)
    assert load_saved_theme(settings) is Theme.SYSTEM


# ----------------------------------------------------------------- palette
def test_capture_system_defaults_snapshots_current_style_and_palette(app):
    defaults = capture_system_defaults(app)
    assert isinstance(defaults, SystemDefaults)
    assert defaults.style_name == app.style().objectName()


def test_light_and_dark_palettes_differ(app):
    """restore_app_theme (conftest) resets the app's palette afterward."""
    defaults = capture_system_defaults(app)
    apply_theme(app, Theme.LIGHT, defaults)
    light_base = app.palette().base().color()
    apply_theme(app, Theme.DARK, defaults)
    dark_base = app.palette().base().color()
    assert light_base != dark_base
    # Dark mode's Base color must actually be dark, not a token swap.
    assert dark_base.lightness() < light_base.lightness()


def test_dark_palette_defines_a_dimmer_disabled_text_color(app):
    from PyQt6.QtGui import QPalette

    from netplanner.gui.theme import _dark_palette

    palette = _dark_palette()
    enabled = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Text)
    disabled = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
    assert disabled != enabled


def test_system_restores_the_captured_defaults(app):
    """Round-tripping through Light and Dark must land back on exactly
    what was there before either was ever applied."""
    defaults = capture_system_defaults(app)
    original_style = app.style().objectName()
    original_base = app.palette().base().color()
    apply_theme(app, Theme.DARK, defaults)
    apply_theme(app, Theme.LIGHT, defaults)
    apply_theme(app, Theme.SYSTEM, defaults)
    assert app.style().objectName() == original_style
    assert app.palette().base().color() == original_base


def _contrast(a, b) -> float:
    """WCAG contrast ratio between two QColors."""
    def lum(c):
        def ch(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * ch(c.red()) + 0.7152 * ch(c.green()) + 0.0722 * ch(c.blue())
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_muted_text_is_readable_in_both_themes(app):
    """Regression: palette section headings were a hardcoded #666, which
    is near-invisible on the dark theme's #353535 window."""
    from PyQt6.QtGui import QPalette

    from netplanner.gui.theme import _dark_palette, _light_palette

    for palette in (_light_palette(), _dark_palette()):
        muted = palette.color(QPalette.ColorRole.PlaceholderText)
        window = palette.color(QPalette.ColorRole.Window)
        assert _contrast(muted, window) >= 4.5


def test_palette_headings_take_their_color_from_the_theme(app):
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QLabel

    from netplanner.gui.palette import EquipmentPalette

    dock = EquipmentPalette()
    headings = [
        label for label in dock.findChildren(QLabel)
        if label.text() in {"Equipment", "Security & Life Safety", "Connections", "Annotations"}
    ]
    assert len(headings) == 4
    for label in headings:
        assert label.foregroundRole() == QPalette.ColorRole.PlaceholderText
        assert label.styleSheet() == ""  # a stylesheet color would override the role
        assert label.font().bold()
    dock.close()
    dock.deleteLater()


def test_cable_buttons_stay_readable_in_both_themes(app):
    """Copper's #444444 label was about 1.2:1 on the dark theme's buttons
    (issue #173). Measured against the pixels the style really paints,
    in every state a button is drawn in, every label is at least 4.5:1 on
    each theme, and follows a theme switch."""
    import re

    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor

    from netplanner.gui.palette import (
        _PROBE_STATES,
        EquipmentPalette,
        _luminance,
        contrast_ratio,
    )

    defaults = capture_system_defaults(app)
    dock = EquipmentPalette()
    dock.resize(320, 1400)
    for theme in (Theme.DARK, Theme.LIGHT, Theme.SYSTEM, Theme.DARK):
        apply_theme(app, theme, defaults)  # the dock hears PaletteChange
        app.processEvents()
        for btn, _cable in dock._link_buttons:
            idle, on = re.findall(r"color: (#[0-9a-f]{6})", btn.styleSheet())
            btn.setAttribute(Qt.WidgetAttribute.WA_Hover)
            for checked, hovered, down in _PROBE_STATES:
                btn.setChecked(checked)
                btn.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, hovered)
                btn.setDown(down)
                image = btn.grab().toImage()
                # The label is left-aligned, so the right third is all button.
                shades = [
                    image.pixelColor(x, y)
                    for x in range(image.width() * 2 // 3, image.width() - 6, 3)
                    for y in range(6, image.height() - 6, 3)
                ]
                label = QColor(on if checked else idle)
                for shade in (min(shades, key=_luminance), max(shades, key=_luminance)):
                    assert contrast_ratio(label, shade) >= 4.5, (theme, btn.text(), checked)
            btn.setDown(False)
            btn.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
        dock._select_btn.setChecked(True)  # the group is exclusive: re-arm Select
    dock.close()
    dock.deleteLater()


def test_readable_color_keeps_a_readable_colour_and_picks_the_best_when_none_reads():
    from PyQt6.QtGui import QColor

    from netplanner.gui.palette import readable_color

    white, black, grey = QColor("#ffffff"), QColor("#000000"), QColor("#777777")
    assert readable_color(black, [white], black) == black  # already fine: unchanged
    # #777777 falls just short of 4.5:1 on white and further on #dddddd,
    # so it is darkened until it reads on both backgrounds.
    from netplanner.gui.palette import contrast_ratio

    darkened = readable_color(grey, [white, QColor("#dddddd")], black)
    assert darkened != grey
    assert min(contrast_ratio(darkened, bg) for bg in (white, QColor("#dddddd"))) >= 4.5
    # Nothing reaches 4.5:1 on both blue and white; the best is kept
    # rather than the theme text, which may read worst of all.
    accent = QColor("#005fb8")
    best = readable_color(QColor("#1a73e8"), [accent, white], black)
    assert best == black
    assert readable_color(grey, [grey], grey) == black  # 4.7:1 beats white's 4.5:1


def test_painted_backgrounds_fall_back_to_the_palette_when_nothing_is_opaque(app):
    """A style that paints the button transparent leaves nothing to
    sample; the palette's Button colour is used instead."""
    from unittest.mock import patch

    from PyQt6.QtGui import QColor, QPalette, QPixmap
    from PyQt6.QtWidgets import QPushButton

    from netplanner.gui.palette import painted_button_backgrounds
    from netplanner.gui.theme import _dark_palette

    clear = QPixmap(160, 32)
    clear.fill(QColor(0, 0, 0, 0))
    palette = _dark_palette()
    with patch.object(QPushButton, "grab", return_value=clear):
        idle, checked = painted_button_backgrounds(palette)
    button = palette.color(QPalette.ColorRole.Button)
    assert idle == checked == [button]


def test_painted_backgrounds_cover_the_checked_and_inactive_states(app):
    """The checked fill is measured on its own, and a palette that dims
    inactive windows is probed in its inactive colours too."""
    from PyQt6.QtGui import QColor, QPalette

    from netplanner.gui.palette import _luminance, painted_button_backgrounds
    from netplanner.gui.theme import _light_palette

    defaults = capture_system_defaults(app)
    apply_theme(app, Theme.LIGHT, defaults)
    palette = _light_palette()
    _idle, checked = painted_button_backgrounds(palette)
    assert max(_luminance(c) for c in checked) < _luminance(QColor("#f0f0f0"))  # darker
    palette.setColor(QPalette.ColorGroup.Inactive, QPalette.ColorRole.Button, QColor("#202020"))
    dimmed_idle, _checked = painted_button_backgrounds(palette)
    assert min(_luminance(c) for c in dimmed_idle) < _luminance(QColor("#808080"))


def test_no_gui_text_hardcodes_a_gray():
    """Follow-up to #52: every muted label goes through qtutil.mute(), so
    none is left at a gray that disappears on the dark theme."""
    import re
    from pathlib import Path

    import netplanner.gui as gui

    offenders = [
        f"{path.name}:{n}"
        for path in Path(gui.__file__).parent.glob("*.py")
        if path.name != "qtutil.py"  # its docstring quotes the old style
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if re.search(r"setStyleSheet\(.*color:\s*#[0-9a-fA-F]", line)
    ]
    assert offenders == []


def test_mute_follows_the_theme_and_sets_size_by_font(app):
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QLabel

    from netplanner.gui.qtutil import mute

    label = mute(QLabel("hint"), pixel_size=10)
    assert label.foregroundRole() == QPalette.ColorRole.PlaceholderText
    assert label.font().pixelSize() == 10
    assert label.styleSheet() == ""
    assert mute(QLabel("default")).font().pixelSize() == 11


def test_only_palette_and_style_changes_restyle_the_cable_buttons(app):
    from unittest.mock import patch

    from PyQt6.QtCore import QEvent

    from netplanner.gui.palette import EquipmentPalette

    dock = EquipmentPalette()
    with patch.object(EquipmentPalette, "_style_link_buttons") as restyle:
        dock.changeEvent(QEvent(QEvent.Type.FontChange))
        restyle.assert_not_called()
        dock.changeEvent(QEvent(QEvent.Type.StyleChange))
        restyle.assert_called_once()
    dock.close()
    dock.deleteLater()
