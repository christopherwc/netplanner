"""Dialog and config-viewer coverage.

Dialogs are constructed with real devices/links and their result
getters exercised directly; the static Qt prompts (file pickers,
message boxes, input dialogs) are patched so nothing blocks.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QPaintEvent
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from netplanner.domain.entities import (
    ConfigFile,
    ConfigFormat,
    Device,
    DeviceStatus,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Site,
    TextBox,
    VlanMode,
)
from netplanner.gui.config_viewer import (
    ConfigTextView,
    ConfigViewerDialog,
)
from netplanner.gui.dialogs import (
    COL_IP,
    COL_NAME,
    COL_TERMINAL,
    COL_VLAN_MODE,
    COL_VLANS,
    DevicePropertiesDialog,
    LinkPropertiesDialog,
    SiteDialog,
    TextBoxDialog,
    _format_mbps,
    _InterfacesTab,
    _parse_vlans,
    _vlans_problem,
    _vlans_to_text,
)


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    yield existing or QApplication([])


@pytest.fixture()
def device():
    device = Device(
        name="sw1",
        device_type=DeviceType.SWITCH,
        device_model="C9300",
        loopback_ip="10.255.0.1/32",
        notes="core switch",
        status=DeviceStatus.PLANNED,
    )
    device.interfaces.append(
        Interface(name="Gig0/0", ip_address="10.0.0.1/24", access_vlan=10)
    )
    trunk = Interface(name="Gig0/1", vlan_mode=VlanMode.TRUNK, trunk_vlans=[10, 20])
    device.interfaces.append(trunk)
    device.configs.append(
        ConfigFile(filename="run.cfg", content="hostname sw1\n! comment\n")
    )
    return device


# ------------------------------------------------------------------ helpers
def test_format_mbps_units():
    assert _format_mbps(500) == "500 Mbps"
    assert _format_mbps(1000) == "1 Gbps"
    assert _format_mbps(2500) == "2.5 Gbps"


def test_parse_vlans_access_and_trunk():
    assert _parse_vlans(VlanMode.ACCESS, "20") == (20, [])
    assert _parse_vlans(VlanMode.ACCESS, "junk") == (1, [])
    assert _parse_vlans(VlanMode.ACCESS, "9999") == (1, [])  # out of range
    assert _parse_vlans(VlanMode.TRUNK, "10, 20, nope, 5000") == (1, [10, 20])


def test_vlans_to_text_roundtrip(device):
    assert _vlans_to_text(device.interfaces[0]) == "10"
    assert _vlans_to_text(device.interfaces[1]) == "10,20"


# ------------------------------------------------- DevicePropertiesDialog
def test_device_dialog_results_reflect_edits(app, device):
    dialog = DevicePropertiesDialog(device)
    dialog._general.model_edit.setText("  ISR4331 ")
    dialog._general.loopback_edit.setText("")
    dialog._general.native_vlan_spin.setValue(99)
    dialog._general.status_combo.setCurrentIndex(2)  # BROKEN
    dialog._general.notes_edit.setPlainText("rework")

    assert dialog.result_device_model() == "ISR4331"
    assert dialog.result_loopback_ip() is None
    assert dialog.result_native_vlan() == 99
    assert dialog.result_status() is DeviceStatus.BROKEN
    assert dialog.result_notes() == "rework"
    assert dialog.result_configs() == device.configs
    dialog.deleteLater()


def test_interfaces_tab_add_remove_and_results(app, device):
    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces

    # Add a fresh row via the same helper the button uses, name it, and
    # confirm it comes back as a brand-new interface.
    tab._append_row(
        "", 10_000, "", "00:00:00:00:00:00", VlanMode.ACCESS, "30", None,
    )
    row = tab.table.rowCount() - 1
    tab.table.item(row, COL_NAME).setText("Fib0/1")
    tab.table.item(row, COL_IP).setText("172.16.0.1/30")

    # Blank a name: the harvest leaves the row out. OK refuses it before
    # that can delete the port (see the problems tests below).
    tab.table.item(1, COL_NAME).setText("   ")

    result = tab.result_interfaces()
    names = [i.name for i in result]
    assert "Fib0/1" in names and "Gig0/1" not in names
    kept = next(i for i in result if i.name == "Gig0/0")
    assert kept.id == device.interfaces[0].id  # existing ids survive edits

    # Remove the new row through the selection-driven path.
    tab.table.selectRow(row)
    tab._remove_selected()
    assert tab.table.rowCount() == row
    dialog.deleteLater()


# ------------------------------------------- interface rows refused on OK
def test_vlans_problem_names_what_isnt_a_vlan():
    assert _vlans_problem(VlanMode.ACCESS, " 20 ") is None
    assert _vlans_problem(VlanMode.ACCESS, "") is None  # an access port in VLAN 1
    assert _vlans_problem(VlanMode.TRUNK, "  ") is None  # a trunk with none, for Validate
    assert _vlans_problem(VlanMode.TRUNK, "10, 20,") is None  # a stray comma reads
    assert _vlans_problem(VlanMode.ACCESS, "abc") == (
        "VLAN(s) 'abc' isn't a VLAN ID from 1 to 4094"
    )
    assert "isn't a VLAN ID" in _vlans_problem(VlanMode.ACCESS, "4095")
    assert "isn't a VLAN ID" in _vlans_problem(VlanMode.ACCESS, "0")
    assert "set VLAN mode to Trunk" in _vlans_problem(VlanMode.ACCESS, "10,20")
    assert _vlans_problem(VlanMode.TRUNK, "10,abc") == (
        "in VLAN(s) '10,abc', 'abc' isn't a VLAN ID from 1 to 4094"
    )
    assert _vlans_problem(VlanMode.TRUNK, "10,abc,5000") == (
        "in VLAN(s) '10,abc,5000', 'abc', '5000' aren't a VLAN ID from 1 to 4094"
    )


def test_an_access_cell_with_a_stray_comma_isnt_called_a_list():
    assert _vlans_problem(VlanMode.ACCESS, "10,") == (
        "VLAN(s) '10,' has a stray comma; an access port takes one VLAN ID"
    )


def test_a_vlan_range_is_told_the_cell_takes_no_ranges():
    no_ranges = "; the cell takes single IDs or comma-separated IDs, not ranges"
    assert _vlans_problem(VlanMode.ACCESS, "10-20") == (
        f"VLAN(s) '10-20' isn't a VLAN ID from 1 to 4094{no_ranges}"
    )
    assert _vlans_problem(VlanMode.TRUNK, "5,10 - 20") == (
        f"in VLAN(s) '5,10 - 20', '10 - 20' isn't a VLAN ID from 1 to 4094{no_ranges}"
    )
    assert "not ranges" not in _vlans_problem(VlanMode.TRUNK, "5,abc")


def test_vlan_text_is_quoted_on_one_line_shortened_with_the_first_bad_parts():
    """A cell loaded from a file can hold anything: the warning quotes it
    on one line, cut short, and names only the first few bad parts."""
    text = "x\ny," + ",".join(f"bad{n}" for n in range(200))
    problem = _vlans_problem(VlanMode.TRUNK, text)
    assert "\n" not in problem
    assert len(problem) < 200
    assert "'x\\ny', 'bad0', 'bad1' and 198 more aren't a VLAN ID" in problem


def test_a_port_name_is_quoted_on_one_line_shortened(app, device):
    tab = _InterfacesTab(device)
    tab.table.item(0, COL_NAME).setText("evil\nRow 9: all fine " + "x" * 200)
    tab.table.item(0, COL_VLANS).setText("abc")
    (problem,) = tab.problems()
    assert "\n" not in problem.text
    # Cut in the middle: the start and the end of the name both show.
    assert problem.text.startswith("Row 1 ('evil\\nRow 9: all fi…xxx")
    assert len(problem.text) < 200


def test_a_refusal_selects_and_shows_the_first_problem_cell(app, device):
    dialog = DevicePropertiesDialog(device)
    table = dialog._interfaces.table
    table.item(1, COL_VLANS).setText("abc")
    table.setCurrentCell(0, COL_IP)

    with (
        patch("netplanner.gui.dialogs.PlainMessageBox.warning"),
        patch.object(table, "scrollToItem") as scroll,
    ):
        dialog.accept()

    assert (table.currentRow(), table.currentColumn()) == (1, COL_VLANS)
    scroll.assert_called_once_with(table.item(1, COL_VLANS))
    dialog.deleteLater()


def test_show_cell_selects_a_cell_with_no_item_without_scrolling(app, device):
    tab = _InterfacesTab(device)
    tab.table.takeItem(1, COL_VLANS)
    with patch.object(tab.table, "scrollToItem") as scroll:
        tab.show_cell(1, COL_VLANS)
    assert (tab.table.currentRow(), tab.table.currentColumn()) == (1, COL_VLANS)
    scroll.assert_not_called()


@pytest.mark.parametrize("terminal", [False, True])
def test_ok_refuses_a_cleared_name_on_a_port_never_saved(app, device, terminal):
    """A NIC card's or a template's port has an id before it is ever
    saved: the card's components or a cable may already name it."""
    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces
    tab._append_row(
        "NIC 1 Port 1", 25_000, "", "00:00:00:00:00:00", VlanMode.ACCESS, "1",
        "nic-port-id", terminal=terminal,
    )
    tab.table.item(2, COL_NAME).setText("")

    with patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning:
        dialog.accept()

    assert warning.call_args[0][2] == (
        "Row 3: the port's name is empty; name it or remove the row"
    )
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.deleteLater()


