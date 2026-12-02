"""README features, driven the way a user drives them (#58, Phase 1.1).

Each test goes through the window a user sees: a palette button, a menu
action, a canvas context menu, the real widgets of a dialog and its OK
button, and asserts what the README promises the user sees afterwards
(the device, its card, a single undo step). Only modal ``exec`` calls and
message boxes are patched, so a test never blocks, but the code between
the click and the outcome is the code the app runs.

Features already covered this way elsewhere (sites, text boxes,
underlays, theme, persistence) are not repeated here.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtCore import QPoint, QSettings, Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox, QPushButton

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceStatus, DeviceType, LinkType, VlanMode
from netplanner.export import nodecard
from netplanner.gui.canvas import LinkItem
from netplanner.gui.dialogs import (
    COL_IP,
    COL_MAC,
    COL_MAX_SPEED,
    COL_VLAN_MODE,
    COL_VLANS,
    DevicePropertiesDialog,
)
from tests.test_coverage_canvas import choose_first_port, ctx_event, fake_press, pick_action


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    yield existing or QApplication([])


@pytest.fixture()
def controller():
    c = AppController(repository=MagicMock())
    c.new_plan("Flows")
    return c


@pytest.fixture()
def window(app, controller, tmp_path):
    from netplanner.gui.main_window import MainWindow

    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    w = MainWindow(controller, settings=settings)
    w.show()
    yield w
    controller.commands.mark_clean()  # teardown, not the user closing it (#139)
    w.close()
    w.deleteLater()


@pytest.fixture(autouse=True)
def no_unexpected_prompts(monkeypatch):
    """A modal a test didn't patch would block forever. Each one is answered
    harmlessly instead (No, Cancel, nothing chosen), recorded, and fails
    the test at teardown: raising inside a Qt slot would abort pytest.
    Tests that expect a prompt patch it themselves, on top of this."""
    from PyQt6.QtWidgets import QFileDialog, QInputDialog

    from netplanner.gui.qtutil import PlainMessageBox

    seen: list[str] = []

    def answer(kind, value):
        def record(*args, **kwargs):
            seen.append(f"{kind}: {args[1:3]}")
            return value
        return staticmethod(record)

    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(PlainMessageBox, name, answer(name, QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(PlainMessageBox, "question",
                        answer("question", QMessageBox.StandardButton.No))
    monkeypatch.setattr(QInputDialog, "getText", answer("getText", ("", False)))
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", answer("getOpenFileNames", ([], "")))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", answer("getOpenFileName", ("", "")))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", answer("getSaveFileName", ("", "")))
    yield
    assert not seen, f"unexpected prompts: {seen}"


# ----------------------------------------------------------------- helpers
def trigger(window, path: str) -> None:
    """Trigger a menu action by its visible path: "View/Zoom In", or
    "Plan/Auto layout/Circular" through a submenu."""
    def plain(text: str) -> str:
        return text.replace("&", "")

    *menus, action_name = path.split("/")
    actions = window.menuBar().actions()
    for name in menus:
        found = next((a for a in actions if plain(a.text()) == name and a.menu()), None)
        assert found is not None, f"no menu {name!r} on the way to {path!r}"
        actions = found.menu().actions()
    action = next((a for a in actions if plain(a.text()) == action_name), None)
    assert action is not None and action.menu() is None, f"no menu action {path!r}"
    action.trigger()


def palette_button(window, text_end: str) -> QPushButton:
    """The palette button whose label ends with `text_end` ("Router")."""
    buttons = window.palette_dock.findChildren(QPushButton)
    return next(b for b in buttons if b.text().endswith(text_end))


def place(window, button_text: str, x: float, y: float):
    """Click a palette button, then the canvas: the device placed there."""
    palette_button(window, button_text).click()
    before = len(window.controller.plan.devices)
    fake_press(window.canvas._scene, x, y)
    assert len(window.controller.plan.devices) == before + 1
    return window.controller.plan.devices[-1]


def connect(window, cable_text: str, a, b, ports: tuple[str, str] | None = None) -> None:
    """Pick a cable tool and click two devices, taking each first free port,
    or the named `ports` from the port picker."""
    picks = iter(ports or ())

    def choose(menu, *args):
        if ports is None:
            return choose_first_port(menu)
        name = next(picks)
        return next(a for a in menu.actions()
                    if a.text() == name or a.text().startswith(f"{name}  ("))

    palette_button(window, cable_text).click()
    scene = window.canvas._scene
    before = len(window.controller.plan.links)
    with patch.object(QMenu, "exec", choose):
        fake_press(scene, a.x, a.y)
        fake_press(scene, b.x, b.y)
    palette_button(window, "Select / Move").click()
    assert len(window.controller.plan.links) == before + 1, "the cable wasn't drawn"


def edit_properties(window, device, edit: Callable[[DevicePropertiesDialog], None]) -> None:
    """Right-click the device, pick Edit properties…, edit the real dialog
    with `edit`, and press OK."""

    def run(dialog):
        edit(dialog)
        return 1

    item = window.canvas._scene._device_items[device.id]
    with patch.object(DevicePropertiesDialog, "exec", run), patch.object(
        QMenu, "exec", lambda self, *a: pick_action(self, "Edit properties…")
    ):
        item.contextMenuEvent(ctx_event())


def card_of(window, device):
    return nodecard.build_card(device, window.canvas._scene.vlan_filter, window.controller.plan)


def row_named(dialog: DevicePropertiesDialog, name: str) -> int:
    table = dialog._interfaces.table
    return next(r for r in range(table.rowCount()) if table.item(r, 0).text() == name)


# ------------------------------------------------- palette and connections
def test_palette_button_then_canvas_click_places_that_device_type(window):
    """README: Equipment palette."""
    router = place(window, "Router", 300, 300)
    assert router.device_type is DeviceType.ROUTER
    assert router.id in window.canvas._scene._device_items
    assert router.interfaces, "a placed device comes with its default ports"


def test_a_cable_tool_connects_two_devices_with_that_medium(window):
    """README: Media-typed connections. The second pick offers only free ports."""
    sw = place(window, "Switch", 200, 200)
    rtr = place(window, "Router", 600, 200)
    connect(window, "Fiber", sw, rtr)
    (link,) = window.controller.plan.links
    assert link.link_type is LinkType.FIBER
    assert link.a_interface_id == sw.interfaces[0].id
    assert link.b_interface_id == rtr.interfaces[0].id
    # A second cable from the switch can't reuse its first port.
    connect(window, "Ethernet", sw, rtr)
    second = window.controller.plan.links[1]
    assert second.a_interface_id != link.a_interface_id
    assert second.b_interface_id != link.b_interface_id


def test_parallel_cables_between_two_devices_are_drawn_apart(window):
    """README: No overlapping links."""
    sw = place(window, "Switch", 200, 200)
    rtr = place(window, "Router", 600, 200)
    connect(window, "Ethernet", sw, rtr)
    connect(window, "Ethernet", sw, rtr)
    lines = [i.line() for i in window.canvas._scene.items() if isinstance(i, LinkItem)]
    assert len(lines) == 2
    assert (lines[0].p1(), lines[0].p2()) != (lines[1].p1(), lines[1].p2())


def test_security_devices_wire_with_serial_terminals(window):
    """README: Security & life safety. A panel and a reader, wired by the
    Serial tool, land on terminals; terminals stay out of the VLAN legend."""
    panel = place(window, DeviceType.ACCESS_CONTROL_PANEL.label, 200, 400)
    reader = place(window, DeviceType.CARD_READER.label, 600, 400)
    panel_terminal = next(i.name for i in panel.interfaces if i.terminal)
    connect(window, "Serial", panel, reader, ports=(panel_terminal, reader.interfaces[0].name))
    (link,) = window.controller.plan.links
    assert link.link_type is LinkType.SERIAL
    ends = [window.controller.plan.interface_for(link.a_device_id, link.a_interface_id),
            window.controller.plan.interface_for(link.b_device_id, link.b_interface_id)]
    assert [e.name for e in ends] == [panel_terminal, reader.interfaces[0].name]
    assert all(e.terminal for e in ends)
    window.vlan_panel.refresh()
    # Terminals carry no VLAN: the legend counts only the network ports,
    # and the reader, all terminals, is on no VLAN at all.
    network_ports = sum(1 for d in window.controller.plan.devices
                        for i in d.interfaces if not i.terminal)
    usage = {u.vlan_id: u for u in window.controller.vlan_usage()}
    assert sum(u.interface_count for u in usage.values()) == network_ports
    assert all(i.terminal for i in reader.interfaces)
    assert all(reader.name not in u.device_names for u in usage.values())
    assert set(window.vlan_panel._checkboxes) == set(usage)


# ----------------------------------------------------- properties dialog
def test_properties_dialog_edits_reach_the_card_and_undo_as_one_step(window):
    """README: Device properties, Interfaces, MAC addresses, VLANs per
    interface, Status tags. Edit the real widgets, press OK, and the card
    shows it; one Ctrl+Z puts everything back."""
    sw = place(window, "Switch", 300, 300)
    port = sw.interfaces[0].name
    before_card = card_of(window, sw)

    def edit(d):
        d._general.model_edit.setText("C9300-24T")
        d._general.status_combo.setCurrentIndex(
            d._general.status_combo.findData(DeviceStatus.BROKEN))
        d._general.loopback_edit.setText("10.255.0.1/32")
        row = row_named(d, port)
        t = d._interfaces.table
        t.item(row, COL_IP).setText("10.0.1.1/24")
        t.item(row, COL_MAC).setText("aa:bb:cc:00:11:22")
        mode = t.cellWidget(row, COL_VLAN_MODE)
        mode.setCurrentIndex(mode.findData(VlanMode.TRUNK))
        t.item(row, COL_VLANS).setText("10,20")

    edit_properties(window, sw, edit)

    sw = window.controller.plan.devices[-1]
    iface = sw.interfaces[0]
    assert (sw.device_model, sw.status, sw.loopback_ip) == (
        "C9300-24T", DeviceStatus.BROKEN, "10.255.0.1/32")
    assert (iface.ip_address, iface.mac_address) == ("10.0.1.1/24", "aa:bb:cc:00:11:22")
    card = card_of(window, sw)
    first = card.iface_blocks[0]
    assert "10.0.1.1/24" in first.top and first.mac == "aa:bb:cc:00:11:22"
    assert first.vlan == "Trunk: 10,20"
    assert card.striped and card.loopback_line == "Loopback: 10.255.0.1/32"

    trigger(window, "Edit/Undo")
    sw = window.controller.plan.devices[-1]
    assert sw.status is DeviceStatus.ACTIVE and sw.device_model == ""
    assert card_of(window, sw).iface_blocks[0] == before_card.iface_blocks[0]
    trigger(window, "Edit/Redo")
    assert window.controller.plan.devices[-1].status is DeviceStatus.BROKEN


def test_add_interface_button_adds_a_port_that_reaches_the_device(window):
    """README: Interfaces. The Add interface button, not a helper."""
    sw = place(window, "Switch", 300, 300)
    count = len(sw.interfaces)

    def edit(d):
        add = next(b for b in d._interfaces.findChildren(QPushButton)
                   if b.text() == "Add interface")
        add.click()
        row = d._interfaces.table.rowCount() - 1
        d._interfaces.table.item(row, 0).setText("Gi9/9")
        d._interfaces.table.item(row, COL_IP).setText("192.0.2.9/24")

    edit_properties(window, sw, edit)
    sw = window.controller.plan.devices[-1]
    assert len(sw.interfaces) == count + 1
    assert (sw.interfaces[-1].name, sw.interfaces[-1].ip_address) == ("Gi9/9", "192.0.2.9/24")


def test_a_port_speed_edit_carries_its_cable_and_undoes_once(window):
    """README: Link labels and speed. Change a cabled port's speed in the
    dialog, the link follows, and one Ctrl+Z reverts both."""
    sw = place(window, "Switch", 200, 200)
    rtr = place(window, "Router", 600, 200)
    connect(window, "Ethernet", sw, rtr)
    before = window.controller.plan.links[0].bandwidth_mbps
    assert before == 1000  # both ends are 1 Gbps ports
    port = sw.interfaces[0].name

    def edit(d):
        speed = d._interfaces.table.cellWidget(row_named(d, port), COL_MAX_SPEED)
        speed.setText("0.1")  # in the row's unit, Gbps: 100 Mbps, slower than the far end

    edit_properties(window, sw, edit)
    assert window.controller.plan.devices[0].interfaces[0].max_speed_mbps == 100
    assert window.controller.plan.links[0].bandwidth_mbps == 100
    trigger(window, "Edit/Undo")
    assert window.controller.plan.devices[0].interfaces[0].max_speed_mbps == 1000
    assert window.controller.plan.links[0].bandwidth_mbps == before


# ------------------------------------------------------------ menu actions
def test_delete_selected_and_undo_restore_the_cables(window):
    """README: Deleting. Edit → Delete selected removes a device with its
    cables; Ctrl+Z brings both back on the same ports."""
    sw = place(window, "Switch", 200, 200)
    rtr = place(window, "Router", 600, 200)
    connect(window, "Ethernet", sw, rtr)
    connect(window, "Ethernet", sw, rtr)
    ports = sorted((ln.a_interface_id, ln.b_interface_id)
                   for ln in window.controller.plan.links)
    window.canvas._scene._device_items[rtr.id].setSelected(True)
    with patch("netplanner.gui.canvas.PlainMessageBox.question",
               return_value=QMessageBox.StandardButton.Yes):
        trigger(window, "Edit/Delete selected")
    assert [d.id for d in window.controller.plan.devices] == [sw.id]
    assert window.controller.plan.links == []
    trigger(window, "Edit/Undo")
    assert sorted((ln.a_interface_id, ln.b_interface_id)
                  for ln in window.controller.plan.links) == ports
    assert rtr.id in window.canvas._scene._device_items


def test_zoom_actions_scale_the_view_and_reset(window):
    """README: Zoom."""
    start = window.canvas.transform().m11()
    trigger(window, "View/Zoom In")
    zoomed = window.canvas.transform().m11()
    assert zoomed > start
    trigger(window, "View/Zoom Out")
    trigger(window, "View/Zoom Out")
    assert window.canvas.transform().m11() < start
    trigger(window, "View/Reset Zoom")
    assert window.canvas.transform().m11() == pytest.approx(1.0)


def test_zoom_in_answers_ctrl_equal_as_well_as_the_standard_key(window):
    """README: Zoom. Ctrl+= is the unshifted key the docs promise (#168)."""
    zoom_in = next(a for a in window.findChildren(QAction) if a.text() == "Zoom &In")
    keys = [k.toString() for k in zoom_in.shortcuts()]
    assert keys[0] == "Ctrl+="  # the one the menu shows
    standard = QKeySequence.keyBindings(QKeySequence.StandardKey.ZoomIn)
    assert all(k.toString() in keys for k in standard)
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)  # shortcuts fire in the active window only
    window.canvas.setFocus()
    start = window.canvas.transform().m11()
    QTest.keyClick(window.canvas, Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier)
    assert window.canvas.transform().m11() > start


