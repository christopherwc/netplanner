"""The loopback IP is checked: Device properties refuses text that isn't
an address, and Validate reports one that reached the plan another way
(a .netplan file or an older save)."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication, QDialog

from netplanner.app.validation import Severity, validate
from netplanner.domain.entities import Device, DeviceType
from netplanner.domain.model import NetworkPlan
from netplanner.gui.dialogs import DevicePropertiesDialog

WARNING = "netplanner.gui.dialogs.PlainMessageBox.warning"


@pytest.fixture()
def app():
    existing = QApplication.instance()
    yield existing or QApplication([])


def _plan(loopback: str | None) -> tuple[NetworkPlan, Device]:
    plan = NetworkPlan()
    device = Device(name="r1", device_type=DeviceType.ROUTER, loopback_ip=loopback)
    plan.add_device(device)
    return plan, device


# ---------------------------------------------------------------- Validate
@pytest.mark.parametrize(
    "loopback", [None, "", "   ", "10.255.0.1/32", "10.255.0.1", " 10.255.0.1/32 ", "fd00::1/128"]
)
def test_validate_accepts_an_address_or_no_loopback(loopback):
    plan, _ = _plan(loopback)
    assert not [i for i in validate(plan) if "Loopback" in i.message]


@pytest.mark.parametrize("loopback", ["not-an-ip", "10.0.0.256/32", "10.0.0.1/33"])
def test_validate_reports_a_loopback_that_isnt_an_address(loopback):
    plan, device = _plan(loopback)
    found = [i for i in validate(plan) if "Loopback" in i.message]
    assert len(found) == 1
    assert found[0].severity is Severity.ERROR
    assert found[0].device_id == device.id
    assert found[0].message == f"Loopback IP on 'r1' is unreadable: {loopback!r}"


def test_validate_quotes_a_long_loopback_cut_short():
    plan, _ = _plan("x" * 500)
    (found,) = [i for i in validate(plan) if "Loopback" in i.message]
    assert len(found.message) < 120
    assert "…" in found.message  # cut in the middle, as shown() cuts


# ------------------------------------------------------- Device properties
def test_ok_refuses_a_loopback_that_isnt_an_address(app):
    _, device = _plan("10.255.0.1/32")
    dialog = DevicePropertiesDialog(device)
    dialog._tabs.setCurrentWidget(dialog._interfaces)
    dialog._general.loopback_edit.setText("  not-an-ip ")

    with patch(WARNING) as warning:
        dialog.accept()

    warning.assert_called_once()
    assert warning.call_args[0][1] == "Device properties"
    assert warning.call_args[0][2] == (
        "Loopback IP 'not-an-ip' is not an IP address. "
        "Enter an address such as 10.255.0.1/32, or leave it empty."
    )
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert dialog._tabs.currentWidget() is dialog._general  # where to fix it
    assert dialog._general.loopback_edit.selectedText() == "  not-an-ip "
    dialog.deleteLater()


@pytest.mark.parametrize("text", ["", "   ", "10.255.0.2", "10.255.0.2/32"])
def test_ok_accepts_an_address_or_an_empty_loopback(app, text):
    _, device = _plan("10.255.0.1/32")
    dialog = DevicePropertiesDialog(device)
    dialog._general.loopback_edit.setText(text)

    with patch(WARNING) as warning:
        dialog.accept()

    warning.assert_not_called()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.result_loopback_ip() == (text.strip() or None)
    dialog.deleteLater()


def test_a_stored_bad_loopback_holds_back_any_edit_until_fixed(app):
    """A plan file can hold a loopback the dialog would refuse; OK then
    refuses every edit, as it does for an interface row it can't keep,
    until the loopback is fixed or cleared."""
    _, device = _plan("TBD")
    dialog = DevicePropertiesDialog(device)
    dialog._general.notes_edit.setPlainText("moved to rack 2")

    with patch(WARNING) as warning:
        dialog.accept()
    warning.assert_called_once()
    assert dialog.result() != QDialog.DialogCode.Accepted

    dialog._general.loopback_edit.clear()
    with patch(WARNING) as warning:
        dialog.accept()
    warning.assert_not_called()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.result_loopback_ip() is None
    dialog.deleteLater()
