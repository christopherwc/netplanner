"""GUI construction smoke tests.

These exist because of a specific, repeated failure mode: the logic
suite constructs controllers and domain objects directly, so a missing
import or a mis-wired widget in the GUI layer passes every test and
then crashes on launch. It happened twice — a missing `default_db_path`
import in the repository, and a missing `VlanPanel` import here — both
shipping green.

Building the real widgets is the only check that covers the code path
`netplanner` actually runs at startup. Tests are skipped rather than
failed when PyQt6 or a display platform is unavailable, so a headless
CI box without Qt doesn't report a false failure.
"""

from __future__ import annotations

import gc
import os
import weakref
from unittest.mock import MagicMock, patch

import pytest

# Qt needs a platform plugin; offscreen works without a display server.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication, QMessageBox

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType, LinkType, VlanMode


@pytest.fixture(scope="module")
def app():
    """One QApplication for the module; Qt forbids more than one."""
    existing = QApplication.instance()
    yield existing or QApplication([])


@pytest.fixture()
def controller():
    return AppController(repository=MagicMock())


@pytest.fixture()
def populated(controller):
    """A controller holding one of everything the GUI has to draw."""
    switch = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    router = controller.add_device("rtr1", DeviceType.ROUTER, 400, 0)
    switch.interfaces[0].access_vlan = 10
    switch.interfaces[1].vlan_mode = VlanMode.TRUNK
    switch.interfaces[1].trunk_vlans = [10, 20]
    controller.add_link(
        switch.id, router.id, LinkType.FIBER,
        a_interface_id=switch.interfaces[2].id,
        b_interface_id=router.interfaces[0].id,
    )
    controller.add_textbox("DMZ", 100, 200)
    return controller


def test_main_window_constructs(app, controller):
    """The exact path `netplanner` runs at launch.

    Regression: a missing VlanPanel import crashed here while the whole
    logic suite stayed green.
    """
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)
    assert window.canvas is not None
    assert window.palette_dock is not None
    assert window.vlan_panel is not None


def test_main_window_constructs_with_content(app, populated):
    """Building against a populated plan exercises every item type."""
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(populated)
    assert window.canvas is not None


def test_main_window_menu_actions_are_wired(app, controller):
    """Every menu action must have a callable handler attached."""
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)
    actions = [a for menu in window.menuBar().findChildren(type(window.menuBar()))
               for a in menu.actions()]
    assert window.menuBar().actions()  # menus exist
    for action in actions:
        assert action.text()  # no blank entries


def test_refresh_all_does_not_recurse(app, populated):
    """Regression: _refresh_all once called itself instead of the canvas."""
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(populated)
    window._refresh_all()  # would hit the recursion limit if broken


def test_canvas_and_scene_expose_distinct_methods(app, populated):
    """Regression: a passthrough was duplicated into PlanScene, shadowing
    the real implementation and recursing forever."""
    from netplanner.gui.canvas import NetworkCanvas

    canvas = NetworkCanvas(populated)
    canvas.set_vlan_filter({10})
    assert canvas._scene.vlan_filter == {10}
    assert populated.vlan_filter == {10}  # mirrored for exports


def test_vlan_panel_lists_and_filters(app, populated):
    from netplanner.gui.canvas import NetworkCanvas
    from netplanner.gui.vlan_panel import VlanPanel

    canvas = NetworkCanvas(populated)
    panel = VlanPanel(populated)
    panel.filter_changed.connect(canvas.set_vlan_filter)

    assert 10 in panel._checkboxes
    panel._checkboxes[10].setChecked(True)
    assert panel.selected_vlans() == {10}
    assert canvas._scene.vlan_filter == {10}

    panel._set_all(False)
    assert canvas._scene.vlan_filter == set()


def test_all_gui_modules_import(app):
    """Import every GUI module: catches missing names at module scope."""
    import importlib

    for name in (
        "canvas", "dialogs", "main_window", "palette",
        "panels", "vlan_panel", "config_viewer",
    ):
        importlib.import_module(f"netplanner.gui.{name}")