def test_zoom_in_shortcuts_list_ctrl_equal_once():
    """A platform that already binds Ctrl+= doesn't get it twice."""
    from netplanner.gui.main_window import zoom_in_shortcuts

    ctrl_equal = QKeySequence("Ctrl+=")
    with patch.object(QKeySequence, "keyBindings", return_value=[ctrl_equal]):
        assert zoom_in_shortcuts() == [ctrl_equal]


def test_show_device_details_toggles_cards_to_compact_nodes(window):
    """README: Device cards."""
    sw = place(window, "Switch", 300, 300)

    def item():  # the toggle rebuilds the scene, so look the card up afresh
        return window.canvas._scene._device_items[sw.id]

    full = item().boundingRect()
    trigger(window, "View/Show device details")
    assert not item()._details_on()
    assert item().boundingRect().height() < full.height()
    trigger(window, "View/Show device details")
    assert item()._details_on() and item().boundingRect() == full


@pytest.mark.parametrize("algorithm", ["Spring", "Circular", "Kamada-Kawai"])
def test_auto_layout_separates_cards_and_undoes(window, algorithm):
    """README: Auto-layout, with each of its three algorithms (#111). Plan →
    Auto layout spreads the devices so no two cards overlap, and Ctrl+Z puts
    every one back where it was."""
    # 100 px apart: each click lands just clear of the last card (190 px
    # wide), so the cards start out overlapping.
    devices = [place(window, "Switch", 100 * n, 300) for n in range(1, 5)]

    def overlapping():
        rects = [window.canvas._scene._device_items[d.id].sceneBoundingRect()
                 for d in devices]
        return any(a.intersects(b) for n, a in enumerate(rects) for b in rects[n + 1:])

    assert overlapping()
    connect(window, "Ethernet", devices[0], devices[1])
    connect(window, "Ethernet", devices[1], devices[2])
    placed = [(d.x, d.y) for d in window.controller.plan.devices]
    ran = []
    real = window.controller.run_auto_layout
    with patch.object(window.controller, "run_auto_layout",
                      lambda name: (ran.append(name), real(name))):
        trigger(window, f"Plan/Auto layout/{algorithm}")
    assert ran == [{"Spring": "spring", "Circular": "circular",
                    "Kamada-Kawai": "kamada_kawai"}[algorithm]]
    assert [(d.x, d.y) for d in window.controller.plan.devices] != placed
    assert not overlapping()
    trigger(window, "Edit/Undo")
    assert [(d.x, d.y) for d in window.controller.plan.devices] == placed