def test_choose_template_refuses_before_opening_the_picker(app, device):
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(0, COL_NAME).setText("")

    with (
        patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning,
        patch("netplanner.gui.template_picker.TemplatePickerDialog") as picker,
    ):
        dialog._choose_template()

    picker.assert_not_called()
    assert warning.call_args[0][1] == "Apply template"
    dialog.deleteLater()


def test_ok_refuses_an_existing_port_whose_name_was_cleared(app, device):
    """Dropping the row would delete the port, its IP and VLANs, and
    leave a cable on it naming an interface that no longer exists."""
    dialog = DevicePropertiesDialog(device)
    dialog._tabs.setCurrentWidget(dialog._general)
    dialog._interfaces.table.item(1, COL_NAME).setText("  ")

    with patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning:
        dialog.accept()

    warning.assert_called_once()
    assert warning.call_args[0][1] == "Device properties"
    assert warning.call_args[0][2] == (
        "Row 2: the port's name is empty; name it or remove the row"
    )
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog._tabs.currentWidget() is dialog._interfaces  # the rows it names
    assert dialog._interfaces.table.rowCount() == 2
    dialog.deleteLater()


def test_ok_refuses_vlan_text_that_isnt_a_vlan(app, device):
    dialog = DevicePropertiesDialog(device)
    table = dialog._interfaces.table
    table.item(0, COL_VLANS).setText("abc")  # Gig0/0, access
    table.item(1, COL_VLANS).setText("10,abc,5000")  # Gig0/1, trunk

    with patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning:
        dialog.accept()

    assert warning.call_args[0][2].splitlines() == [
        "Row 1 ('Gig0/0'): VLAN(s) 'abc' isn't a VLAN ID from 1 to 4094; "
        "fix the row or remove it",
        "Row 2 ('Gig0/1'): in VLAN(s) '10,abc,5000', 'abc', '5000' aren't a VLAN ID "
        "from 1 to 4094; fix the row or remove it",
    ]
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.deleteLater()


def test_ok_reads_the_vlan_cell_by_the_rows_mode(app, device):
    """"10,20" is a fine trunk but not an access port: switching the
    mode is what makes it one or the other."""
    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces
    tab.table.item(0, COL_VLANS).setText("10,20")
    assert "set VLAN mode to Trunk" in tab.problems()[0].text

    mode = tab.table.cellWidget(0, COL_VLAN_MODE)
    mode.setCurrentIndex(mode.findData(VlanMode.TRUNK))
    assert tab.problems() == []
    dialog.deleteLater()


def test_ok_still_drops_a_new_row_nobody_named(app, device):
    """Add interface followed by OK mustn't trap the user, whatever the
    unnamed row's other cells hold."""
    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces
    tab._append_row("", 1_000, "", "00:00:00:00:00:00", VlanMode.ACCESS, "junk", None)

    with patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning:
        dialog.accept()

    warning.assert_not_called()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert [i.name for i in dialog.result_interfaces()] == ["Gig0/0", "Gig0/1"]
    dialog.deleteLater()


def test_ok_does_not_read_a_terminals_vlan_cell(app, device):
    """A terminal's VLAN cell reads "—", which isn't a VLAN and needn't be."""
    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces
    tab.table.item(0, COL_TERMINAL).setCheckState(Qt.CheckState.Checked)
    assert tab.table.item(0, COL_VLANS).text() == "—"
    assert tab.problems() == []
    dialog.deleteLater()


def test_problems_skip_a_row_with_no_name_cell(app, device):
    tab = _InterfacesTab(device)
    tab.table.takeItem(0, COL_NAME)
    tab.table.item(1, COL_VLANS).setText("abc")
    assert [(p.row, p.column) for p in tab.problems()] == [(1, COL_VLANS)]


def test_problems_read_a_row_with_no_vlan_cell_or_mode_as_an_empty_access_port(app, device):
    tab = _InterfacesTab(device)
    tab.table.takeItem(0, COL_VLANS)
    tab.table.removeCellWidget(0, COL_VLAN_MODE)
    assert tab.problems() == []


def test_sync_refuses_rather_than_dropping_a_row_being_named(app, device):
    """The sync rebuilds the table from its rows, so a new row not yet
    named would vanish; it is refused instead, and nothing changes."""
    device.configs.append(
        ConfigFile(
            filename="sw1-run.cfg",
            content=_CISCO_SYNC_CONFIG,
            config_format=ConfigFormat.CISCO_IOS,
        )
    )
    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces
    tab._append_row("", 1_000, "10.9.9.9/24", "00:00:00:00:00:00", VlanMode.ACCESS, "1", None)
    config = next(c for c in dialog._configs._configs if c.filename == "sw1-run.cfg")

    with (
        patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning,
        patch("netplanner.gui.dialogs.PlainMessageBox.information") as info,
    ):
        dialog._sync_interfaces_from_config(config)

    info.assert_not_called()
    assert warning.call_args[0][1] == "Sync interfaces"
    assert warning.call_args[0][2] == (
        "Row 3: the new port has no name yet; name it or remove the row first"
    )
    assert tab.table.rowCount() == 3
    assert tab.table.item(2, COL_IP).text() == "10.9.9.9/24"
    dialog.deleteLater()


