"""#305: a MAC cell must hold a MAC address; Validate reports one that
reached the plan another way."""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication, QDialog

from netplanner.app.validation import Severity, validate
from netplanner.domain.entities import Device, DeviceType, Interface, is_mac
from netplanner.domain.model import NetworkPlan
from netplanner.gui.dialogs import COL_MAC, DevicePropertiesDialog

WARNING = "netplanner.gui.dialogs.PlainMessageBox.warning"


@pytest.mark.parametrize("text", [
    "00:11:22:33:44:55", "aa-bb-cc-dd-ee-ff", "0011.2233.4455", "001122334455",
    " 00:11:22:33:44:55 ", "AA:bb:CC:dd:EE:ff", "0011-2233-4455", "001122-334455",
    "00 11 22 33 44 55",
])
def test_usual_mac_forms_are_macs(text):
    assert is_mac(text)


@pytest.mark.parametrize("text", [
    "", "not-a-mac", "00:11:22:33:44", "00:11:22:33:44:55:66", "00:11-22:33:44:55",
    "0011.2233.445", "gg:11:22:33:44:55", "00112233445", "0011.2233-4455",
    "001122.334455", "00  11 22 33 44 55",
])
def test_other_text_isnt_a_mac(text):
    assert not is_mac(text)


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


def test_ok_refuses_a_mac_cell_that_isnt_a_mac(app, device):
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(1, COL_MAC).setText("00:11:22:33:44")
    with patch(WARNING) as warning:
        dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    text = warning.call_args[0][2]
    assert text.startswith(
        "Row 2 ('Gig0/1'): the MAC address '00:11:22:33:44' isn't a MAC address")
    assert text.endswith("enter one such as 00:11:22:33:44:55, or leave it empty")
    assert dialog._interfaces.table.currentColumn() == COL_MAC
    dialog.deleteLater()


@pytest.mark.parametrize("typed", ["", "00:00:00:00:00:00", "0011.2233.4455"])
def test_ok_accepts_an_empty_placeholder_or_real_mac(app, device, typed):
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(0, COL_MAC).setText(typed)
    with patch(WARNING) as warning:
        dialog.accept()
    warning.assert_not_called()
    assert dialog.result() == QDialog.DialogCode.Accepted
    dialog.deleteLater()


def test_a_rebuild_doesnt_refuse_a_bad_mac_cell(app, device):
    dialog = DevicePropertiesDialog(device)
    dialog._interfaces.table.item(0, COL_MAC).setText("junk")
    assert dialog._interfaces.problems(rebuilding=True) == []
    dialog.deleteLater()


def test_validate_warns_about_an_unreadable_mac():
    plan = NetworkPlan()
    plan.add_device(Device(name="r1", device_type=DeviceType.ROUTER,
                           interfaces=[Interface(name="Gig0/0", mac_address="junk")]))
    (issue,) = [i for i in validate(plan) if "MAC" in i.message]
    assert issue.severity is Severity.WARNING
    assert issue.message == "Interface 'Gig0/0' on 'r1' has an unreadable MAC address: 'junk'"


def _two_ports(a: str, b: str) -> NetworkPlan:
    plan = NetworkPlan()
    plan.add_device(Device(name="r1", device_type=DeviceType.ROUTER,
                           interfaces=[Interface(name="Gig0/0", mac_address=a)]))
    plan.add_device(Device(name="r2", device_type=DeviceType.ROUTER,
                           interfaces=[Interface(name="Gig0/0", mac_address=b)]))
    return plan


@pytest.mark.parametrize("other", ["0011.2233.4455", "00-11-22-33-44-55", "001122334455"])
def test_one_mac_written_two_ways_is_a_duplicate(other):
    """Review, #305: readable MACs are compared by their digits."""
    messages = [i.message for i in validate(_two_ports("00:11:22:33:44:55", other))]
    assert any(m.startswith("Duplicate MAC") and "(also on 'r1')" in m for m in messages)


@pytest.mark.parametrize("zeros", ["000000000000", "0000.0000.0000", "00-00-00-00-00-00"])
def test_the_placeholder_in_any_form_isnt_a_duplicate(zeros):
    assert not [i for i in validate(_two_ports(zeros, "00:00:00:00:00:00")) if "MAC" in i.message]


def test_the_same_unreadable_text_twice_is_still_a_duplicate():
    messages = [i.message for i in validate(_two_ports("junk", "JUNK"))]
    assert sum("unreadable MAC" in m for m in messages) == 2
    assert any(m.startswith("Duplicate MAC") for m in messages)