def test_validate_reports_duplicate_ips_and_macs(window):
    """README: Validation. Two devices given the same IP and MAC through the
    properties dialog; Plan → Validate names both problems."""
    a = place(window, "Switch", 200, 200)
    b = place(window, "Router", 600, 200)
    for device in (a, b):
        port = device.interfaces[0].name

        def edit(d, port=port):
            row = row_named(d, port)
            d._interfaces.table.item(row, COL_IP).setText("10.0.0.1/24")
            d._interfaces.table.item(row, COL_MAC).setText("aa:aa:aa:aa:aa:aa")

        edit_properties(window, device, edit)
    shown = {}
    with patch("netplanner.gui.main_window.PlainMessageBox.warning",
               lambda parent, title, text: shown.update(title=title, text=text)):
        trigger(window, "Plan/Validate")
    assert shown["title"] == "Validation issues"
    assert "10.0.0.1" in shown["text"] and "aa:aa:aa:aa:aa:aa" in shown["text"].lower()


def test_validate_with_no_issues_says_so(window):
    connect(window, "Ethernet", place(window, "Switch", 200, 200),
            place(window, "Router", 600, 200))
    shown = {}
    with patch("netplanner.gui.main_window.PlainMessageBox.information",
               lambda parent, title, text: shown.update(title=title, text=text)):
        trigger(window, "Plan/Validate")
    assert shown == {"title": "Validation", "text": "No issues found."}