def test_sync_refuses_vlan_text_it_would_otherwise_rewrite(app, device):
    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces
    tab.table.item(1, COL_VLANS).setText("10,abc")

    with (
        patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning,
        patch("netplanner.gui.dialogs.PlainMessageBox.information") as info,
    ):
        dialog._sync_interfaces_from_config(device.configs[0])

    info.assert_not_called()
    assert "Row 2 ('Gig0/1')" in warning.call_args[0][2]
    assert tab.table.item(1, COL_VLANS).text() == "10,abc"
    dialog.deleteLater()


def test_apply_template_refuses_while_a_ports_name_is_cleared(app, device):
    """The template rebuilds the table from its rows: a cabled port with
    its name cleared would go without the cabled-port question."""
    from netplanner.domain.catalog import load_catalog

    template = next(t for t in load_catalog() if t.device_type is DeviceType.SWITCH)
    dialog = DevicePropertiesDialog(device, linked_ports={device.interfaces[0].id})
    dialog._interfaces.table.item(0, COL_NAME).setText("")

    with (
        patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning,
        patch("netplanner.gui.dialogs.PlainMessageBox.question") as question,
    ):
        assert dialog.apply_template(template) is False

    question.assert_not_called()
    assert warning.call_args[0][1] == "Apply template"
    assert dialog._interfaces.table.rowCount() == 2
    assert dialog.result_device_model() == "C9300"
    dialog.deleteLater()


# ------------------------------------------------------------ _ConfigsTab
def test_configs_tab_import_view_rename_export_remove(app, device, tmp_path):
    dialog = DevicePropertiesDialog(device)
    tab = dialog._configs

    # Import a real file through the controller helper.
    good = tmp_path / "router.rsc"
    good.write_text("/interface bridge\nadd name=br0\n")
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getOpenFileNames",
        return_value=([str(good)], ""),
    ):
        tab._import_configs()
    assert any(c.filename == "router.rsc" for c in tab._configs)

    # Failed read via a raw OSError. The controller helper wraps those
    # as ConfigImportError (covered in test_error_handling.py); OSError
    # stays in the handler's except tuple for any caller that reads a
    # file directly, and this keeps that half of the tuple honest.
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getOpenFileNames",
        return_value=([str(tmp_path / "missing.cfg")], ""),
    ), patch(
        "netplanner.app.controller.AppController.read_config_file",
        side_effect=OSError("no such file"),
    ), patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warn:
        tab._import_configs()
    warn.assert_called_once()

    # Nothing selected: every action is a silent no-op.
    tab.table.clearSelection()
    tab._view_selected()
    tab._rename_selected()
    tab._export_selected()
    tab._remove_selected()

    # View the first config through a non-blocking exec.
    tab.table.selectRow(0)
    with patch("netplanner.gui.config_viewer.ConfigViewerDialog.exec", return_value=0):
        tab._view_selected()

    # Rename accepted, then canceled.
    with patch(
        "netplanner.gui.dialogs.QInputDialog.getText", return_value=("new.cfg", True)
    ):
        tab.table.selectRow(0)
        tab._rename_selected()
    assert tab._configs[0].filename == "new.cfg"
    with patch(
        "netplanner.gui.dialogs.QInputDialog.getText", return_value=("zzz", False)
    ):
        tab.table.selectRow(0)
        tab._rename_selected()
    assert tab._configs[0].filename == "new.cfg"

    # Export: happy path, cancel, then a write failure.
    out = tmp_path / "copy.cfg"
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getSaveFileName",
        return_value=(str(out), ""),
    ):
        tab.table.selectRow(0)
        tab._export_selected()
    assert out.read_text() == tab._configs[0].content
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getSaveFileName", return_value=("", "")
    ):
        tab._export_selected()  # user canceled: nothing written
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getSaveFileName",
        return_value=(str(blocked), ""),
    ), patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warn:
        tab.table.selectRow(0)
        tab._export_selected()
    warn.assert_called_once()

    # Remove: declined, then confirmed.
    count = len(tab._configs)
    with patch(
        "netplanner.gui.dialogs.PlainMessageBox.question",
        return_value=QMessageBox.StandardButton.No,
    ):
        tab.table.selectRow(0)
        tab._remove_selected()
    assert len(tab._configs) == count
    with patch(
        "netplanner.gui.dialogs.PlainMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    ):
        tab.table.selectRow(0)
        tab._remove_selected()
    assert len(tab._configs) == count - 1
    dialog.deleteLater()


def test_configs_tab_title_follows_count(app, device, tmp_path):
    """#205: the Configs tab title counts the configs in the table, so
    importing or removing one while the dialog is open updates it."""
    dialog = DevicePropertiesDialog(device)
    tab = dialog._configs
    tabs = dialog._tabs
    index = tabs.indexOf(tab)
    assert tabs.tabText(index) == "Configs (1)"

    paths = []
    for name in ("a.cfg", "b.cfg"):
        path = tmp_path / name
        path.write_text("hostname test\n")
        paths.append(str(path))
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getOpenFileNames",
        return_value=(paths, ""),
    ):
        tab._import_configs()
    assert tabs.tabText(index) == "Configs (3)"

    # A rename keeps the count.
    with patch(
        "netplanner.gui.dialogs.QInputDialog.getText", return_value=("c.cfg", True)
    ):
        tab.table.selectRow(0)
        tab._rename_selected()
    assert tabs.tabText(index) == "Configs (3)"

    with patch(
        "netplanner.gui.dialogs.PlainMessageBox.question",
        return_value=QMessageBox.StandardButton.Yes,
    ):
        for _ in range(3):
            tab.table.selectRow(0)
            tab._remove_selected()
    assert tabs.tabText(index) == "Configs (0)"
    dialog.deleteLater()


def test_configs_tab_format_override(app, device, tmp_path):
    """#166: detection is a guess, so Format… changes it, and the table
    and the stored config follow; cancelling changes nothing."""
    from netplanner.domain.entities import ConfigFormat

    dialog = DevicePropertiesDialog(device)
    tab = dialog._configs
    notes = tmp_path / "config.boot"
    notes.write_text("just some notes\n")
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getOpenFileNames",
        return_value=([str(notes)], ""),
    ):
        tab._import_configs()
    row = len(tab._configs) - 1
    assert tab._configs[row].config_format is ConfigFormat.PLAIN_TEXT

    tab.table.clearSelection()
    with patch("netplanner.gui.dialogs.QInputDialog.getItem") as ask:
        tab._change_format_of_selected()
    ask.assert_not_called()

    tab.table.selectRow(row)
    with patch(
        "netplanner.gui.dialogs.QInputDialog.getItem",
        return_value=(ConfigFormat.UBIQUITI.label, True),
    ) as ask:
        tab._change_format_of_selected()
    labels = ask.call_args.args[3]
    assert labels[ask.call_args.args[4]] == ConfigFormat.PLAIN_TEXT.label  # starts on current
    assert tab._configs[row].config_format is ConfigFormat.UBIQUITI
    assert tab.table.item(row, 1).text() == ConfigFormat.UBIQUITI.label
    assert tab._selected_index() == row

    with patch(
        "netplanner.gui.dialogs.QInputDialog.getItem",
        return_value=(ConfigFormat.CISCO_IOS.label, False),
    ):
        tab._change_format_of_selected()
    assert tab._configs[row].config_format is ConfigFormat.UBIQUITI
    dialog.deleteLater()