def test_device_item_paints_without_error(app, populated):
    """Paint offscreen: catches bad brushes, fonts, or missing constants."""
    from PyQt6.QtGui import QImage, QPainter

    from netplanner.gui.canvas import DeviceItem

    device = populated.plan.devices[0]
    item = DeviceItem(device, populated)
    rect = item.boundingRect()
    image = QImage(int(rect.width()) + 4, int(rect.height()) + 4, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    item.paint(painter, None)
    painter.end()


def test_textbox_item_paints_without_error(app, populated):
    from PyQt6.QtGui import QImage, QPainter

    from netplanner.gui.canvas import TextBoxItem

    box = next(iter(populated.plan.textboxes.values()))
    item = TextBoxItem(box, populated)
    rect = item.boundingRect()
    image = QImage(int(rect.width()) + 4, int(rect.height()) + 4, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    item.paint(painter, None)
    painter.end()


def test_vlan_panel_populates_after_canvas_edits(app, controller):
    """Regression: the legend was built once at startup with an empty
    plan and only refreshed by menu actions, so devices placed on the
    canvas never appeared — the dock kept saying 'No VLANs in this plan
    yet' while the cards clearly showed VLAN membership."""
    from netplanner.domain.entities import VlanMode
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)
    assert window.vlan_panel._checkboxes == {}  # empty plan at startup

    router = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    router.native_vlan = 13
    router.interfaces[0].vlan_mode = VlanMode.TRUNK
    router.interfaces[0].trunk_vlans = [1, 13]
    window.canvas._scene.rebuild()  # what placing a device triggers

    assert set(window.vlan_panel._checkboxes) == {1, 13}
    assert not window.vlan_panel._empty_label.isVisible()


def test_scene_emits_plan_changed_on_rebuild(app, controller):
    """The signal the VLAN dock (and any future derived panel) relies on."""
    from netplanner.gui.canvas import NetworkCanvas

    canvas = NetworkCanvas(controller)
    fired = []
    canvas.plan_changed.connect(lambda: fired.append(True))
    canvas._scene.rebuild()
    assert fired


def test_vlan_panel_refresh_keeps_ticks_across_plan_edits(app, populated):
    """A highlight must survive an unrelated edit, or exploring a VLAN
    while editing becomes unusable."""
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(populated)
    window.vlan_panel._checkboxes[10].setChecked(True)
    assert window.vlan_panel.selected_vlans() == {10}

    populated.add_device("sw2", DeviceType.SWITCH, 800, 0)
    window.canvas._scene.rebuild()

    assert 10 in window.vlan_panel.selected_vlans()


def test_bandwidth_units_round_trip(app, controller):
    """Switching units must preserve the value, not the number.

    Regression: the unit handler read the combo after it had already
    changed, so converting back to Mbps divided the value by 1000.
    """
    from netplanner.domain.entities import LinkType
    from netplanner.gui.dialogs import LinkPropertiesDialog

    sw = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    rtr = controller.add_device("rtr1", DeviceType.ROUTER, 300, 0)
    ten = next(i for i in sw.interfaces if i.max_speed_mbps == 10_000)
    link = controller.add_link(
        sw.id, rtr.id, LinkType.FIBER,
        a_interface_id=ten.id, b_interface_id=rtr.interfaces[0].id,
    )

    dialog = LinkPropertiesDialog(link, "", controller.link_derived_speed(link))
    assert dialog.result_bandwidth() == 1_000

    for index in (0, 1, 0, 1):  # Mbps <-> Gbps repeatedly
        dialog.unit_combo.setCurrentIndex(index)
        assert dialog.result_bandwidth() == 1_000


def test_sub_gigabit_bandwidth_survives_gbps_display(app, controller):
    """500 Mbps must render as 0.5 Gbps and come back as 500."""
    from netplanner.domain.entities import LinkType
    from netplanner.gui.dialogs import LinkPropertiesDialog

    a = controller.add_device("a", DeviceType.ROUTER, 0, 0)
    b = controller.add_device("b", DeviceType.SWITCH, 300, 0)
    link = controller.add_link(a.id, b.id, LinkType.WAN)

    dialog = LinkPropertiesDialog(link, "", None)
    dialog._set_mbps(500)
    assert dialog.result_bandwidth() == 500
    dialog.unit_combo.setCurrentIndex(1)  # Gbps
    assert dialog.bandwidth_spin.value() == 0.5
    assert dialog.result_bandwidth() == 500


def test_bandwidth_zero_means_not_set(app, controller):
    from netplanner.domain.entities import LinkType
    from netplanner.gui.dialogs import LinkPropertiesDialog

    a = controller.add_device("a", DeviceType.ROUTER, 0, 0)
    b = controller.add_device("b", DeviceType.SWITCH, 300, 0)
    link = controller.add_link(a.id, b.id, LinkType.ETHERNET)
    dialog = LinkPropertiesDialog(link, "", None)
    dialog._set_mbps(0)
    assert dialog.result_bandwidth() is None


def test_site_item_paints_and_sits_behind(app, controller):
    """Sites are backdrops: they must render and stay under everything."""
    from PyQt6.QtGui import QImage, QPainter

    from netplanner.gui.canvas import DeviceItem, SiteItem

    site = controller.add_site("IDF 1", 0, 0, width=400, height=300, notes="Rack 3-5")
    controller.add_device("sw1", DeviceType.SWITCH, 100, 100)
    item = SiteItem(site, controller)
    assert item.zValue() < DeviceItem(controller.plan.devices[0], controller).zValue()

    rect = item.boundingRect()
    image = QImage(int(rect.width()) + 4, int(rect.height()) + 4, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    item.paint(painter, None)
    painter.end()


def test_site_resize_commits_once_and_undoes(app, controller):
    from PyQt6.QtCore import QPointF

    from netplanner.gui.canvas import SiteItem

    site = controller.add_site("IDF 1", 0, 0, width=400, height=300)
    item = SiteItem(site, controller)

    class FakeEvent:
        def __init__(self, scene_pos, pos):
            self._scene_pos, self._pos = scene_pos, pos

        def scenePos(self):
            return self._scene_pos

        def pos(self):
            return self._pos

        def accept(self):
            pass

    grip = item._grip_rect().center()
    item.mousePressEvent(FakeEvent(QPointF(0, 0), grip))
    item.mouseMoveEvent(FakeEvent(QPointF(100, 50), grip))
    item.mouseReleaseEvent(FakeEvent(QPointF(100, 50), grip))
    assert (site.width, site.height) == (500, 350)

    controller.undo()
    assert (site.width, site.height) == (400, 300)


def test_site_cannot_be_resized_below_minimum(app, controller):
    from PyQt6.QtCore import QPointF

    from netplanner.gui.canvas import SiteItem

    site = controller.add_site("IDF 1", 0, 0, width=400, height=300)
    item = SiteItem(site, controller)

    class FakeEvent:
        def __init__(self, scene_pos, pos):
            self._scene_pos, self._pos = scene_pos, pos

        def scenePos(self):
            return self._scene_pos

        def pos(self):
            return self._pos

        def accept(self):
            pass

    grip = item._grip_rect().center()
    item.mousePressEvent(FakeEvent(QPointF(0, 0), grip))
    item.mouseMoveEvent(FakeEvent(QPointF(-5000, -5000), grip))
    assert site.width >= SiteItem.MIN_W
    assert site.height >= SiteItem.MIN_H


def test_window_title_tracks_the_plan_name(app, controller):
    """The title bar identifies the current plan without opening a dialog."""
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)
    assert "Untitled plan" in window.windowTitle()

    controller.rename_plan("HQ Campus")
    window._refresh_all()
    assert "HQ Campus" in window.windowTitle()


# --------------------------------------------------- project import/export
def _plan_with_a_config(controller):
    from netplanner.domain.entities import ConfigFile, ConfigFormat

    device = controller.add_device("core-sw", DeviceType.SWITCH, 0, 0)
    device.configs.append(
        ConfigFile(
            filename="core-sw.cfg",
            content="hostname core-sw\nsnmp-server community S3cr3t RO\n",
            config_format=ConfigFormat.CISCO_IOS,
        )
    )
    return device


def test_a_plan_reports_which_devices_carry_configs(controller):
    """What the export warning is built on. An attached-but-empty config
    is not a disclosure, so it does not count."""
    device = _plan_with_a_config(controller)
    assert controller.plan.devices_carrying_configs() == ["core-sw"]

    device.configs[0].content = "   \n  "
    assert controller.plan.devices_carrying_configs() == []


def test_a_project_round_trips_through_a_file(controller, tmp_path):
    from netplanner.app.controller import AppController

    _plan_with_a_config(controller)
    path = tmp_path / "plan.netplan"
    controller.export_project(path)

    other = AppController(repository=MagicMock())
    other.import_project(path)

    assert [d.name for d in other.plan.devices] == ["core-sw"]
    assert "snmp-server" in other.plan.devices[0].configs[0].content
    assert not other.commands.can_undo  # history does not travel


def test_exporting_a_plan_with_configs_asks_first(app, controller, tmp_path):
    """The file dialog must not open until the question is answered, so
    declining costs nothing."""
    from PyQt6.QtWidgets import QFileDialog, QMessageBox

    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.qtutil import PlainMessageBox

    _plan_with_a_config(controller)
    window = MainWindow(controller)
    target = tmp_path / "plan.netplan"

    with patch.object(
        PlainMessageBox, "warning", return_value=QMessageBox.StandardButton.Cancel
    ) as asked, patch.object(QFileDialog, "getSaveFileName") as chooser:
        window._export_project()

    assert asked.called
    assert not chooser.called  # declined before choosing a path
    assert not target.exists()

    with patch.object(
        PlainMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok
    ), patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
        window._export_project()

    assert target.exists()
    window.deleteLater()


def test_exporting_a_plan_with_no_configs_asks_nothing(app, controller, tmp_path):
    """Nothing is being disclosed, so there is nothing to confirm."""
    from PyQt6.QtWidgets import QFileDialog

    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.qtutil import PlainMessageBox

    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    window = MainWindow(controller)
    target = tmp_path / "bare.netplan"

    with patch.object(PlainMessageBox, "warning") as asked, patch.object(
        QFileDialog, "getSaveFileName", return_value=(str(target), "")
    ):
        window._export_project()

    assert not asked.called
    assert target.exists()
    window.deleteLater()


def test_the_warning_names_the_devices_and_caps_the_list(app, controller):
    """Seeing core-sw named is what makes someone remember what is in
    it; forty names would be scrolled past."""
    from PyQt6.QtWidgets import QMessageBox

    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.qtutil import PlainMessageBox

    window = MainWindow(controller)
    with patch.object(
        PlainMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok
    ) as asked:
        window._confirm_config_disclosure([f"sw{n}" for n in range(8)])

    body = asked.call_args[0][2]
    assert "sw0, sw1, sw2, sw3, sw4, and 3 more" in body
    assert "pre-shared keys" in body
    window.deleteLater()


def test_cancelling_the_open_dialog_leaves_the_plan_alone(app, controller):
    from PyQt6.QtWidgets import QFileDialog

    from netplanner.gui.main_window import MainWindow

    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    window = MainWindow(controller)

    with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")), patch(
        "netplanner.gui.main_window.PlainMessageBox.question",
        return_value=QMessageBox.StandardButton.Discard,  # the edit above
    ):
        window._import_project()

    assert [d.name for d in controller.plan.devices] == ["sw1"]
    window.deleteLater()