# ------------------------------------------------------------- VLAN legend
def test_ticking_a_vlan_dims_devices_and_ports_outside_it(window):
    """README: VLAN highlighting."""
    member = place(window, "Switch", 200, 200)
    other = place(window, "Router", 600, 200)
    port = member.interfaces[0].name

    def edit(d):
        row = row_named(d, port)
        d._interfaces.table.item(row, COL_VLANS).setText("30")

    edit_properties(window, member, edit)
    # The legend picked up VLAN 30 by itself; tick it as a user would.
    window.vlan_panel._checkboxes[30].setChecked(True)
    assert window.canvas._scene.vlan_filter == {30}
    member = window.controller.plan.devices[0]
    assert card_of(window, member).matches_filter
    assert card_of(window, member).iface_blocks[0].matches_filter
    assert not card_of(window, member).iface_blocks[1].matches_filter
    assert not card_of(window, other).matches_filter



# ------------------------------------------------------ templates & configs
def test_apply_template_in_properties_gives_the_model_its_ports(window):
    """README: Equipment templates. General → Apply template…, then OK."""
    from netplanner.domain.catalog import find_template
    from netplanner.gui.template_picker import TemplatePickerDialog

    template = find_template("Cisco/C9200L-24T-4X")
    sw = place(window, "Switch", 300, 300)

    def edit(d):
        with patch.object(TemplatePickerDialog, "exec", return_value=1), patch.object(
            TemplatePickerDialog, "selected_template", return_value=template
        ):
            d._general.apply_template_btn.click()

    edit_properties(window, sw, edit)
    sw = window.controller.plan.devices[-1]
    assert (sw.manufacturer, sw.device_model) == ("Cisco", "C9200L-24T-4X")
    assert [i.name for i in sw.interfaces] == [p.name for p in template.ports]
    assert card_of(window, sw).device_model.endswith("C9200L-24T-4X")
    trigger(window, "Edit/Undo")
    assert window.controller.plan.devices[-1].device_model == ""