def test_configs_tab_keeps_the_row_selected_and_buttons_follow_it(app, device, tmp_path):
    """Rename then Save a copy works without re-clicking the row, and the
    row buttons are off while nothing is selected (#167)."""
    dialog = DevicePropertiesDialog(device)
    tab = dialog._configs
    tab._configs.clear()
    tab._refresh_table()
    assert not any(b.isEnabled() for b in tab._row_buttons)  # empty table

    files = []
    for name in ("a.cfg", "b.cfg"):
        path = tmp_path / name
        path.write_text(f"hostname {name}\n")
        files.append(str(path))
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getOpenFileNames", return_value=(files, "")
    ):
        tab._import_configs()
    assert tab._selected_index() == 1  # the last file imported
    assert all(b.isEnabled() for b in tab._row_buttons)

    # A cancelled import keeps the current row.
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getOpenFileNames", return_value=([], "")
    ):
        tab._import_configs()
    assert tab._selected_index() == 1

    tab.table.selectRow(0)
    with patch(
        "netplanner.gui.dialogs.QInputDialog.getText", return_value=("renamed.cfg", True)
    ):
        tab._rename_selected()
    assert tab._selected_index() == 0
    out = tmp_path / "copy.cfg"
    with patch(
        "netplanner.gui.dialogs.QFileDialog.getSaveFileName", return_value=(str(out), "")
    ):
        tab._export_selected()  # straight after the rename, no re-click
    assert out.read_text() == "hostname a.cfg\n"

    yes = QMessageBox.StandardButton.Yes
    with patch("netplanner.gui.dialogs.PlainMessageBox.question", return_value=yes):
        tab._remove_selected()  # row 0 goes; b.cfg slides into its place
        assert tab._selected_index() == 0
        tab._remove_selected()  # the last one goes: nothing left to select
    assert tab._selected_index() == -1
    assert not any(b.isEnabled() for b in tab._row_buttons)

    tab.table.clearSelection()
    dialog.deleteLater()


# --------------------------------------------------- sync interfaces from config
_CISCO_SYNC_CONFIG = """
interface GigabitEthernet0/0
 switchport mode trunk
 switchport trunk allowed vlan 10,20
!
interface Vlan10
 ip address 10.0.10.1 255.255.255.0
!
"""


def test_configs_tab_sync_requested_emits_the_selected_config(app, device):
    """DevicePropertiesDialog.__init__ already connects sync_requested
    to its own handler, which pops a QMessageBox — patched here so
    that real, unrelated connection doesn't block this test on a modal
    dialog nothing will ever dismiss."""
    dialog = DevicePropertiesDialog(device)
    tab = dialog._configs

    tab.table.clearSelection()
    received = []
    tab.sync_requested.connect(received.append)
    with patch("netplanner.gui.dialogs.PlainMessageBox.information"):
        tab._sync_interfaces_from_selected()
        assert received == []  # nothing selected: no signal

        tab.table.selectRow(0)
        tab._sync_interfaces_from_selected()
    assert received == [tab._configs[0]]
    dialog.deleteLater()


def test_sync_interfaces_from_config_merges_into_the_interfaces_tab(app, device):
    """The end-to-end path: picking a Cisco config in the Configs tab
    updates the Interfaces tab's working copy, matched against
    device's existing "Gig0/0" by name despite the config stating the
    unabbreviated "GigabitEthernet0/0"."""
    device.configs.append(
        ConfigFile(
            filename="sw1-run.cfg",
            content=_CISCO_SYNC_CONFIG,
            config_format=ConfigFormat.CISCO_IOS,
        )
    )
    dialog = DevicePropertiesDialog(device)
    cisco_config = next(c for c in dialog._configs._configs if c.filename == "sw1-run.cfg")

    with patch("netplanner.gui.dialogs.PlainMessageBox.information") as info:
        dialog._sync_interfaces_from_config(cisco_config)
    assert info.call_count == 1
    assert "Synced 2 interfaces" in info.call_args[0][2]

    result = {i.name: i for i in dialog.result_interfaces()}
    assert result["Gig0/0"].vlan_mode is VlanMode.TRUNK
    assert result["Gig0/0"].trunk_vlans == [10, 20]
    # matched by name, not renamed to the config's unabbreviated form
    assert "GigabitEthernet0/0" not in result
    assert result["Gig0/0"].id == device.interfaces[0].id  # original id kept

    # newly-seen interface from the config was appended
    assert result["Vlan10"].ip_address == "10.0.10.1/24"
    dialog.deleteLater()


def test_sync_interfaces_reports_when_nothing_is_recognized(app, device):
    """device's fixture config is plain text (no interface syntax)."""
    plain_config = device.configs[0]
    assert plain_config.config_format is ConfigFormat.PLAIN_TEXT
    dialog = DevicePropertiesDialog(device)
    before = dialog.result_interfaces()

    with patch("netplanner.gui.dialogs.PlainMessageBox.information") as info:
        dialog._sync_interfaces_from_config(plain_config)
    assert info.call_count == 1
    assert "No interface configuration was recognized" in info.call_args[0][2]
    assert dialog.result_interfaces() == before
    dialog.deleteLater()


def test_interfaces_tab_apply_parsed_interfaces_returns_count_applied(app, device):
    from netplanner.domain.config_interfaces import ParsedInterface

    tab = _InterfacesTab(device)
    touched = tab.apply_parsed_interfaces(
        [
            ParsedInterface(name="Gig0/0", ip_address="10.0.0.9/24"),
            ParsedInterface(name="Brand-New-Port", ip_address="10.0.0.10/24"),
        ]
    )
    assert (touched.applied, touched.terminals, touched.ambiguous) == (2, (), ())
    result = {i.name: i for i in tab.result_interfaces()}
    assert result["Gig0/0"].ip_address == "10.0.0.9/24"
    assert result["Brand-New-Port"].ip_address == "10.0.0.10/24"


# ----------------------------------------------------------- TextBoxDialog
def test_textbox_dialog_results(app):
    textbox = TextBox(text="hello", font_size=15, bold=True, color="#137333", width=200)
    dialog = TextBoxDialog(textbox)
    assert dialog.result_text() == "hello"
    assert dialog.result_font_size() == 15.0
    assert dialog.result_bold() is True
    assert dialog.result_color() == "#137333"
    assert dialog.result_width() == 200.0
    dialog.deleteLater()


def test_textbox_dialog_unknown_color_falls_back(app):
    dialog = TextBoxDialog(TextBox(text="x", color="#123456"))
    assert dialog.result_color() == dialog.COLOR_CHOICES[0][1]
    dialog.deleteLater()


