"""OK in Device properties keeps an untouched port's rate exactly (#291).

The rate field normalizes what is typed into it, to the kilobit, with
0 as unknown. A figure nobody typed is not normalized: a plan file can
hold a 0 or a rate finer than a kilobit, and opening the dialog and
pressing OK is not an edit to it.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netplanner.domain.entities import GBPS, MBPS, Device, DeviceType, Interface, LinkType

FINE = 1.5444444  # finer than the kilobit the field keeps


@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    existing = QApplication.instance()
    yield existing or QApplication([])


def _dialog(*rates):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    device = Device(name="rtr1", device_type=DeviceType.ROUTER)
    device.interfaces = [Interface(name=f"p{i}", max_speed_mbps=r) for i, r in enumerate(rates)]
    return DevicePropertiesDialog(device)


def _rates(dialog):
    return [i.max_speed_mbps for i in dialog._interfaces.result_interfaces()]


def test_an_untouched_dialog_keeps_every_stored_rate(app):
    dialog = _dialog(0, FINE, 1000, None)
    assert _rates(dialog) == [0, FINE, 1000, None]
    dialog.deleteLater()


def test_switching_units_keeps_an_untouched_rate(app):
    from netplanner.gui.dialogs import COL_UNIT

    dialog = _dialog(FINE)
    unit = dialog._interfaces.table.cellWidget(0, COL_UNIT)
    unit.set_unit(GBPS)
    unit.set_unit(MBPS)
    assert _rates(dialog) == [FINE]
    dialog.deleteLater()


def test_a_typed_rate_replaces_the_stored_one(app):
    from netplanner.gui.dialogs import COL_MAX_SPEED

    dialog = _dialog(FINE, 1000)
    table = dialog._interfaces.table
    table.cellWidget(0, COL_MAX_SPEED).setText("2.048")
    table.cellWidget(1, COL_MAX_SPEED).setText("0")
    assert _rates(dialog) == [2.048, None]  # typed: kept to the kilobit, 0 is unknown
    dialog.deleteLater()


def test_an_unedited_result_leaves_a_tracking_link_alone(app):
    """End to end through the controller: the dialog's result, with no
    edits, keeps the auto link on a finely stated port at its speed."""
    from netplanner.app.controller import AppController
    from netplanner.gui.dialogs import DevicePropertiesDialog

    controller = AppController(repository=MagicMock())
    a = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    b = controller.add_device("rtr2", DeviceType.ROUTER, 400, 0)
    a.interfaces[0].max_speed_mbps = FINE
    b.interfaces[0].max_speed_mbps = 1000
    link = controller.add_link(
        a.id, b.id, LinkType.WAN,
        a_interface_id=a.interfaces[0].id, b_interface_id=b.interfaces[0].id,
    )
    controller.plan.recompute_auto_link_speeds()
    assert link.bandwidth_mbps == FINE

    dialog = DevicePropertiesDialog(a, controller.plan.peer_speeds_for(a))
    controller.edit_device_properties(
        a.id, a.device_model, a.loopback_ip, a.notes, a.native_vlan, a.status,
        dialog._interfaces.result_interfaces(),
    )
    dialog.deleteLater()
    assert controller.plan.get_link(link.id).bandwidth_mbps == FINE


def test_retyping_the_shown_figure_is_an_edit(app):
    """Typing "0" over a stored 0 is how a user marks it unknown."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    from netplanner.gui.dialogs import COL_MAX_SPEED

    dialog = _dialog(0)
    edit = dialog._interfaces.table.cellWidget(0, COL_MAX_SPEED)
    edit.selectAll()
    QTest.keyClick(edit, Qt.Key.Key_0)
    assert edit.text() == "0"
    assert _rates(dialog) == [None]
    dialog.deleteLater()


def test_an_untouched_figure_read_in_another_unit_is_the_text(app):
    """The stored figure only stands for the text in the unit it was
    shown in; read in any other unit, the text is what counts."""
    from netplanner.gui.dialogs import _SpeedEdit

    edit = _SpeedEdit(FINE, MBPS)
    assert edit.text() == "1.544444"
    assert edit.mbps(MBPS) == FINE
    assert edit.mbps(GBPS) == 1544.444
    edit.deleteLater()