def test_import_a_config_then_sync_its_interfaces(window, tmp_path):
    """README: Configuration files, Sync interfaces from a config. Import a
    file in the Configs tab, sync from it, press OK: the config is on the
    card, its IP is on the port, and Ctrl+Z takes back the config, then the
    sync (two steps, by design)."""
    sw = place(window, "Switch", 300, 300)
    port = sw.interfaces[0].name
    cfg = tmp_path / "sw.cfg"
    cfg.write_text(
        "version 17.9\nhostname sw\n!\n"
        f"interface {port}\n description uplink\n ip address 10.9.9.1 255.255.255.0\n!\n"
        "end\n"
    )
    told = []

    def edit(d):
        with patch("netplanner.gui.dialogs.QFileDialog.getOpenFileNames",
                   return_value=([str(cfg)], "")):
            next(b for b in d._configs.findChildren(QPushButton)
                 if b.text() == "Import config…").click()
        d._configs.table.selectRow(0)
        with patch("netplanner.gui.dialogs.PlainMessageBox.information",
                   lambda parent, title, text: told.append(text)):
            next(b for b in d._configs.findChildren(QPushButton)
                 if b.text().startswith("Sync interfaces")).click()

    edit_properties(window, sw, edit)
    assert told and told[0].startswith("Synced 1 interface")
    sw = window.controller.plan.devices[-1]
    assert [(c.filename, c.config_format.name) for c in sw.configs] == [("sw.cfg", "CISCO_IOS")]
    assert sw.interfaces[0].ip_address == "10.9.9.1/24"
    assert card_of(window, sw).config_line == "1 config file attached"
    trigger(window, "Edit/Undo")
    assert window.controller.plan.devices[-1].configs == []
    assert window.controller.plan.devices[-1].interfaces[0].ip_address == "10.9.9.1/24"
    trigger(window, "Edit/Undo")
    assert window.controller.plan.devices[-1].interfaces[0].ip_address != "10.9.9.1/24"