# ------------------------------------------------------ LinkPropertiesDialog
def test_link_dialog_basics_and_unit_switching(app):
    link = Link(a_device_id="a", b_device_id="b", label="uplink", bandwidth_mbps=500)
    dialog = LinkPropertiesDialog(link, endpoints="sw1 Gig0/0  ↔  rtr1 Gig0/0")
    assert dialog.result_label() == "uplink"
    assert dialog.result_link_type() is LinkType.ETHERNET
    assert dialog.result_bandwidth() == 500
    assert dialog.result_bandwidth_auto() is False

    # Mbps → Gbps keeps the value, not the number.
    dialog.unit_combo.setCurrentIndex(1)
    assert dialog.bandwidth_spin.value() == pytest.approx(0.5)
    assert dialog.result_bandwidth() == 500
    dialog.unit_combo.setCurrentIndex(0)
    assert dialog.result_bandwidth() == 500
    dialog.deleteLater()


def test_link_dialog_gbps_default_for_fast_links(app):
    link = Link(a_device_id="a", b_device_id="b", bandwidth_mbps=10_000)
    dialog = LinkPropertiesDialog(link)
    assert dialog.unit_combo.currentIndex() == 1  # opens in Gbps
    assert dialog.result_bandwidth() == 10_000
    dialog.deleteLater()


def test_link_dialog_auto_tracking(app):
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=True)
    dialog = LinkPropertiesDialog(link, derived_speed_mbps=1000)
    assert dialog.auto_check.isChecked()
    assert not dialog.bandwidth_spin.isEnabled()  # locked while tracking
    assert dialog.result_bandwidth() == 1000
    assert dialog.result_bandwidth_auto() is True

    # Untick: field unlocks; typing keeps tracking off.
    dialog.auto_check.setChecked(False)
    assert dialog.bandwidth_spin.isEnabled()
    dialog.unit_combo.setCurrentIndex(0)  # back to Mbps before typing
    dialog.bandwidth_spin.setValue(250)
    assert dialog.result_bandwidth() == 250
    assert dialog.result_bandwidth_auto() is False

    # Ticked again: the field locks to the derived rate, and a figure set
    # in code (as on re-tick) leaves tracking on.
    dialog.auto_check.setChecked(True)
    assert not dialog.bandwidth_spin.isEnabled()
    assert not dialog.unit_combo.isEnabled()
    dialog.bandwidth_spin.setValue(123)
    assert dialog.auto_check.isChecked() is True
    dialog.deleteLater()


@pytest.mark.parametrize("ports", [("pa", "pb"), ("pa", None), (None, "pb")])
def test_link_dialog_without_derived_speed_keeps_tracking(app, ports):
    """#197: a tracking link whose port speed is unknown stays tracking
    through OK, so the speed fills in once the port gets a type. One port
    is enough: the model derives a speed from the port it has."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=True,
                a_interface_id=ports[0], b_interface_id=ports[1])
    dialog = LinkPropertiesDialog(link, derived_speed_mbps=None)
    assert dialog.auto_check.isEnabled()  # can still be unticked
    assert dialog.auto_check.isChecked()
    assert not dialog.bandwidth_spin.isEnabled()  # locked while tracking
    dialog.label_edit.setText("uplink")  # edit only the label
    assert (dialog.result_bandwidth_auto(), dialog.result_bandwidth()) == (True, None)

    # Unticking unlocks the field for a figure of the user's own.
    dialog.auto_check.setChecked(False)
    assert dialog.bandwidth_spin.isEnabled()
    dialog.unit_combo.setCurrentIndex(0)
    dialog.bandwidth_spin.setValue(300)
    assert (dialog.result_bandwidth_auto(), dialog.result_bandwidth()) == (False, 300)

    # Ticked again, the typed figure goes: a tracking link's figure is
    # replaced at the next recompute, so saving it would only lose it later.
    dialog.auto_check.setChecked(True)
    assert dialog.bandwidth_spin.value() == 0  # "not set"
    assert (dialog.result_bandwidth_auto(), dialog.result_bandwidth()) == (True, None)
    dialog.deleteLater()


@pytest.mark.parametrize("auto, ports", [
    (False, ("pa", "pb")),  # cabled, not tracking
    (True, (None, None)),  # tracking flag, but no port to track
    (True, ("pa", "pb")),  # tracking flag, but a figure of its own
])
def test_link_dialog_without_derived_speed_greys_tracking(app, auto, ports):
    """With no speed to derive, any link but a tracking one with a port
    and no figure has the box greyed out, and OK saves the field as the
    link's own figure, as before #197; a stored figure isn't dropped."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=auto,
                bandwidth_mbps=500, a_interface_id=ports[0], b_interface_id=ports[1])
    dialog = LinkPropertiesDialog(link, derived_speed_mbps=None)
    assert not dialog.auto_check.isEnabled()
    assert not dialog.auto_check.isChecked()
    assert dialog.bandwidth_spin.isEnabled()
    assert (dialog.result_bandwidth_auto(), dialog.result_bandwidth()) == (False, 500)
    dialog.deleteLater()


def test_link_dialog_saves_a_derived_zero_as_the_model_does(app):
    """A derived 0 is saved as 0, as the model's recompute stores it."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=True,
                a_interface_id="pa", b_interface_id="pb")
    dialog = LinkPropertiesDialog(link, derived_speed_mbps=0)
    assert dialog.auto_check.isChecked()
    assert "not available" not in dialog.auto_check.text()  # 0 is a figure
    assert (dialog.result_bandwidth_auto(), dialog.result_bandwidth()) == (True, 0)
    dialog.deleteLater()


@pytest.mark.parametrize("mbps", [1234, 1_234_567, 800_000, 999_999_999, 1_000_000_000])
def test_link_dialog_ok_keeps_a_hand_entered_figure(app, mbps):
    """#182: OK with the field as it opened leaves the figure as stored;
    three Gbps decimals and the loader's range show any whole figure."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False,
                bandwidth_mbps=mbps,
                a_interface_id="pa", b_interface_id="pb")
    dialog = LinkPropertiesDialog(link, derived_speed_mbps=1000)
    assert not dialog.auto_check.isChecked()
    assert round(dialog.bandwidth_spin.value() * 1000) == mbps  # shown exactly
    dialog.label_edit.setText("uplink")
    assert (dialog.result_bandwidth_auto(), dialog.result_bandwidth()) == (False, mbps)
    dialog.deleteLater()


def test_link_dialog_ok_keeps_a_figure_the_field_cannot_show(app):
    """A plan can hold a fractional figure; untouched, it is kept as is."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False,
                bandwidth_mbps=1500.25)  # type: ignore[arg-type]
    dialog = LinkPropertiesDialog(link)
    assert dialog.result_bandwidth() == 1500.25
    # Switching units and back shows the same figure: still untouched.
    dialog.unit_combo.setCurrentIndex(0)
    dialog.unit_combo.setCurrentIndex(1)
    assert dialog.result_bandwidth() == 1500.25
    # An edit makes the field's own figure the link's.
    dialog.bandwidth_spin.setValue(2)
    assert dialog.result_bandwidth() == 2000
    dialog.deleteLater()


def test_link_dialog_ticking_tracking_drops_the_kept_figure(app):
    """Ticked and unticked again, the field shows the derived rate, and
    that is what OK stores: the field no longer shows the stored figure."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False,
                bandwidth_mbps=1234,
                a_interface_id="pa", b_interface_id="pb")
    dialog = LinkPropertiesDialog(link, derived_speed_mbps=10_000)
    dialog.auto_check.setChecked(True)
    dialog.auto_check.setChecked(False)
    assert (dialog.result_bandwidth_auto(), dialog.result_bandwidth()) == (False, 10_000)
    dialog.deleteLater()