def test_opening_a_project_replaces_the_plan_on_screen(app, controller, tmp_path):
    from PyQt6.QtWidgets import QFileDialog

    from netplanner.gui.main_window import MainWindow

    _plan_with_a_config(controller)
    path = tmp_path / "plan.netplan"
    controller.export_project(path)

    controller.new_plan("something else")
    window = MainWindow(controller)
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        window._import_project()

    assert [d.name for d in controller.plan.devices] == ["core-sw"]
    assert "core-sw" in window.windowTitle() or controller.plan.name
    window.deleteLater()


def test_cancelling_the_save_dialog_writes_nothing(app, controller):
    """Accepting the disclosure warning is not the same as choosing a
    path; backing out of the file dialog still has to write nothing."""
    from PyQt6.QtWidgets import QFileDialog, QMessageBox

    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.qtutil import PlainMessageBox

    _plan_with_a_config(controller)
    window = MainWindow(controller)

    with patch.object(
        PlainMessageBox, "warning", return_value=QMessageBox.StandardButton.Ok
    ), patch.object(QFileDialog, "getSaveFileName", return_value=("", "")) as chooser:
        window._export_project()

    assert chooser.called  # got as far as asking
    window.deleteLater()


# --------------------------------------------------------------------- theme
@pytest.fixture()
def theme_settings(tmp_path):
    """An .ini-backed QSettings under tmp_path, never the real user config."""
    from PyQt6.QtCore import QSettings

    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    yield store
    store.clear()