def test_mismatched_optics_on_a_cable_are_reported(window):
    """README: Transceivers and cabling. An SR optic at one end of a fiber
    and an LR at the other, fitted in the dialog, are flagged by Validate."""
    a = place(window, "Switch", 200, 200)
    b = place(window, "Switch", 600, 200)
    for device, optic in ((a, "10GBASE-SR"), (b, "10GBASE-LR")):
        port = device.interfaces[0].name

        def edit(d, port=port, optic=optic):
            from netplanner.gui.dialogs import COL_CAGE, COL_MODULE

            row = row_named(d, port)
            cage = d._interfaces.table.cellWidget(row, COL_CAGE)
            cage.setCurrentIndex(cage.findData("SFP+"))
            module = d._interfaces.table.cellWidget(row, COL_MODULE)
            index = next(i for i in range(module.count()) if optic in module.itemText(i))
            module.setCurrentIndex(index)

        edit_properties(window, device, edit)
    connect(window, "Fiber", a, b)
    shown = {}
    with patch("netplanner.gui.main_window.PlainMessageBox.warning",
               lambda parent, title, text: shown.update(text=text)):
        trigger(window, "Plan/Validate")
    assert "10GBASE-SR" in shown["text"] and "10GBASE-LR" in shown["text"]


# ---------------------------------------------------- recent files & export
def test_a_deleted_recent_project_drops_out_of_open_recent(app, controller, tmp_path):
    """README: Recent projects. A file deleted since it was opened is
    dropped from the menu, quietly."""
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.recent_files import add_recent_file

    settings = QSettings(str(tmp_path / "recent.ini"), QSettings.Format.IniFormat)
    kept, gone = tmp_path / "kept.netplan", tmp_path / "gone.netplan"
    for path in (kept, gone):
        controller.export_project(path)
        add_recent_file(path, settings)
    gone.unlink()
    window = MainWindow(controller, settings=settings)
    try:
        window._recent_menu.aboutToShow.emit()  # what opening File → Open Recent does
        assert [a.data() for a in window._recent_menu.actions()] == [str(kept)]
    finally:
        window.close()
        window.deleteLater()


def test_export_png_shows_a_broken_device_striped(window, tmp_path):
    """README: Status tags, Export. Mark a device Broken in the dialog, then
    File → Export PNG: the image differs from the same plan exported Active."""
    from PIL import Image

    sw = place(window, "Switch", 300, 300)
    active, broken = tmp_path / "active.png", tmp_path / "broken.png"
    with patch("netplanner.gui.main_window.QFileDialog.getSaveFileName",
               return_value=(str(active), "")):
        trigger(window, "File/Export PNG…")

    def edit(d):
        d._general.status_combo.setCurrentIndex(
            d._general.status_combo.findData(DeviceStatus.BROKEN))

    edit_properties(window, sw, edit)
    with patch("netplanner.gui.main_window.QFileDialog.getSaveFileName",
               return_value=(str(broken), "")):
        trigger(window, "File/Export PNG…")
    a, b = Image.open(active), Image.open(broken)
    assert a.size == b.size and a.tobytes() != b.tobytes()


# ------------------------------------------------------------------ subnets
def _subnets_dialog_run(edit):
    """Patch SubnetsDialog.exec: edit the real dialog, then press OK the way
    the button box does (accept, which may refuse)."""
    from netplanner.gui.subnets_dialog import SubnetsDialog

    def run(dialog):
        edit(dialog)
        dialog.accept()
        return dialog.result()

    return patch.object(SubnetsDialog, "exec", run)


def _type_row(dialog, cidr: str, name: str) -> None:
    from netplanner.gui.subnets_dialog import COL_CIDR, COL_NAME

    dialog.add_btn.click()
    row = dialog.table.rowCount() - 1
    dialog.table.item(row, COL_CIDR).setText(cidr)
    dialog.table.item(row, COL_NAME).setText(name)


def test_subnets_added_in_the_editor_are_checked_by_validate(window):
    """README: Validation (overlapping subnets), #112. Plan → Subnets…, add
    two subnets that overlap, OK; Validate names them; one Ctrl+Z removes
    both."""
    connect(window, "Ethernet", place(window, "Switch", 200, 200),
            place(window, "Router", 600, 200))

    def edit(d):
        _type_row(d, "10.0.0.0/16", "Campus")
        _type_row(d, "10.0.1.0/24", "Servers")

    with _subnets_dialog_run(edit):
        trigger(window, "Plan/Subnets…")
    assert sorted((s.cidr, s.name) for s in window.controller.plan.subnets.values()) == [
        ("10.0.0.0/16", "Campus"), ("10.0.1.0/24", "Servers")]
    shown = {}
    with patch("netplanner.gui.main_window.PlainMessageBox.warning",
               lambda parent, title, text: shown.update(text=text)):
        trigger(window, "Plan/Validate")
    assert "Subnets 10.0.0.0/16 and 10.0.1.0/24 overlap" in shown["text"]
    trigger(window, "Edit/Undo")
    assert window.controller.plan.subnets == {}