def test_link_dialog_takes_any_figure_a_plan_may_hold(app):
    from netplanner.persistence.repository import MAX_SPEED_MBPS

    dialog = LinkPropertiesDialog(Link(a_device_id="a", b_device_id="b", bandwidth_auto=False))
    dialog.unit_combo.setCurrentIndex(1)
    dialog.bandwidth_spin.setValue(MAX_SPEED_MBPS / 1000)
    assert dialog.result_bandwidth() == MAX_SPEED_MBPS
    dialog.deleteLater()


def test_link_dialog_typing_the_shown_figure_stores_it(app):
    """The field shows 1500.25 as 1.500 Gbps; typing 1.5 means 1500,
    and a cleared field means "not set", though each looks unchanged."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False,
                bandwidth_mbps=1500.25)  # type: ignore[arg-type]
    dialog = LinkPropertiesDialog(link)
    dialog.bandwidth_spin.setValue(1.6)
    dialog.bandwidth_spin.setValue(1.5)
    assert dialog.result_bandwidth() == 1500
    dialog.deleteLater()

    small = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False,
                 bandwidth_mbps=0.4)  # type: ignore[arg-type]
    dialog = LinkPropertiesDialog(small)
    assert dialog.bandwidth_spin.value() == 0  # "not set"
    assert dialog.result_bandwidth() == 0.4  # untouched, kept
    dialog.bandwidth_spin.setValue(5)
    dialog.bandwidth_spin.setValue(0)
    assert dialog.result_bandwidth() is None
    dialog.deleteLater()


def test_link_dialog_ok_keeps_a_stored_zero(app):
    """A stored 0 is the link's own figure: OK with nothing changed keeps it."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False, bandwidth_mbps=0)
    dialog = LinkPropertiesDialog(link)
    assert dialog.result_bandwidth() == 0
    dialog.deleteLater()


def test_link_dialog_fiber_preselected(app):
    link = Link(a_device_id="a", b_device_id="b", link_type=LinkType.FIBER)
    dialog = LinkPropertiesDialog(link)
    assert dialog.result_link_type() is LinkType.FIBER
    dialog.deleteLater()


# --------------------------------------------------------------- SiteDialog
def test_site_dialog_results(app):
    site = Site(name="IDF 1", notes="rack 12", color="#7627bb")
    dialog = SiteDialog(site, contained=3)
    assert dialog.result_name() == "IDF 1"
    assert dialog.result_notes() == "rack 12"
    assert dialog.result_color() == "#7627bb"
    dialog.deleteLater()


def test_site_dialog_unknown_color_falls_back(app):
    dialog = SiteDialog(Site(name="x", color="#000001"))
    assert dialog.result_color() == SiteDialog.COLOR_CHOICES[0][1]
    dialog.deleteLater()


# ------------------------------------------------------------ config viewer
IOS_SAMPLE = (
    "! saved config\n"
    "version 15.2\n"
    "hostname sw1\n"
    "interface GigabitEthernet0/1\n"
    " ip address 10.0.0.1 255.255.255.0\n"
    ' description "uplink to core"\n'
)

MIKROTIK_SAMPLE = (
    "# RouterOS export\n"
    "/interface bridge\n"
    "add name=br0\n"
    "set 0 comment=\"lan bridge\" address=192.168.88.1/24\n"
)


@pytest.mark.parametrize(
    ("fmt", "content"),
    [
        (ConfigFormat.CISCO_IOS, IOS_SAMPLE),
        (ConfigFormat.MIKROTIK, MIKROTIK_SAMPLE),
        (ConfigFormat.PLAIN_TEXT, "# note\njust text 10.0.0.1\n"),
    ],
)
def test_config_text_view_highlights_each_format(app, fmt, content):
    config = ConfigFile(filename="f.cfg", content=content, config_format=fmt)
    view = ConfigTextView(config)
    view.resize(400, 300)  # triggers resizeEvent + gutter geometry
    # Paint the gutter directly: offscreen widgets never get exposed.
    event = QPaintEvent(QRect(0, 0, view.gutter_width(), 300))
    view.paint_gutter(event)
    assert view.gutter_width() > 0
    view.deleteLater()


def test_config_viewer_dialog_find(app):
    config = ConfigFile(filename="run.cfg", content=IOS_SAMPLE)
    dialog = ConfigViewerDialog(config, "sw1")

    dialog._find_next()  # empty needle: no-op
    dialog.search_edit.setText("hostname")
    dialog._find_next()  # first hit
    assert dialog.status.text() == ""
    dialog._find_next()  # wraps back to the top
    assert "Wrapped" in dialog.status.text()
    dialog.search_edit.setText("zzz-not-here")
    dialog._find_next()
    assert "No match" in dialog.status.text()
    dialog.deleteLater()


def test_highlighter_runs_on_every_format(app):
    """Force a synchronous rehighlight: offscreen widgets defer the
    first highlight pass, so highlightBlock() never runs unprompted."""
    samples = {
        ConfigFormat.CISCO_IOS: IOS_SAMPLE,
        ConfigFormat.MIKROTIK: MIKROTIK_SAMPLE,
        ConfigFormat.UBIQUITI: 'firewall {\n  name "wan-in" # note\n}\n',
        ConfigFormat.PLAIN_TEXT: "# comment\nplain 10.0.0.1/24 text\n",
    }
    for fmt, content in samples.items():
        config = ConfigFile(filename="f.cfg", content=content, config_format=fmt)
        view = ConfigTextView(config)
        view._highlighter.rehighlight()  # runs highlightBlock per line
        view.deleteLater()


def test_gutter_size_hint_and_paint_event(app):
    config = ConfigFile(filename="f.cfg", content="one\ntwo\nthree\n")
    view = ConfigTextView(config)
    gutter = view._gutter
    assert gutter.sizeHint().width() == view.gutter_width()
    gutter.paintEvent(QPaintEvent(QRect(0, 0, gutter.width() or 30, 60)))
    view.deleteLater()


def test_gutter_scroll_and_resize_paths(app):
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QResizeEvent

    config = ConfigFile(filename="f.cfg", content="line\n" * 50)
    view = ConfigTextView(config)
    view._on_update_request(QRect(0, 0, 30, 40), 0)   # repaint branch
    view._on_update_request(QRect(0, 0, 30, 40), 12)  # scroll branch
    view.resizeEvent(QResizeEvent(QSize(400, 300), QSize(200, 150)))
    assert view._gutter.geometry().width() == view.gutter_width()
    view.deleteLater()


