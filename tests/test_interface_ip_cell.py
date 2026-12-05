"""#286: Device properties refuses an IP cell that isn't an address."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication, QDialog

from netplanner.domain.entities import Device, DeviceType, Interface
from netplanner.gui.dialogs import COL_IP, DevicePropertiesDialog

WARNING = "netplanner.gui.dialogs.PlainMessageBox.warning"


@pytest.fixture()
def app():
    existing = QApplication.instance()
    yield existing or QApplication([])


@pytest.fixture()
def device() -> Device:
    return Device(
        name="r1",
        device_type=DeviceType.ROUTER,
        interfaces=[Interface(name="Gig0/0"), Interface(name="Gig0/1")],
    )


def _accept(dialog: DevicePropertiesDialog):
    with patch(WARNING) as warning:
        dialog.accept()
    return warning


@pytest.mark.parametrize("typed", ["not-an-ip", "10.0.0.256/24", "10.0.0.1/33"])
def test_ok_refuses_an_ip_cell_that_isnt_an_address(app, device, typed):
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(1, COL_IP).setText(typed)
    warning = _accept(dialog)
    assert dialog.result() != QDialog.DialogCode.Accepted
    text = warning.call_args[0][2]
    assert text.startswith(f"Row 2 ('Gig0/1'): the IP address '{typed}' isn't an address")
    assert text.endswith("enter one such as 10.0.0.1/24, or leave it empty")
    assert dialog._tabs.currentWidget() is dialog._interfaces
    assert dialog._interfaces.table.currentColumn() == COL_IP  # the cell to fix
    dialog.deleteLater()


@pytest.mark.parametrize("typed", ["", "   ", "10.0.0.1/24", " 10.0.0.1 ", "2001:db8::1/64"])
def test_ok_accepts_an_empty_or_readable_ip_cell(app, device, typed):
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(0, COL_IP).setText(typed)
    warning = _accept(dialog)
    warning.assert_not_called()
    assert dialog.result() == QDialog.DialogCode.Accepted
    dialog.deleteLater()


def test_a_long_bad_ip_is_quoted_short(app, device):
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(0, COL_IP).setText("x" * 300)
    (problem,) = dialog._interfaces.problems()
    assert len(problem.text) < 200
    assert "…" in problem.text
    dialog.deleteLater()


def test_a_rebuild_doesnt_refuse_a_bad_ip_cell(app, device):
    """Sync interfaces and Apply template keep the cell's text, and a
    sync may replace it with a good address, so only OK refuses it
    (review, #286)."""
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(1, COL_IP).setText("10.0.0.256/24")
    assert dialog._interfaces.problems(rebuilding=True) == []
    assert len(dialog._interfaces.problems()) == 1
    dialog.deleteLater()