def test_the_subnets_editor_refuses_a_cidr_that_is_not_a_network(window):
    refused = []

    def edit(d):
        _type_row(d, "10.0.1.1/24", "")  # host bits set
        _type_row(d, "", "")  # blank: dropped, not refused

    with _subnets_dialog_run(edit), patch(
        "netplanner.gui.subnets_dialog.PlainMessageBox.warning",
        lambda parent, title, text: refused.append(text),
    ):
        trigger(window, "Plan/Subnets…")
    assert refused and refused[0].startswith("Row 1: '10.0.1.1/24' is not a network address")
    assert window.controller.plan.subnets == {}


def test_the_subnets_editor_keeps_ids_and_vlans_and_removes_rows(app, controller):
    from netplanner.domain.entities import Subnet
    from netplanner.gui.subnets_dialog import COL_CIDR, COL_NAME, SubnetsDialog

    kept = Subnet(cidr="10.0.1.0/24", name="Servers", vlan_id="v10")
    dropped = Subnet(cidr="10.0.2.0/24", name="Users")
    dialog = SubnetsDialog([kept, dropped])
    dialog.table.item(0, COL_NAME).setText("Server farm")
    dialog.table.item(0, COL_CIDR).setText(" 10.0.1.0/25 ")
    dialog.table.selectRow(1)
    dialog.remove_btn.click()
    _type_row(dialog, "10.9.0.0/24", "")
    _type_row(dialog, "", "")  # a blank row is dropped, not kept as a subnet
    assert dialog.problems() == []
    result = dialog.result_subnets()
    assert [(s.id, s.cidr, s.name, s.vlan_id) for s in result[:1]] == [
        (kept.id, "10.0.1.0/25", "Server farm", "v10")]
    assert [(s.cidr, s.vlan_id) for s in result[1:]] == [("10.9.0.0/24", None)]
    assert result[1].id not in (kept.id, dropped.id)
    dialog.deleteLater()


def test_cancel_or_an_unchanged_ok_leaves_the_subnets_and_undo_stack_alone(window):
    from netplanner.domain.entities import Subnet
    from netplanner.gui.subnets_dialog import SubnetsDialog

    window.controller.set_subnets([Subnet(cidr="10.0.0.0/24")])
    depth = len(window.controller.commands._undo)
    with patch.object(SubnetsDialog, "exec", lambda d: (_type_row(d, "10.1.0.0/24", ""), 0)[1]):
        trigger(window, "Plan/Subnets…")
    with patch.object(SubnetsDialog, "exec", lambda d: 1):
        trigger(window, "Plan/Subnets…")
    assert [s.cidr for s in window.controller.plan.subnets.values()] == ["10.0.0.0/24"]
    assert len(window.controller.commands._undo) == depth


def test_the_subnets_editor_refuses_a_name_without_a_network_or_a_bare_address(app):
    from netplanner.domain.entities import Subnet
    from netplanner.gui.subnets_dialog import COL_CIDR, SubnetsDialog

    dialog = SubnetsDialog([Subnet(cidr="10.0.1.0/24", name="Servers")])
    dialog.table.item(0, COL_CIDR).setText("")  # cleared, meaning to retype
    _type_row(dialog, "10.0.2.0", "Users")  # no prefix: would be a /32
    assert dialog.problems() == [
        "Row 1: a subnet needs a network, such as 10.0.1.0/24; fix the row or remove it",
        "Row 2: '10.0.2.0' needs a prefix length, such as 10.0.2.0/24; fix the row or remove it",
    ]
    dialog.deleteLater()


def test_the_subnets_editor_stores_a_canonical_prefix_and_leaves_untouched_rows(app):
    from netplanner.domain.entities import Subnet
    from netplanner.gui.subnets_dialog import SubnetsDialog

    imported = Subnet(cidr="10.0.1.0/24 ", name="Users ")  # as a file might have it
    dialog = SubnetsDialog([imported])
    assert dialog.result_subnets() == [imported]  # untouched: kept exactly
    _type_row(dialog, "10.0.2.0/255.255.255.0", "Mask form")
    assert dialog.problems() == []
    assert [s.cidr for s in dialog.result_subnets()] == ["10.0.1.0/24 ", "10.0.2.0/24"]
    dialog.deleteLater()


def test_add_subnet_starts_editing_the_new_row_and_enter_does_not_add_again(app):
    from PyQt6.QtWidgets import QAbstractItemView

    from netplanner.gui.subnets_dialog import SubnetsDialog

    dialog = SubnetsDialog([])
    dialog.show()
    dialog.add_btn.click()
    assert dialog.table.state() is QAbstractItemView.State.EditingState
    assert not dialog.add_btn.autoDefault() and not dialog.remove_btn.autoDefault()
    dialog.close()
    dialog.deleteLater()


