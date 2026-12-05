"""Fractional rates: a T1 is 1.544 Mbps, an E1 2.048 (#272, #275).

Port and link rates are kept to the kilobit, never rounded to a whole
megabit. A whole figure stays an int, so plans holding only whole rates
save exactly as they did before.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netplanner.domain.catalog import PortSpec
from netplanner.domain.entities import (
    GBPS,
    MBPS,
    DeviceType,
    Interface,
    Link,
    LinkType,
    format_speed_mbps,
    format_speed_value,
    normalize_mbps,
)
from netplanner.persistence.project_file import load_project, save_project
from netplanner.persistence.repository import PlanRepository

T1, E1 = 1.544, 2.048


@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    existing = QApplication.instance()
    yield existing or QApplication([])


def _t1_pair(a_mbps: float = T1, b_mbps: float = T1):
    """Two routers patched port to port, with an auto-tracking link."""
    from netplanner.app.controller import AppController

    controller = AppController(repository=MagicMock())
    a = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    b = controller.add_device("rtr2", DeviceType.ROUTER, 400, 0)
    a.interfaces[0].max_speed_mbps = a_mbps
    b.interfaces[0].max_speed_mbps = b_mbps
    link = controller.add_link(
        a.id, b.id, LinkType.WAN,
        a_interface_id=a.interfaces[0].id, b_interface_id=b.interfaces[0].id,
    )
    controller.plan.recompute_auto_link_speeds()
    return controller, a, b, link


# ------------------------------------------------------------------ the rule
@pytest.mark.parametrize(("value", "expected"), [
    (T1, T1),
    (0.064, 0.064),          # a 64 kbps channel is a rate, not "unknown"
    (1.5440000000000003, T1),  # unit-conversion noise is dropped
    (0.001544 * GBPS, T1),
    (0.0004, None),          # rounds to nothing: unset
    (0, None),
    (-5, None),
])
def test_a_rate_is_kept_to_the_kilobit(value, expected):
    assert normalize_mbps(value) == expected


def test_a_whole_rate_stays_an_int():
    """1000.0 would save as 1000.0 and change every whole-rate plan file."""
    rate = normalize_mbps(1.0 * GBPS)
    assert rate == 1000
    assert type(rate) is int


def test_a_fractional_rate_reads_as_typed():
    assert format_speed_mbps(T1) == "1.544 Mbps"
    assert format_speed_mbps(E1) == "2.048 Mbps"
    assert format_speed_value(T1, MBPS) == "1.544"


def test_a_tiny_rate_in_gigabits_is_never_exponent_notation():
    """6.4e-05 is text the speed field would refuse to take back."""
    assert format_speed_value(0.064, GBPS) == "0.000064"
    assert format_speed_value(T1, GBPS) == "0.001544"
    assert format_speed_value(0, GBPS) == "0"


# -------------------------------------------------------------------- model
def test_a_catalog_port_keeps_its_fractional_rate():
    """A template's T1 port group builds a T1 port, not a 2 Mbps one."""
    port = PortSpec("Serial0/1/{n}", T1, form="RJ48").build("Serial0/1/0")
    assert port.max_speed_mbps == T1
    assert port.speed_label == "1.544 Mbps"


def test_an_auto_link_between_t1_ports_runs_at_t1():
    _, _, _, link = _t1_pair()
    assert link.bandwidth_mbps == T1


def test_a_t1_into_an_e1_runs_at_the_t1():
    _, _, _, link = _t1_pair(a_mbps=E1)
    assert link.bandwidth_mbps == T1


# ------------------------------------------------------------- persistence
def test_t1_rates_survive_a_project_file(tmp_path):
    controller, _, _, link = _t1_pair()
    path = tmp_path / "t1.netplan"
    save_project(controller.plan, path)

    loaded = load_project(path)
    assert loaded.get_link(link.id).bandwidth_mbps == T1
    assert {d.interfaces[0].max_speed_mbps for d in loaded.devices} == {T1}