def test_terminal_rows_are_locked_and_keep_their_flag(app):
    from PyQt6.QtCore import Qt

    from netplanner.domain.interfaces import default_interfaces
    from netplanner.gui.dialogs import COL_MAC, COL_MAX_SPEED, COL_VLAN_MODE, COL_VLANS

    panel = Device(
        name="acp1",
        device_type=DeviceType.ACCESS_CONTROL_PANEL,
        interfaces=default_interfaces(DeviceType.ACCESS_CONTROL_PANEL),
    )
    dialog = DevicePropertiesDialog(panel)  # keep a reference: it owns the table
    tab = dialog._interfaces
    table = tab.table

    # eth0 (row 0) stays a fully editable network port...
    assert table.cellWidget(0, COL_MAX_SPEED).isEnabled()
    assert table.item(0, COL_IP).flags() & Qt.ItemFlag.ItemIsEditable
    # ...while rdr1 (row 1) is a terminal: only its name can change.
    assert not table.cellWidget(1, COL_MAX_SPEED).isEnabled()
    assert not table.cellWidget(1, COL_VLAN_MODE).isEnabled()
    for col in (COL_IP, COL_MAC, COL_VLANS):
        assert table.item(1, col).text() == "—"
        assert not table.item(1, col).flags() & Qt.ItemFlag.ItemIsEditable
    assert table.item(1, COL_NAME).flags() & Qt.ItemFlag.ItemIsEditable

    table.item(1, COL_NAME).setText("rdr1 (front door)")
    result = tab.result_interfaces()
    assert [i.terminal for i in result] == [i.terminal for i in panel.interfaces]
    renamed = result[1]
    assert renamed.name == "rdr1 (front door)" and renamed.terminal
    assert renamed.id == panel.interfaces[1].id  # its cable stays attached
    assert renamed.ip_address is None and renamed.max_speed_mbps is None

    # A config sync rebuilds the table; terminals must come back locked.
    from netplanner.domain.config_interfaces import ParsedInterface

    tab.apply_parsed_interfaces([ParsedInterface(name="eth0", ip_address="10.0.0.5/24")])
    assert table.item(1, COL_IP).text() == "—"
    assert [i.terminal for i in tab.result_interfaces()] == [i.terminal for i in panel.interfaces]


def test_terminal_checkbox_locks_and_reopens_a_row(app, device):
    from PyQt6.QtCore import Qt

    from netplanner.gui.dialogs import (
        COL_MAC,
        COL_MAX_SPEED,
        COL_NEGOTIATED,
        COL_TERMINAL,
        COL_VLANS,
    )

    dialog = DevicePropertiesDialog(device)  # keep a reference: it owns the table
    tab = dialog._interfaces
    table = tab.table
    box = table.item(0, COL_TERMINAL)  # Gig0/0, a network port with an IP
    assert box.checkState() == Qt.CheckState.Unchecked

    # Editing any other cell is not a terminal toggle.
    table.item(0, COL_NAME).setText("Gig0/0 (uplink)")
    assert table.item(0, COL_IP).text() == "10.0.0.1/24"

    box.setCheckState(Qt.CheckState.Checked)
    assert not table.cellWidget(0, COL_MAX_SPEED).isEnabled()
    assert table.item(0, COL_IP).text() == "—"
    assert table.item(0, COL_NEGOTIATED).text() == "—"
    as_terminal = tab.result_interfaces()[0]
    assert as_terminal.terminal and as_terminal.ip_address is None
    assert as_terminal.id == device.interfaces[0].id

    # Unticking reopens the row with a new row's defaults.
    box.setCheckState(Qt.CheckState.Unchecked)
    assert table.cellWidget(0, COL_MAX_SPEED).isEnabled()
    assert table.item(0, COL_IP).flags() & Qt.ItemFlag.ItemIsEditable
    assert (table.item(0, COL_IP).text(), table.item(0, COL_VLANS).text()) == ("", "1")
    assert table.item(0, COL_MAC).text() == "00:00:00:00:00:00"
    assert not tab.result_interfaces()[0].terminal


def test_a_hand_added_port_can_be_made_a_terminal(app, device):
    """Follow-up to #52: ports added with Add interface used to be
    network ports with no way to say otherwise."""
    from PyQt6.QtCore import Qt

    from netplanner.gui.dialogs import COL_TERMINAL

    dialog = DevicePropertiesDialog(device)
    tab = dialog._interfaces
    tab._append_row("", 1_000, "", "00:00:00:00:00:00", VlanMode.ACCESS, "1", None)
    row = tab.table.rowCount() - 1
    tab.table.item(row, COL_NAME).setText("in5")
    tab.table.item(row, COL_TERMINAL).setCheckState(Qt.CheckState.Checked)

    added = tab.result_interfaces()[-1]
    assert (added.name, added.terminal, added.max_speed_mbps) == ("in5", True, None)
    assert added.id not in {i.id for i in device.interfaces}  # a fresh port, fresh id