def test_removing_a_subnet_clears_interfaces_pointing_at_it_until_undo(controller):
    from netplanner.domain.entities import Subnet

    sw = controller.add_device("sw", DeviceType.SWITCH, 0, 0)
    subnet = Subnet(cidr="10.0.1.0/24")
    controller.set_subnets([subnet])
    sw.interfaces[0].subnet_id = subnet.id  # as an imported plan can set it
    controller.set_subnets([])
    assert sw.interfaces[0].subnet_id is None
    controller.undo()
    assert sw.interfaces[0].subnet_id == subnet.id
    assert list(controller.plan.subnets) == [subnet.id]


def test_canvas_labels_draw_a_line_break_as_a_space(window):
    """#122: the exports draw a label with a line break on one line (#120);
    the canvas now does too, rather than stacking it over the next line."""
    from PyQt6.QtGui import QImage, QPainter
    from PyQt6.QtWidgets import QGraphicsSimpleTextItem

    controller = window.controller
    sw = controller.add_device("core\nswitch", DeviceType.SWITCH, 0, 0)
    rtr = controller.add_device("edge\r\nrouter", DeviceType.ROUTER, 400, 0)
    sw.interfaces[0].name = "Gi0/1\nuplink"
    controller.add_link(sw.id, rtr.id, LinkType.ETHERNET, "line\u2028label",
                        a_interface_id=sw.interfaces[0].id, b_interface_id=rtr.interfaces[0].id)
    controller.add_site("Server\nroom", -200, -200, width=900, height=600)
    scene = window.canvas._scene
    scene.rebuild()

    card = card_of(window, sw)
    assert card.name == "core switch" and card.iface_blocks[0].top.startswith("Gi0/1 uplink")
    labels = [i.text() for i in scene.items() if isinstance(i, QGraphicsSimpleTextItem)]
    assert "line label" in labels and "Gi0/1 uplink" in labels
    assert not any("\n" in t or "\u2028" in t for t in labels)
    assert card_of(window, rtr).name == "edge router"  # "\r\n" is one break
    # What the compact card, the site header and the link summary draw.
    assert scene._device_items[sw.id].compact_label() == "core switch\nswitch"
    from netplanner.export.labels import site_title

    assert site_title("Server\nroom") == "Server room"
    assert site_title("\n\r\n ") == "(unnamed site)"  # only breaks: no name to show
    link_item = next(i for i in scene.items() if isinstance(i, LinkItem))
    assert "\n" not in link_item._endpoint_summary()
    # Paint both card styles and the site, through the code paths that draw them.
    for details in (True, False):
        window.canvas.set_show_details(details)
        image = QImage(1200, 900, QImage.Format.Format_ARGB32)
        painter = QPainter(image)
        scene.render(painter)
        painter.end()


def test_view_panels_brings_a_closed_dock_back(window):
    """A closed Palette has a menu way back: View → Panels (#170)."""
    dock = window.palette_dock
    toggle = dock.toggleViewAction()
    assert toggle.isChecked()
    dock.close()
    assert dock.isHidden()
    assert not toggle.isChecked()  # the menu's tick follows the dock
    trigger(window, f"View/Panels/{dock.windowTitle()}")
    assert not dock.isHidden()
    assert toggle.isChecked()
    view = next(a.menu() for a in window.menuBar().actions() if a.text() == "&View")
    menu = next(a.menu() for a in view.actions() if a.text() == "&Panels")
    titles = [a.text() for a in menu.actions()]
    assert titles == [window.palette_dock.windowTitle(),
                      window.properties_panel.windowTitle(),
                      window.vlan_panel.windowTitle()]


def test_properties_dock_points_to_where_editing_lives(window):
    """The dock is a placeholder (#75), so it says how to edit, not "select" (#169)."""
    from PyQt6.QtWidgets import QLabel

    from netplanner.gui.panels import PropertiesPanel

    dock = window.findChild(PropertiesPanel)
    text = " ".join(label.text() for label in dock.findChildren(QLabel))
    assert "Select a device" not in text
    # The entry it names is the one a device's right-click menu really has.
    sw = place(window, "Switch", 300, 300)
    seen: list[str] = []

    def record(menu, *_args):
        seen.extend(a.text() for a in menu.actions())
        return None

    class RightClick:
        def screenPos(self):
            return QPoint(0, 0)

        def accept(self):
            pass

    with patch.object(QMenu, "exec", record):
        window.canvas._scene._device_items[sw.id].contextMenuEvent(RightClick())
    named = [entry for entry in seen if entry and entry in text]
    assert named, f"dock names none of {seen}"