def test_t1_rates_survive_the_database(tmp_path):
    controller, _, _, link = _t1_pair()
    repo = PlanRepository(db_path=tmp_path / "t1.db")
    repo.save(controller.plan)

    loaded = repo.load(controller.plan.id)
    assert loaded.get_link(link.id).bandwidth_mbps == T1
    assert {d.interfaces[0].max_speed_mbps for d in loaded.devices} == {T1}


# --------------------------------------------------------- interfaces table
def _rate_cells(dialog, row: int = 0):
    from netplanner.gui.dialogs import COL_MAX_SPEED, COL_UNIT

    table = dialog._interfaces.table
    return table.cellWidget(row, COL_MAX_SPEED), table.cellWidget(row, COL_UNIT)


def _properties(controller, device):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    return DevicePropertiesDialog(device, controller.plan.peer_speeds_for(device))


def test_a_t1_port_opens_as_1_544_mbps(app):
    """The editor used to round a stored T1 to 2 Mbps (#275)."""
    controller, a, _, _ = _t1_pair()
    dialog = _properties(controller, a)
    edit, unit = _rate_cells(dialog)
    assert (edit.text(), unit.currentText()) == ("1.544", "Mbps")
    assert dialog._interfaces.result_interfaces()[0].max_speed_mbps == T1
    dialog.deleteLater()


@pytest.mark.parametrize(("typed", "unit", "stored"), [
    ("1.544", MBPS, T1),
    ("2.048", MBPS, E1),
    ("0.064", MBPS, 0.064),      # under 1 Mbps used to read as blank
    ("0.001544", GBPS, T1),
    ("1", GBPS, 1000),
])
def test_a_typed_rate_is_stored_as_typed(app, typed, unit, stored):
    controller, a, _, _ = _t1_pair()
    dialog = _properties(controller, a)
    edit, unit_combo = _rate_cells(dialog)
    unit_combo.set_unit(unit)
    edit.setText(typed)
    rate = dialog._interfaces.result_interfaces()[0].max_speed_mbps
    assert rate == stored
    assert type(rate) is type(stored)
    dialog.deleteLater()


def test_switching_units_keeps_a_t1(app):
    controller, a, _, _ = _t1_pair()
    dialog = _properties(controller, a)
    edit, unit = _rate_cells(dialog)
    unit.set_unit(GBPS)
    assert edit.text() == "0.001544"
    unit.set_unit(MBPS)
    assert edit.text() == "1.544"
    assert dialog._interfaces.result_interfaces()[0].max_speed_mbps == T1
    dialog.deleteLater()


def test_a_typed_t1_reaches_the_link(app):
    """End to end: retyping both ends as T1 re-rates the auto link."""
    controller, a, b, link = _t1_pair(a_mbps=1000, b_mbps=1000)
    for device in (a, b):
        dialog = _properties(controller, device)
        edit, unit = _rate_cells(dialog)
        unit.set_unit(MBPS)
        edit.setText("1.544")
        controller.edit_device_properties(
            device.id, device.device_model, device.loopback_ip, device.notes,
            device.native_vlan, device.status, dialog._interfaces.result_interfaces(),
        )
        dialog.deleteLater()
    assert controller.plan.get_link(link.id).bandwidth_mbps == T1


# -------------------------------------------------------------- link dialog
def _link_dialog(link: Link, derived: float | None = None):
    from netplanner.gui.dialogs import LinkPropertiesDialog

    return LinkPropertiesDialog(link, derived_speed_mbps=derived)


def test_an_auto_t1_link_shows_and_keeps_its_rate(app):
    _, _, _, link = _t1_pair()
    dialog = _link_dialog(link, derived=T1)
    assert "1.544 Mbps" in dialog.auto_check.text()
    assert dialog.bandwidth_spin.text() == "1.544 Mbps"
    assert dialog.result_bandwidth() == T1
    dialog.deleteLater()