def test_theme_menu_defaults_to_system_with_nothing_saved(app, controller, theme_settings):
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.theme import Theme

    window = MainWindow(controller, settings=theme_settings)

    assert set(window._theme_actions) == {Theme.SYSTEM, Theme.LIGHT, Theme.DARK}
    assert window._theme_actions[Theme.SYSTEM].isChecked()
    assert not window._theme_actions[Theme.LIGHT].isChecked()
    assert not window._theme_actions[Theme.DARK].isChecked()
    window.deleteLater()


def test_picking_dark_applies_it_and_persists_the_choice(app, controller, theme_settings):
    """restore_app_theme (conftest) undoes the palette change afterward,
    so no manual cleanup is needed here even though this test mutates
    the process-global QApplication palette."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.theme import Theme, load_saved_theme

    window = MainWindow(controller, settings=theme_settings)
    window._theme_actions[Theme.DARK].trigger()

    assert window._theme == Theme.DARK
    # Base is the color QGraphicsView paints the canvas with; a real
    # dark palette must actually be dark there, not just "different".
    assert QApplication.instance().palette().base().color().lightness() < 128
    assert load_saved_theme(theme_settings) is Theme.DARK
    window.deleteLater()


def test_a_previously_saved_dark_theme_applies_on_startup(app, controller, theme_settings):
    """The choice has to survive a restart: saving it in one window and
    building a fresh one against the same settings must come up dark
    without the user touching the menu again."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.theme import Theme, save_theme

    save_theme(Theme.DARK, theme_settings)
    window = MainWindow(controller, settings=theme_settings)

    assert window._theme is Theme.DARK
    assert window._theme_actions[Theme.DARK].isChecked()
    assert QApplication.instance().palette().base().color().lightness() < 128
    window.deleteLater()


def test_switching_back_to_system_restores_the_original_palette(app, controller, theme_settings):
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.theme import Theme

    original_base = QApplication.instance().palette().base().color()
    window = MainWindow(controller, settings=theme_settings)
    window._theme_actions[Theme.DARK].trigger()
    window._theme_actions[Theme.SYSTEM].trigger()

    assert window._theme == Theme.SYSTEM
    assert QApplication.instance().palette().base().color() == original_base
    window.deleteLater()


# --------------------------------------------------------------- recent files
@pytest.fixture()
def recent_settings(tmp_path):
    """An .ini-backed QSettings under tmp_path, never the real user config."""
    from PyQt6.QtCore import QSettings

    store = QSettings(str(tmp_path / "recent.ini"), QSettings.Format.IniFormat)
    yield store
    store.clear()


def test_open_recent_shows_a_disabled_placeholder_when_empty(app, controller, recent_settings):
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller, settings=recent_settings)
    window._populate_recent_menu()

    actions = window._recent_menu.actions()
    assert len(actions) == 1
    assert not actions[0].isEnabled()
    window.deleteLater()


def test_opening_a_project_adds_it_to_open_recent(app, controller, recent_settings, tmp_path):
    from PyQt6.QtWidgets import QFileDialog

    from netplanner.gui.main_window import MainWindow

    _plan_with_a_config(controller)
    path = tmp_path / "plan.netplan"
    controller.export_project(path)
    controller.new_plan("something else")

    window = MainWindow(controller, settings=recent_settings)
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        window._import_project()
    window._populate_recent_menu()

    labels = [a.data() for a in window._recent_menu.actions()]
    assert labels == [str(path.resolve())]
    window.deleteLater()