# ------------------------------------------------------ text from the plan
def test_labels_show_plan_text_as_written(app):
    """A QLabel renders text that looks like it holds a tag as HTML, so
    a name with < or & in it lost characters or turned bold."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QLabel

    from netplanner.domain.entities import Component
    from netplanner.gui.hardware_tab import HardwareTab

    ends = "<b>core</b> Gig0/2  ↔  R&D <lab> Gig0/1"  # opens with a real tag
    dialog = LinkPropertiesDialog(Link(a_device_id="a", b_device_id="b"), endpoints=ends)
    [header] = [lb for lb in dialog.findChildren(QLabel) if lb.text() == ends]
    assert header.textFormat() is Qt.TextFormat.PlainText
    dialog.deleteLater()

    tab = HardwareTab([Component(kind="cpu", model="<b>Xeon</b>", quantity=2)])
    assert tab.totals.textFormat() is Qt.TextFormat.PlainText
    assert "<b>Xeon</b>" in tab.totals.text()
    tab.deleteLater()

    # The viewer shows the file name in a plain label of its own.
    name = "<b>core</b>  R&D.cfg"  # a real tag, and two spaces
    viewer = ConfigViewerDialog(ConfigFile(filename=name, content="x"), "sw1")
    [shown] = [lb for lb in viewer.findChildren(QLabel) if lb.text() == name]
    assert shown.textFormat() is Qt.TextFormat.PlainText
    assert viewer.status.textFormat() is Qt.TextFormat.PlainText
    viewer.deleteLater()


def test_message_boxes_show_their_text_as_written(app, monkeypatch):
    """The static QMessageBox helpers read a first line with a real tag as
    HTML, so "Device '<b>core</b>' has no links" showed the name bold."""
    from PyQt6.QtCore import QEvent, Qt
    from PyQt6.QtWidgets import QWidget

    from netplanner.gui.qtutil import PlainMessageBox
    from tests import conftest

    # This test is of the box itself: the real one, its exec() faked below.
    monkeypatch.setattr(PlainMessageBox, "question", conftest.REAL_QUESTION)
    Icon, Button = QMessageBox.Icon, QMessageBox.StandardButton
    seen = []  # (icon, format, text, default button) per box
    clicks = []  # the button each box's user presses; None closes it another way

    def fake_exec(box):
        default = box.defaultButton()
        seen.append((box.icon(), box.textFormat(), box.text(),
                     box.standardButton(default) if default else None))
        press = clicks.pop(0)
        if press is None:
            return -1
        box.button(press).click()
        return 0

    text = "Device '<b>core</b>' has no links"
    parent = QWidget()
    clicks[:] = [Button.Ok, Button.Cancel, Button.Ok, Button.No, None]
    with patch.object(QMessageBox, "exec", fake_exec):
        assert PlainMessageBox.information(parent, "t", text) is Button.Ok
        assert PlainMessageBox.warning(
            parent, "t", text, Button.Ok | Button.Cancel) is Button.Cancel
        assert PlainMessageBox.critical(parent, "t", text) is Button.Ok
        assert PlainMessageBox.question(parent, "t", text) is Button.No
        # Closed without a button (Esc, the window's close box): Cancel, as Qt does.
        assert PlainMessageBox.warning(
            parent, "t", text, Button.Ok | Button.Cancel, Button.Cancel) is Button.Cancel

    assert [s[0] for s in seen] == [
        Icon.Information, Icon.Warning, Icon.Critical, Icon.Question, Icon.Warning,
    ]
    assert all(fmt is Qt.TextFormat.PlainText and shown == text for _, fmt, shown, _ in seen)
    # Defaults as Qt's helpers pick them: the first accept-role button (Ok),
    # none for Yes/No, and an explicit one when given.
    assert [s[3] for s in seen] == [Button.Ok, Button.Ok, Button.Ok, None, Button.Cancel]
    # The boxes don't pile up under their parent.
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    assert parent.findChildren(QMessageBox) == []
    parent.deleteLater()


def test_a_parse_failure_in_sync_is_reported_and_changes_nothing(app, monkeypatch):
    """Sync interfaces is wired straight to a signal; if a parser ever
    raised, the dialog reports it and leaves the interfaces alone."""
    from netplanner.domain.entities import ConfigFile, ConfigFormat, Device, DeviceType
    from netplanner.gui import dialogs

    device = Device(name="sw1", device_type=DeviceType.SWITCH)
    dialog = dialogs.DevicePropertiesDialog(device)
    before = dialog.result_interfaces()

    def fails(*args):
        raise ValueError("unreadable")

    monkeypatch.setattr(dialogs, "parse_interfaces", fails)
    with patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning:
        dialog._sync_interfaces_from_config(
            ConfigFile(filename="r1.cfg", content="x", config_format=ConfigFormat.CISCO_IOS))
    warning.assert_called_once()
    assert "couldn't be read" in warning.call_args.args[2]
    assert dialog.result_interfaces() == before
    dialog.deleteLater()


def test_vlan_cells_that_do_not_convert_are_ignored():
    """A VLAN cell can hold digits int() won't take; the row keeps its
    safe default rather than the dialog raising on OK."""
    from netplanner.domain.entities import VlanMode
    from netplanner.gui.dialogs import _parse_vlans

    assert _parse_vlans(VlanMode.ACCESS, "\u00b2") == (1, [])
    assert _parse_vlans(VlanMode.ACCESS, "9" * 5000) == (1, [])
    assert _parse_vlans(VlanMode.ACCESS, "20") == (20, [])
    assert _parse_vlans(VlanMode.TRUNK, "10,\u00b2,20," + "9" * 5000) == (1, [10, 20])
    assert _parse_vlans(VlanMode.TRUNK, "20,10,20," + "10," * 5000) == (1, [20, 10])


def test_an_access_list_with_a_bad_part_says_both_at_once():
    """'10,abc' on an access port names the bad part and that an access
    port takes one VLAN, so one fix is enough rather than two rounds."""
    from netplanner.domain.entities import VlanMode
    from netplanner.gui.dialogs import _vlans_problem

    message = _vlans_problem(VlanMode.ACCESS, "10,abc")
    assert "'abc'" in message and "access port takes one VLAN" in message
    assert "access port" not in _vlans_problem(VlanMode.ACCESS, "abc")


def test_sync_onto_a_terminal_row_is_counted_out_and_named(app, device):
    """#193: a config entry matching a terminal row changes nothing on it,
    isn't counted as synced, and the message names the terminal."""
    from unittest.mock import patch

    from netplanner.domain.config_interfaces import ParsedInterface
    from netplanner.gui.qtutil import PlainMessageBox

    device.interfaces[0].terminal = True
    term = device.interfaces[0].name
    dialog = DevicePropertiesDialog(device)
    parsed = [ParsedInterface(name=term, ip_address="10.0.0.9/24"),
              ParsedInterface(name="Brand-New-Port", ip_address="10.0.0.10/24")]
    with patch("netplanner.gui.dialogs.parse_interfaces", return_value=parsed), \
            patch.object(PlainMessageBox, "information") as info:
        dialog._sync_interfaces_from_config(ConfigFile(filename="x.cfg", content="x"))
    text = info.call_args.args[2]
    assert text.startswith("Synced 1 interface from 'x.cfg'.")
    assert f"Left 1 terminal unchanged: {term}." in text
    result = {i.name: i for i in dialog.result_interfaces()}
    assert result[term].ip_address in (None, "")
    dialog.deleteLater()


def test_sync_onto_ports_sharing_a_match_key_is_named_not_guessed(app, device):
    """#187: two ports sharing a match key, neither named as the config
    writes it: the entry is skipped and named, and neither port changes.
    One named exactly as the config writes it is synced."""
    from unittest.mock import patch

    from netplanner.domain.config_interfaces import ParsedInterface
    from netplanner.domain.entities import Interface
    from netplanner.gui.qtutil import PlainMessageBox

    device.interfaces = [Interface(name="Gi0/1"), Interface(name="Gig0/1")]
    dialog = DevicePropertiesDialog(device)
    parsed = [ParsedInterface(name="GigabitEthernet0/1", ip_address="10.0.0.9/24"),
              ParsedInterface(name="gig0/1", ip_address="10.0.0.10/24")]
    with patch("netplanner.gui.dialogs.parse_interfaces", return_value=parsed), \
            patch.object(PlainMessageBox, "information") as info:
        dialog._sync_interfaces_from_config(ConfigFile(filename="x.cfg", content="x"))
    text = info.call_args.args[2]
    assert text.startswith("Synced 1 interface from 'x.cfg'.")
    assert "Skipped 1 interface, each matching more than one port:\n" in text
    assert "  GigabitEthernet0/1: Gi0/1, Gig0/1\n" in text
    result = {i.name: i for i in dialog.result_interfaces()}
    assert result["Gi0/1"].ip_address in (None, "")
    assert result["Gig0/1"].ip_address == "10.0.0.10/24"
    assert "GigabitEthernet0/1" not in result
    dialog.deleteLater()


def test_sync_message_counts_several_ambiguous_entries(app, device):
    from unittest.mock import patch

    from netplanner.domain.config_interfaces import ParsedInterface
    from netplanner.domain.entities import Interface
    from netplanner.gui.qtutil import PlainMessageBox

    device.interfaces = [Interface(name=n) for n in ("Gi0/1", "Gig0/1", "Gi0/2", "Gig0/2")]
    dialog = DevicePropertiesDialog(device)
    parsed = [ParsedInterface(name="GigabitEthernet0/1", ip_address="10.0.0.9/24"),
              ParsedInterface(name="GigabitEthernet0/2", ip_address="10.0.0.10/24")]
    with patch("netplanner.gui.dialogs.parse_interfaces", return_value=parsed), \
            patch.object(PlainMessageBox, "information") as info:
        dialog._sync_interfaces_from_config(ConfigFile(filename="x.cfg", content="x"))
    assert "Skipped 2 interfaces, each matching more than one port" in info.call_args.args[2]
    dialog.deleteLater()