def test_a_hand_entered_t1_is_stored_as_typed(app):
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False)
    dialog = _link_dialog(link)
    dialog.unit_combo.setCurrentIndex(0)  # Mbps
    dialog.bandwidth_spin.setValue(T1)
    assert dialog.result_bandwidth() == T1
    dialog.unit_combo.setCurrentIndex(1)  # Gbps
    assert dialog.bandwidth_spin.text() == "0.001544 Gbps"
    dialog.unit_combo.setCurrentIndex(0)
    assert dialog.result_bandwidth() == T1
    dialog.deleteLater()


def test_a_whole_link_rate_reads_unpadded_and_stays_an_int(app):
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False, bandwidth_mbps=500)
    dialog = _link_dialog(link)
    assert dialog.bandwidth_spin.text() == "500 Mbps"  # not "500.000 Mbps"
    dialog.bandwidth_spin.setValue(750)
    rate = dialog.result_bandwidth()
    assert rate == 750
    assert type(rate) is int
    dialog.deleteLater()


def test_an_untouched_t1_link_is_kept_exactly(app):
    """OK with nothing changed keeps the stored figure (#182)."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False, bandwidth_mbps=T1)
    dialog = _link_dialog(link)
    assert dialog.result_bandwidth() == T1
    dialog.deleteLater()


def test_an_interface_rate_is_a_float_field():
    """The model states fractions outright, not as a tolerated accident."""
    assert Interface(name="Serial0/0/0", max_speed_mbps=T1).speed_mbps == T1


# ------------------------------------------------------------------ locales
@pytest.fixture
def german(app):
    """A comma-decimal locale, where "1.544" means fifteen hundred."""
    from PyQt6.QtCore import QLocale

    previous = QLocale()
    QLocale.setDefault(QLocale(QLocale.Language.German, QLocale.Country.Germany))
    yield
    QLocale.setDefault(previous)


def test_a_t1_link_reads_back_exactly_in_a_comma_locale(german):
    """The field's text is read back by its locale: a "." written there
    would be a thousands separator, and 1.544 would come back as 1544."""
    link = Link(a_device_id="a", b_device_id="b", bandwidth_auto=False, bandwidth_mbps=T1)
    dialog = _link_dialog(link)
    assert dialog.bandwidth_spin.text() == "1,544 Mbps"
    dialog.bandwidth_spin.interpretText()
    assert dialog.bandwidth_spin.value() == T1
    dialog.unit_combo.setCurrentIndex(1)  # Gbps
    assert dialog.bandwidth_spin.text() == "0,001544 Gbps"
    dialog.bandwidth_spin.interpretText()
    dialog.unit_combo.setCurrentIndex(0)
    assert dialog.result_bandwidth() == T1
    dialog.deleteLater()


def test_a_t1_port_is_typed_and_shown_with_a_comma(german):
    controller, a, _, _ = _t1_pair()
    dialog = _properties(controller, a)
    edit, _ = _rate_cells(dialog)
    assert edit.text() == "1,544"
    edit.setText("2,048")
    assert dialog._interfaces.result_interfaces()[0].max_speed_mbps == E1
    dialog.deleteLater()


def test_a_rate_field_with_no_decimals_keeps_its_zeros(app):
    """Only zeros after the decimal point are trimmed: 100 stays 100."""
    from netplanner.gui.dialogs import _RateSpinBox

    spin = _RateSpinBox()
    spin.setRange(0, 1000)
    spin.setDecimals(0)
    spin.setValue(100)
    assert spin.text() == "100"
    spin.deleteLater()


def test_the_rate_field_takes_only_the_digits_it_keeps(app):
    """Three decimals in Mbps and six in Gbps: the kilobit either way."""
    controller, a, _, _ = _t1_pair()
    dialog = _properties(controller, a)
    edit, unit = _rate_cells(dialog)
    assert edit.validator().decimals() == 3
    unit.set_unit(GBPS)
    assert edit.validator().decimals() == 6
    dialog.deleteLater()


def test_an_unreadable_rate_is_unknown(app):
    """Text the field's locale can't read as a number carries no rate."""
    from netplanner.gui.dialogs import _SpeedEdit

    edit = _SpeedEdit(None, MBPS)
    edit.setValidator(None)
    edit.setText("fast")
    assert edit.mbps(MBPS) is None
    edit.deleteLater()