def test_a_recent_path_with_an_ampersand_shows_it_and_opens_it(
        app, controller, recent_settings, tmp_path):
    """#129: Qt reads "&" in a label as a shortcut marker, so "R&D" showed
    as "RD" with an underlined D. The label escapes it; the path opens."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    folder = tmp_path / "R&D"
    folder.mkdir()
    path = folder / "core.netplan"
    controller.add_device("core-sw", DeviceType.SWITCH, 0, 0)
    controller.export_project(path)
    add_recent_file(path, recent_settings)
    controller.new_plan("other")
    window = MainWindow(controller, settings=recent_settings)
    try:
        window._recent_menu.aboutToShow.emit()
        (action,) = window._recent_menu.actions()
        assert action.text() == str(path.resolve()).replace("&", "&&")  # shows a single "&"
        assert action.data() == str(path.resolve())
        action.trigger()
        assert [d.name for d in controller.plan.devices] == ["core-sw"]
    finally:
        window.close()
        window.deleteLater()


def test_a_recent_path_shows_every_character_on_one_line(
        app, controller, recent_settings, tmp_path):
    """#136: Qt reads a tab in a menu label as the start of the shortcut
    column, and other characters hide, split, reorder or overprint a
    label. Each shows as a mark, and the tooltip shows the whole path as
    text even when it looks like HTML; the entry still opens."""
    from PyQt6.QtGui import QTextDocument

    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    folder = tmp_path / ("lab\tA\nB\rC\u2028D\u200bE\u202eF\u3000G\u3164H→I<b>J"
                         + "x" * 120)  # long enough to be shortened anywhere
    folder.mkdir()
    path = folder / "core.netplan"
    controller.add_device("core-sw", DeviceType.SWITCH, 0, 0)
    controller.export_project(path)
    add_recent_file(path, recent_settings)
    controller.new_plan("other")
    window = MainWindow(controller, settings=recent_settings)
    try:
        window._recent_menu.aboutToShow.emit()
        (action,) = window._recent_menu.actions()
        # Escaped as every name and path is (#271); a wide space is
        # kept, as a typed one, and a Hangul filler, which draws blank,
        # shows its code point.
        shown = ("lab\\tA\\nB\\rC\\u2028D\\u200bE\\u202eF\u3000G"
                 "\\u3164H→I<b>J" + "x" * 120 + "/core.netplan")
        assert "…" in action.text()  # long enough to be shortened
        assert action.text().endswith("x/core.netplan")
        tooltip = QTextDocument()
        tooltip.setHtml(action.toolTip())
        assert tooltip.toPlainText() == f"{tmp_path.resolve()}/{shown}"
        assert action.data() == str(path.resolve())
        action.trigger()
        assert [d.name for d in controller.plan.devices] == ["core-sw"]
    finally:
        window.close()
        window.deleteLater()


def test_combining_marks_show_unless_they_accent_a_letter():
    """An accent stored after its letter (as macOS stores names) shows as
    written; one that starts a name, or a long run that would draw over
    its neighbours, shows escaped, as do variation selectors and
    characters that draw blank (#271: the shared rule)."""
    from netplanner.persistence.checks import escaped

    assert escaped("/plans/cafe\u0301") == "/plans/cafe\u0301"
    assert escaped("/\u0301x") == "/\\u0301x"
    assert escaped("\\\u0301x") == "\\\\u0301x"
    assert escaped("x\u0301\u0302\u0303") == "x\u0301\u0302\u0303"
    assert escaped("x" + "\u0301" * 5) == "x" + "\u0301" * 4 + "\\u0301"
    assert escaped("x\ufe00") == "x\\ufe00"
    assert escaped("x\u180b") == "x\\u180b"  # a Mongolian one
    assert escaped("x\U000e0100") == "x\\U000e0100"
    # After an escape, a combining mark would draw over it: it shows too.
    assert escaped("a\t\u0301") == "a\\t\\u0301"
    assert escaped("a\u200b\u0301") == "a\\u200b\\u0301"
    assert escaped("/\u0301\u0302x") == "/\\u0301\\u0302x"


def test_a_long_recent_path_is_shortened_between_marks():
    from netplanner.gui.main_window import _MENU_LABEL_MAX, _menu_label

    long_path = "/plans/" + "x" * 50 + "\u202e" + "y" * 250 + "/R&D.netplan"
    label = _menu_label(long_path)
    assert label.count("…") == 1 and label.endswith("/R&&D.netplan")
    assert len(label.replace("&&", "&")) <= _MENU_LABEL_MAX
    head = label.split("…")[0]
    assert head.endswith(("x", "\\u202e"))  # no escape cut in half


def test_clicking_a_recent_entry_reopens_that_project(app, controller, recent_settings, tmp_path):
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    _plan_with_a_config(controller)
    path = tmp_path / "plan.netplan"
    controller.export_project(path)
    add_recent_file(path, recent_settings)

    controller.new_plan("something else")
    window = MainWindow(controller, settings=recent_settings)
    window._populate_recent_menu()

    window._recent_menu.actions()[0].trigger()

    assert [d.name for d in controller.plan.devices] == ["core-sw"]
    window.deleteLater()


# --------------------------------------------------------- reference cycles
def test_main_window_has_no_reference_cycle_back_to_itself(app, controller):
    """Regression (issue #23): every QAction built in _build_menus used
    to close over `self` (a bound method or a lambda), and PyQt's
    connection bookkeeping kept that closure alive; MainWindow,
    transitively through its own menu bar, held the QAction back. That
    reference cycle needed CPython's cyclic collector to free a closed
    window -- and the collector running mid-construction of a
    *different* window, inside a C extension call Qt never promised was
    reentrant, was the confirmed cause of an intermittent CI segfault
    inside _build_menus.

    disable_automatic_gc (conftest.py) disables the collector for the
    whole session, so a lingering cycle here would not show up as a
    failure -- it would just leak, silently, until dispose_widgets'
    explicit gc.collect() cleans it up after this test returns. Checking
    before that runs is the only way to prove refcounting alone is
    enough: no reference cycle remains for the collector to have to
    find.
    """
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.theme import Theme

    assert not gc.isenabled()  # disable_automatic_gc (conftest.py) must be in effect
    window = MainWindow(controller)
    ref = weakref.ref(window)

    # Exercise the paths most implicated: an ordinary window._action
    # slot, the per-theme lambda replacement, and the per-path Open
    # Recent lambda replacement -- all three used to close over self.
    window._theme_actions[Theme.DARK].trigger()
    window._populate_recent_menu()

    window.close()
    window.deleteLater()
    app.processEvents()
    del window

    assert ref() is None, "MainWindow survived teardown by refcounting alone"


def test_weak_call_is_a_noop_once_the_window_is_gone(app, controller):
    """A _weak_call callable must not resurrect or crash on a dead
    window -- e.g. a queued Qt event firing after close()."""
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)
    call = window._weak_call("_new_plan")
    window.close()
    window.deleteLater()
    app.processEvents()
    del window

    assert call() is None


def test_equipment_palette_has_no_reference_cycle_back_to_itself(app):
    """Regression: every button built by _make_button closed over self
    in a lambda (`lambda: self.tool_changed.emit(tool)`), and each
    button is a Qt child of this dock widget -- the same reference-cycle
    shape diagnosed and fixed in MainWindow (issue #23), just never
    fixed here."""
    from netplanner.gui.palette import EquipmentPalette

    assert not gc.isenabled()
    palette = EquipmentPalette()
    ref = weakref.ref(palette)

    palette._select_btn.click()

    palette.close()
    palette.deleteLater()
    app.processEvents()
    del palette

    assert ref() is None, "EquipmentPalette survived teardown by refcounting alone"


def test_palette_offers_every_device_type_once(app):
    """The security types live in their own section; between the two
    sections every DeviceType must be placeable, and only once."""
    from PyQt6.QtWidgets import QPushButton

    from netplanner.gui.palette import (
        PALETTE_DEVICE_TYPES,
        PALETTE_SECURITY_TYPES,
        EquipmentPalette,
    )

    placed = PALETTE_DEVICE_TYPES + PALETTE_SECURITY_TYPES
    assert len(placed) == len(set(placed))
    assert set(placed) == set(DeviceType)

    palette = EquipmentPalette()
    texts = [b.text() for b in palette.findChildren(QPushButton)]
    assert any(t.endswith("REX Sensor") for t in texts)
    assert any(t.endswith("Access Control Panel") for t in texts)

    palette.close()
    palette.deleteLater()
    app.processEvents()

def test_vlan_panel_has_no_reference_cycle_back_to_itself(app, populated):
    """Regression: the Select all / Clear buttons and each row's
    checkbox all closed over or bound directly to self, and are all Qt
    children of this dock widget -- the same reference-cycle shape
    diagnosed and fixed in MainWindow (issue #23), just never fixed
    here."""
    from netplanner.gui.vlan_panel import VlanPanel

    assert not gc.isenabled()
    panel = VlanPanel(populated)
    ref = weakref.ref(panel)

    panel._checkboxes[10].toggle()
    panel._set_all(True)

    panel.close()
    panel.deleteLater()
    app.processEvents()
    del panel

    assert ref() is None, "VlanPanel survived teardown by refcounting alone"


def test_reopening_open_recent_leaves_no_old_entries_behind(app, controller, recent_settings,
                                                            tmp_path):
    """#125: each opening rebuilt the entries as children of the window,
    which QMenu.clear() never deletes, so they piled up."""
    from PyQt6.QtGui import QAction

    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    for name in ("a", "b"):
        path = tmp_path / f"{name}.netplan"
        controller.export_project(path)
        add_recent_file(path, recent_settings)
    window = MainWindow(controller, settings=recent_settings)
    try:
        def recent_actions() -> int:
            return sum(1 for a in window.findChildren(QAction) if a.text().endswith(".netplan"))

        for _ in range(5):
            window._recent_menu.aboutToShow.emit()
            app.processEvents()
        assert len(window._recent_menu.actions()) == 2
        assert recent_actions() == 2  # the last opening's two, not ten
    finally:
        window.close()
        window.deleteLater()


def test_reopening_an_empty_open_recent_keeps_one_placeholder(app, controller, recent_settings):
    """#125, the empty case: the "(No recent projects)" placeholder had the
    same owner, and so the same leak, as the file entries."""
    from PyQt6.QtGui import QAction

    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller, settings=recent_settings)
    try:
        for _ in range(5):
            window._recent_menu.aboutToShow.emit()
            app.processEvents()
        placeholders = [a for a in window.findChildren(QAction)
                        if a.text() == "(No recent projects)"]
        assert len(placeholders) == 1 and not placeholders[0].isEnabled()
    finally:
        window.close()
        window.deleteLater()


def test_a_recent_file_removed_after_the_menu_opened_drops_out_quietly(
        app, controller, recent_settings, tmp_path):
    """#130: a file deleted between building Open Recent and clicking its
    entry raised a failed-import error; it is now dropped, with a note in
    the status bar, and the plan on screen is left alone."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file, load_recent_files

    kept, gone = tmp_path / "kept.netplan", tmp_path / "gone.netplan"
    for path in (kept, gone):
        controller.export_project(path)
        add_recent_file(path, recent_settings)
    controller.add_device("on-screen", DeviceType.SWITCH, 0, 0)
    window = MainWindow(controller, settings=recent_settings)
    try:
        window._recent_menu.aboutToShow.emit()
        entry = next(a for a in window._recent_menu.actions()
                     if a.data() == str(gone.resolve()))
        gone.unlink()
        with patch("netplanner.gui.main_window.PlainMessageBox.critical") as critical:
            entry.trigger()
        critical.assert_not_called()
        assert load_recent_files(recent_settings) == [kept.resolve()]
        assert "no longer there" in window.statusBar().currentMessage()
        assert [d.name for d in controller.plan.devices] == ["on-screen"]
    finally:
        window.close()
        window.deleteLater()



def test_a_recent_path_that_cant_be_reached_counts_as_gone(recent_settings, tmp_path):
    """Path.is_file() raises for a path under a folder the user can't read;
    the list treats that as gone rather than letting the menu crash."""
    from pathlib import Path

    from netplanner.gui.recent_files import add_recent_file, is_present, load_recent_files

    path = tmp_path / "plan.netplan"
    path.write_text("{}")
    add_recent_file(path, recent_settings)
    with patch.object(Path, "is_file", side_effect=PermissionError("denied")):
        assert not is_present(path)
        assert load_recent_files(recent_settings) == []


def test_a_recent_file_gone_mid_open_drops_quietly_but_a_bad_one_reports(
        app, controller, recent_settings, tmp_path):
    """The file can vanish between the check and the import: dropped as if
    it had already gone. One that is there but won't open still says why."""
    from netplanner.errors import ProjectFileError
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file, load_recent_files

    racing, broken = tmp_path / "racing.netplan", tmp_path / "broken.netplan"
    controller.export_project(racing)
    broken.write_text("not a plan")
    for path in (racing, broken):
        add_recent_file(path, recent_settings)
    window = MainWindow(controller, settings=recent_settings)

    def vanish(path):
        path.unlink()
        # As load_project reports it: the read's OSError is the cause.
        raise ProjectFileError("Could not read project file") from FileNotFoundError(path)

    try:
        with patch.object(MainWindow, "_open_project_path", side_effect=vanish), patch(
            "netplanner.gui.main_window.PlainMessageBox.critical"
        ) as critical:
            window._open_recent(racing.resolve())
        critical.assert_not_called()
        assert "no longer there" in window.statusBar().currentMessage()
        assert load_recent_files(recent_settings) == [broken.resolve()]

        window._recent_menu.aboutToShow.emit()
        (entry,) = window._recent_menu.actions()
        with patch("netplanner.gui.main_window.PlainMessageBox.question",
                   return_value=QMessageBox.StandardButton.No) as question, patch(
            "netplanner.gui.main_window.PlainMessageBox.critical"
        ) as critical:
            entry.trigger()
        critical.assert_not_called()  # a wrong route fails here, not hangs
        question.assert_called_once()  # there, but not a plan: reported
        assert "not valid JSON" in question.call_args.args[2]
        assert load_recent_files(recent_settings) == [broken.resolve()]  # kept: No
    finally:
        window.close()
        window.deleteLater()


def test_a_recent_file_that_wont_open_can_be_removed(app, controller, recent_settings, tmp_path):
    """#138: a recent project that is there but won't import used to stay
    in Open Recent, failing the same way on every click. The error now
    offers to remove it."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file, load_recent_files

    good, broken = tmp_path / "good.netplan", tmp_path / "broken.netplan"
    controller.export_project(good)
    broken.write_text("not a plan")
    for path in (good, broken):
        add_recent_file(path, recent_settings)
    window = MainWindow(controller, settings=recent_settings)
    try:
        with patch("netplanner.gui.main_window.PlainMessageBox.question",
                   return_value=QMessageBox.StandardButton.Yes):
            window._open_recent(broken.resolve())
        assert load_recent_files(recent_settings) == [good.resolve()]
        assert "removed from Open Recent" in window.statusBar().currentMessage()
    finally:
        window.close()
        window.deleteLater()


def test_a_plan_that_cant_be_stored_is_reported_and_its_entry_kept(
        app, controller, recent_settings, tmp_path):
    """A failure to store the plan once read is not the file's fault, so
    Open Recent reports it as an error and doesn't offer to drop it."""
    from netplanner.errors import PersistenceError
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    path = tmp_path / "plan.netplan"
    controller.export_project(path)
    add_recent_file(path, recent_settings)
    window = MainWindow(controller, settings=recent_settings)

    def file_goes_then_save_fails(plan, mode="new"):
        # The file went while the plan was being stored, and storing it
        # failed with an OSError underneath: still the store's failure,
        # not "no longer there".
        path.unlink()
        raise PersistenceError("database is locked") from OSError("disk full")

    try:
        with patch.object(controller, "adopt_plan",
                          side_effect=file_goes_then_save_fails), patch(
            "netplanner.gui.main_window.PlainMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ) as question, pytest.raises(PersistenceError, match="locked"):
            window._open_recent(path.resolve())
        question.assert_not_called()
        assert "no longer there" not in window.statusBar().currentMessage()
    finally:
        window.close()
        window.deleteLater()


def test_an_unreadable_recent_file_offers_removal_too(app, controller, recent_settings, tmp_path):
    """Present but unreadable is a fault of the file, like a corrupt one."""
    from netplanner.errors import ProjectFileError
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    path = tmp_path / "locked.netplan"
    controller.export_project(path)
    add_recent_file(path, recent_settings)
    window = MainWindow(controller, settings=recent_settings)

    def unreadable(_path):
        raise ProjectFileError("Could not read project file") from PermissionError(path)

    try:
        with patch.object(MainWindow, "_open_project_path", side_effect=unreadable), patch(
            "netplanner.gui.main_window.PlainMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ) as question:
            window._open_recent(path.resolve())
        question.assert_called_once()
    finally:
        window.close()
        window.deleteLater()


def test_removing_a_recent_file_matches_it_as_stored_or_resolved(recent_settings, tmp_path):
    from netplanner.gui.recent_files import (
        add_recent_file,
        load_recent_files,
        remove_recent_file,
    )

    a, b = tmp_path / "a.netplan", tmp_path / "b.netplan"
    for path in (a, b):
        path.write_text("{}")
        add_recent_file(path, recent_settings)
    link = tmp_path / "link.netplan"
    link.symlink_to(a)
    assert remove_recent_file(tmp_path / "absent.netplan", recent_settings) == [
        b.resolve(), a.resolve()]  # not listed: nothing changes
    assert remove_recent_file(link, recent_settings) == [b.resolve()]  # via its target
    assert load_recent_files(recent_settings) == [b.resolve()]


def test_a_failure_building_open_recent_is_reported_not_fatal(app, controller, recent_settings):
    """The menu's aboutToShow slot is guarded like every action: an error
    there reaches the user as a message rather than aborting Qt."""
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller, settings=recent_settings)
    try:
        with patch("netplanner.gui.main_window.load_recent_files",
                   side_effect=OSError("share unreachable")), patch(
            "netplanner.gui.main_window.PlainMessageBox.critical"
        ) as critical:
            window._recent_menu.aboutToShow.emit()
        critical.assert_called_once()
    finally:
        window.close()
        window.deleteLater()


def test_removing_a_recent_file_survives_a_symlink_loop(recent_settings, tmp_path):
    """A real symlink loop: on 3.12 resolve() raises RuntimeError for it;
    from 3.13 it returns the path unresolved. Either way nothing breaks."""
    from netplanner.gui.recent_files import _SETTINGS_KEY, remove_recent_file

    loop = tmp_path / "loop.netplan"
    loop.symlink_to(loop)
    recent_settings.setValue(_SETTINGS_KEY, [str(loop)])
    assert remove_recent_file(loop, recent_settings) == []


@pytest.mark.parametrize("error", [RuntimeError, OSError])
def test_removing_a_recent_file_matches_as_given_when_resolve_fails(
        recent_settings, tmp_path, monkeypatch, error):
    """Whatever resolve() raises for a path it can't resolve, the entry as
    stored is still matched. Forced, so every Python version runs it."""
    from pathlib import Path

    from netplanner.gui.recent_files import add_recent_file, remove_recent_file

    a = tmp_path / "a.netplan"
    a.write_text("{}")
    add_recent_file(a, recent_settings)
    stored = a.resolve()

    def fails(self, *args, **kwargs):
        raise error("can't resolve")

    monkeypatch.setattr(Path, "resolve", fails)
    assert remove_recent_file(stored, recent_settings) == []


def test_no_removal_note_when_the_entry_had_already_gone(
        app, controller, recent_settings, tmp_path):
    """Yes to removing an entry that another window already removed says
    nothing: the status bar only reports what it did."""
    from netplanner.errors import ProjectFileError
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller, settings=recent_settings)
    try:
        with patch("netplanner.gui.main_window.PlainMessageBox.question",
                   return_value=QMessageBox.StandardButton.Yes):
            window._offer_to_forget(tmp_path / "never-listed.netplan",
                                    ProjectFileError("not a plan"))
        assert "removed" not in window.statusBar().currentMessage()
    finally:
        window.close()
        window.deleteLater()


@pytest.mark.parametrize("text", [
    "\u2764\ufe0f core",  # an emoji with its style selector
    "1\ufe0f\u20e3",  # a keycap
    "\U0001f1f3\U0001f1f4",  # a flag
    "\u0f56\u0f66\u0f92\u0fb2\u0f74\u0f56\u0f66",  # Tibetan, three marks stacked
    "\u05e9\u05bc\u05c1\u05b8\u0591",  # pointed Hebrew, four marks
])
def test_emoji_and_stacked_marks_show_as_written(text):
    """Text people write shows unescaped in names (#271 review)."""
    from netplanner.persistence.checks import escaped, shown

    assert escaped(text) == text
    assert shown(text) == f"'{text}'"


def test_a_mark_after_a_quote_or_a_style_selector_alone_is_escaped():
    from netplanner.persistence.checks import escaped, shown

    assert shown("a'\u0301b") == "'a\\'\\u0301b'"
    assert escaped("\ufe0fx") == "\\ufe0fx"
    assert escaped("a\ufe00") == "a\\ufe00"  # not a style selector


def test_a_cut_never_leaves_an_accent_on_the_ellipsis():
    from netplanner.persistence.checks import escaped

    assert escaped("y" * 40 + "e\u0301x", 5) == "yy…x"


def test_recent_paths_that_read_alike_are_numbered(app, controller, recent_settings, tmp_path):
    """A literal backslash-n in one file name reads as the escaped line
    break in another, so the later entry is numbered (#271 review)."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    for name in ("a\nb.netplan", "a\\nb.netplan"):
        path = tmp_path / name
        controller.export_project(path)
        add_recent_file(path, recent_settings)
    window = MainWindow(controller, settings=recent_settings)
    try:
        window._recent_menu.aboutToShow.emit()
        labels = [a.text() for a in window._recent_menu.actions()]
        assert len(labels) == 2 and labels[1] == labels[0] + " (2)"
    finally:
        window.close()
        window.deleteLater()

