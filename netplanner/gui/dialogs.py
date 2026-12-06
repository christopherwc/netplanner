"""Dialogs: device properties editor (general info + interfaces)."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import replace
from ipaddress import ip_interface
from typing import ClassVar, NamedTuple, cast

from PyQt6.QtCore import QLocale, Qt, pyqtSignal
from PyQt6.QtGui import QDoubleValidator
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from netplanner.domain.catalog import (
    DeviceTemplate,
    ModuleTemplate,
    find_template,
    free_slots,
    load_catalog,
    merge_template_interfaces,
    modules_for,
    optics,
)
from netplanner.domain.catalog.hardware import Part
from netplanner.domain.config_interfaces import (
    ParsedInterface,
    SyncOutcome,
    mirror_interfaces,
    parse_interfaces,
    sync_outcome,
)
from netplanner.domain.entities import (
    DEFAULT_MAX_SPEED_MBPS,
    GBPS,
    MBPS,
    SPEED_DECIMALS,
    Component,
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
    Transceiver,
    VlanMode,
    best_unit_for,
    blank_mac,
    format_speed_mbps,
    format_speed_value,
    is_mac,
    negotiate_rates,
    normalize_mbps,
)
from netplanner.errors import ConfigImportError
from netplanner.export.styles import link_style_for
from netplanner.gui.config_viewer import ConfigViewerDialog
from netplanner.gui.hardware_tab import HardwareTab
from netplanner.gui.qtutil import PlainMessageBox, mute, plain, required, weak_call
from netplanner.persistence.checks import (
    MAX_SPEED_MBPS,
    TITLE_NAME_MAX,
    escaped,
    failure_frames,
    failure_summary,
    os_reason,
    path_text,
    shown,
)

logger = logging.getLogger(__name__)

# Column layout of the interfaces table. Named rather than numbered
# because the rate, its unit and the negotiated figure read as a group
# and have to stay adjacent: hand-renumbering them is how a cell ends up
# wired to the widget next door.
COL_NAME = 0
COL_TERMINAL = 1
COL_MAX_SPEED = 2
COL_UNIT = 3
COL_NEGOTIATED = 4
COL_CAGE = 5
COL_MODULE = 6
COL_IP = 7
COL_MAC = 8
COL_VLAN_MODE = 9
COL_VLANS = 10

_COLUMN_LABELS = [
    "Name",
    "Terminal",
    "Maximum Interface Speed",
    "Unit",
    "Negotiated",
    "Cage",
    "Module",
    "IP address (CIDR)",
    "MAC address",
    "VLAN mode",
    "VLAN(s)",
]

# Row order for the VLAN Mode dropdown in the interfaces table.
_VLAN_MODE_CHOICES = [VlanMode.ACCESS, VlanMode.TRUNK]

# Row order for the Status dropdown in the General tab.
_STATUS_CHOICES = [DeviceStatus.ACTIVE, DeviceStatus.PLANNED, DeviceStatus.BROKEN]

VLAN_MIN, VLAN_MAX = 1, 4094  # valid 802.1Q VLAN ID range

# How much of a port name or VLAN(s) text a refusal quotes, and how many
# of a list's bad entries it names before "and N more".
_QUOTE_MAX = 40
_MAX_NOTES = 5  # import notes listed in one box; see _import_configs
_PART_QUOTE_MAX = 16
# How many ports a message names before "and N more".
_PORTS_LISTED = 5
_PARTS_LISTED = 3
_VLAN_RANGE = re.compile(r"\d+\s*-\s*\d+")


class _RowProblem(NamedTuple):
    """A row the Interfaces tab refuses: where, and what to say."""

    row: int
    column: int
    text: str

# Bandwidth entry units and their Mbps multiplier. Storage stays Mbps;
# only the input is converted, so a plan saved in Gbps and reopened in
# Mbps holds the same number.
BANDWIDTH_UNITS = (("Mbps", 1), ("Gbps", 1000))


def _listed_ports(names: Sequence[str]) -> str:
    """Port names for a sentence: bare, as port names read, but each
    on one line and cut short, as a name loaded from a file can be
    anything. The first few only, as the delete question lists
    devices: a card can carry dozens of ports."""
    listed = ", ".join(escaped(name, _QUOTE_MAX) for name in names[:_PORTS_LISTED])
    if len(names) > _PORTS_LISTED:
        listed += f", and {len(names) - _PORTS_LISTED} more"
    return listed


def _cabled_ports_warning(names: Sequence[str]) -> str:
    """'Gig0/1 has a cable plugged in. Removing it leaves …' for a
    question about removing ports that are cabled."""
    plural = len(names) != 1
    return (
        f"{_listed_ports(names)} {'have cables' if plural else 'has a cable'} plugged in. "
        f"Removing {'them' if plural else 'it'} leaves the "
        f"cable{'s' if plural else ''} without a port on this device."
    )


def _format_mbps(mbps: float) -> str:
    """Render a Mbps figure in whichever unit reads better."""
    return format_speed_mbps(mbps)


class _UnitCombo(QComboBox):
    """Mbps/Gbps selector for one row of the interfaces table.

    Gbps is first, and so the default for a port with no figure of its
    own, because ports are specified in gigabits far more often than
    megabits — and because a bare "2.5" typed beside a 10 Gbps type
    means 2.5 Gbps to everyone except a parser that assumes Mbps.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.addItem("Gbps", GBPS)
        self.addItem("Mbps", MBPS)
        self._previous = GBPS

    def unit(self) -> int:
        """Mbps per displayed unit: 1000 for Gbps, 1 for Mbps."""
        data = self.currentData()
        return data if isinstance(data, int) else GBPS

    def previous_unit(self) -> int:
        """The unit in force before the current selection.

        Switching units re-expresses the rate beside it rather than
        rescaling it, and re-expressing needs to know what the number
        on screen meant a moment ago.
        """
        return self._previous

    def remember_unit(self) -> None:
        """Mark the current unit as the one a later switch moves from."""
        self._previous = self.unit()

    def set_unit(self, unit: int) -> None:
        index = self.findData(unit)
        if index >= 0:
            self.setCurrentIndex(index)
        self.remember_unit()


def _in_locale(figure: str, locale: QLocale) -> str:
    """A plain "1.544" figure written as `locale` writes numbers.

    Qt reads a field's text back by its locale, where "." can be the
    thousands separator: in German, "1.544" is 1544 and a T1 is "1,544".
    """
    return figure.replace(".", locale.decimalPoint())


class _RateSpinBox(QDoubleSpinBox):
    """A rate field that shows a figure as it reads, not padded out.

    The decimals set how finely a rate is kept (a T1's 1.544), but a
    1000 Mbps link should still read "1000", not "1000.000". Qt writes
    the figure in the field's locale, and only the zeros after the
    locale's decimal point are trimmed, so the text reads back exactly.
    """

    def textFromValue(self, value: float) -> str:
        text = super().textFromValue(value)
        whole, point, fraction = text.partition(self.locale().decimalPoint())
        fraction = fraction.rstrip("0")
        return f"{whole}{point}{fraction}" if fraction else whole


class _SpeedEdit(QLineEdit):
    """The port's maximum rate, as a bare number in the row's unit.

    A number and nothing else. The unit is the selector beside it, so
    there is no spelling to parse and nothing to guess: 2.5 next to Gbps
    is 2.5 Gbps, and cannot be read as anything else.

    Blank is a real value, not an empty one. It means the rate has not
    been established — a licensed radio nobody has measured, a handoff
    whose contracted rate is not known yet — and it is carried as
    unknown rather than quietly filled in with a plausible figure.

    Until the user types in it, the field gives back the figure it was
    set to, exactly: a stored 0, or a rate finer than a kilobit from a
    plan file, survives an OK nobody meant as an edit (#291). A unit
    switch hands that figure back to set_mbps, so it survives that too.
    Typing always counts, even retyping what was shown.
    """

    def __init__(self, mbps: float | None, unit: int, parent=None):
        super().__init__(parent)
        # Rates are kept to the kilobit (normalize_mbps): three decimals
        # in Mbps, six in Gbps. set_mbps sets the count for the unit, so
        # the field never takes a digit it would then round away.
        self._validator = QDoubleValidator(0.0, 1_000_000.0, SPEED_DECIMALS + 3, self)
        self._validator.setNotation(QDoubleValidator.Notation.StandardNotation)
        self.setValidator(self._validator)
        self.setPlaceholderText("unknown")
        self.set_mbps(mbps, unit)

    def mbps(self, unit: int) -> float | None:
        """The rate in Mbps, or None when the field is blank.

        Untouched since set_mbps, read in the unit it was shown in, it is
        the figure set_mbps was given, exactly as stored (#291).

        Otherwise it is the text, kept to the kilobit, so a T1 typed as
        1.544 Mbps stays 1.544 and a 64 kbps channel 0.064; a whole
        figure comes back as an int (normalize_mbps). Anything rounding
        to zero reads as unknown. The validator keeps out non-numbers,
        so the remaining cases are a blank field and a figure rounding
        to zero. The text is read in the field's locale, as the
        validator read it: "1,544" in German.
        """
        # isModified is set by typing and cleared by setText, so a typed
        # figure counts even when it matches the text that was shown.
        untouched = not self.isModified() and self.text() == self._shown_text
        if untouched and unit == self._shown_unit:
            return self._shown_mbps
        text = self.text().strip()
        if not text:
            return None
        value, ok = self.locale().toDouble(text)
        if not ok:
            return None
        return normalize_mbps(value * unit)

    def set_mbps(self, mbps: float | None, unit: int) -> None:
        """Show a stored rate in `unit`, or clear the field for None."""
        self._validator.setDecimals(SPEED_DECIMALS if unit == MBPS else SPEED_DECIMALS + 3)
        self._shown_mbps = mbps
        self._shown_unit = unit
        self._shown_text = (
            "" if mbps is None else _in_locale(format_speed_value(mbps, unit), self.locale())
        )
        self.setText(self._shown_text)


class DevicePropertiesDialog(QDialog):
    """Edit everything about a device in one place, across two tabs:

    - **General**: device model, loopback IP, native VLAN, status
      (Active/Planned/Broken), and notes.
    - **Interfaces**: name, type, IP, MAC, VLAN mode, and VLAN(s) per
      port, plus the rate each port will negotiate. `peer_speeds` maps
      interface id to the rate of the port at the far end of its link,
      which is what makes that figure real rather than a guess; without
      it every port simply shows its own rate.
    - **Configs**: attached configuration files, importable from disk and
      viewable in a read-only syntax-highlighted viewer.

    Existing interfaces keep their ids so links referencing them stay
    attached; new rows become brand-new Interface objects on accept.
    """

    def __init__(
        self,
        device: Device,
        peer_speeds: dict[str, float | None] | None = None,
        parent=None,
        *,
        linked_ports: set[str] | None = None,
    ):
        super().__init__(parent)
        self._device_type = device.device_type
        # Ports with a cable in them: applying a template that drops one
        # asks first, since the cable would be left without a port.
        self._linked_ports = linked_ports if linked_ports is not None else set()
        self.setWindowTitle(f"Properties — {escaped(device.name, TITLE_NAME_MAX)}")
        self.resize(680, 440)

        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        # Kept so a refused OK can show the rows it names.
        self._tabs = tabs

        self._general = _GeneralTab(device)
        tabs.addTab(self._general, "General")
        self._general.apply_template_btn.clicked.connect(self._choose_template)
        # A workstation or a card reader has no vendor templates; an
        # empty picker would be a dead end, so say so up front instead.
        if not any(t.device_type is device.device_type for t in load_catalog()):
            self._general.apply_template_btn.setEnabled(False)
            self._general.apply_template_btn.setToolTip(
                f"No templates for {device.device_type.label} devices yet."
            )

        self._interfaces = _InterfacesTab(device, peer_speeds, linked_ports=self._linked_ports)
        self._interfaces.add_module_btn.clicked.connect(self._choose_module)
        tabs.addTab(self._interfaces, "Interfaces")

        self._configs = _ConfigsTab(device)
        tabs.addTab(self._configs, "Configs")
        self._update_configs_title()
        # The title counts the tab's working list, so it follows imports
        # and removals made while the dialog is open (#205). weak_call, not
        # a lambda over tabs: the tab is a Qt child of tabs (see weak_call).
        self._configs.count_changed.connect(weak_call(self, "_update_configs_title"))

        # Servers get a Hardware tab: CPUs, memory, drives, controllers.
        self._device_components = list(device.components)
        self._hardware: HardwareTab | None = None
        if device.device_type is DeviceType.SERVER:
            self._hardware = HardwareTab(device.components)
            tabs.addTab(self._hardware, "Hardware")
            self._hardware.add_btn.clicked.connect(self._choose_component)
            self._hardware.remove_btn.clicked.connect(self._remove_components)
            self._refresh_hardware_host()
        self._configs.sync_requested.connect(self._sync_interfaces_from_config)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def accept(self) -> None:
        """Close only when every interface row can be kept as typed.

        A port whose name was cleared, a VLAN cell that isn't a VLAN, an
        IP cell or a loopback that isn't an address, is refused here
        rather than dropped, guessed at or stored as typed, so OK never
        deletes a port (and strands its cable), changes a VLAN unseen, or
        saves an address Validate can't read.
        """
        if self._refuse_loopback_problem():
            return
        if self._refuse_interface_problems("Device properties"):
            return
        super().accept()

    def _refuse_loopback_problem(self) -> bool:
        """Warn when the Loopback IP isn't an address, quoting it, and
        return True if so.

        Empty is fine (no loopback), as is an address without a prefix
        length, which reads as a /32.
        """
        text = self._general.loopback_edit.text().strip()
        if not text:
            return False
        try:
            ip_interface(text)
        except ValueError:
            self._tabs.setCurrentWidget(self._general)
            self._general.loopback_edit.setFocus()
            self._general.loopback_edit.selectAll()
            PlainMessageBox.warning(
                self,
                "Device properties",
                f"Loopback IP {shown(text, _QUOTE_MAX)} is not an IP address. "
                "Enter an address such as 10.255.0.1/32, or leave it empty.",
            )
            return True
        return False

    def _refuse_interface_problems(self, title: str, *, rebuilding: bool = False) -> bool:
        """Warn about the Interfaces rows that can't be kept, naming each
        row, and return True if there were any."""
        problems = self._interfaces.problems(rebuilding=rebuilding)
        if not problems:
            return False
        self._tabs.setCurrentWidget(self._interfaces)
        self._interfaces.show_cell(problems[0].row, problems[0].column)
        PlainMessageBox.warning(self, title, "\n".join(p.text for p in problems))
        return True

    # ----------------------------------------------------------------- result
    def result_manufacturer(self) -> str:
        return self._general.manufacturer_edit.text().strip()

    def result_device_model(self) -> str:
        return self._general.model_edit.text().strip()

    def result_loopback_ip(self) -> str | None:
        return self._general.loopback_edit.text().strip() or None

    def result_notes(self) -> str:
        return self._general.notes_edit.toPlainText()

    def result_native_vlan(self) -> int:
        return self._general.native_vlan_spin.value()

    def result_status(self) -> DeviceStatus:
        return self._general.status_combo.currentData()

    def result_interfaces(self) -> list[Interface]:
        return self._interfaces.result_interfaces()

    def result_components(self) -> list[Component]:
        if self._hardware is None:
            return list(self._device_components)
        return self._hardware.components()

    def result_configs(self) -> list[ConfigFile]:
        return self._configs.result_configs()

    # ------------------------------------------------------------ templates
    def _choose_template(self) -> None:
        from netplanner.gui.template_picker import TemplatePickerDialog

        # Checked before the picker too, so nobody chooses a template
        # only to be told the table can't take one yet.
        if self._refuse_interface_problems("Apply template", rebuilding=True):
            return
        picker = TemplatePickerDialog(self._device_type, parent=self)
        template = picker.selected_template() if picker.exec() else None
        if template is not None:
            self.apply_template(template)

    def _update_configs_title(self) -> None:
        """Title the Configs tab with its working list's count."""
        index = self._tabs.indexOf(self._configs)
        self._tabs.setTabText(index, f"Configs ({self._configs.config_count()})")

    def apply_template(self, template: DeviceTemplate) -> bool:
        """Give the device `template`'s ports, model and manufacturer.

        Applied to the dialog's working copy, like a config sync, so it
        is part of the one undo step OK makes and Cancel discards it.
        Returns False when the user declines to drop cabled ports, or
        when a row can't be read as typed: the table is rebuilt from it,
        so a port whose name was cleared would otherwise vanish without
        the cabled-port question ever being asked.
        """
        if self._refuse_interface_problems("Apply template", rebuilding=True):
            return False
        current = self._interfaces.result_interfaces()
        merged = merge_template_interfaces(current, template)
        kept = {i.id for i in merged}
        dropped = sum(1 for i in current if i.id in self._linked_ports and i.id not in kept)
        if dropped:
            plural = "s" if dropped != 1 else ""
            answer = PlainMessageBox.question(
                self,
                "Apply template",
                f"{template.label} has no port matching {dropped} port{plural} that "
                f"ha{'ve' if dropped != 1 else 's'} a cable plugged in. Applying it removes "
                f"{'those ports' if dropped != 1 else 'that port'}, and the cable{plural} "
                f"will be left without a port.\n\nApply {template.label} anyway?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return False
        self._interfaces.load_interfaces(merged)
        self._general.manufacturer_edit.setText(template.manufacturer)
        self._general.model_edit.setText(template.model)
        if self._hardware is not None:
            self._refresh_hardware_host()
        # Never overwrite notes someone wrote; fill them only when empty.
        if not self._general.notes_edit.toPlainText().strip():
            self._general.notes_edit.setPlainText(template.summary)
        return True

    # ------------------------------------------------------------- hardware
    def _host(self) -> DeviceTemplate | None:
        return find_template(f"{self.result_manufacturer()}/{self.result_device_model()}")

    def _refresh_hardware_host(self) -> None:
        host = self._host()
        required(self._hardware, "hardware tab").set_hardware(host.hardware if host else None)

    def _choose_component(self) -> None:
        from netplanner.gui.hardware_tab import ComponentPickerDialog

        hardware_tab = required(self._hardware, "hardware tab")
        host = self._host()
        if host is None or host.hardware is None or host.options is None:
            PlainMessageBox.information(
                self,
                "Add component",
                "Components can be added to a server placed from a template; this "
                "device's model isn't a catalog server. Apply a server template first.",
            )
            return
        picker = ComponentPickerDialog(
            list(host.options.parts), host.hardware, hardware_tab.components(), parent=self
        )
        choice = picker.selection() if picker.exec() else None
        if choice is not None:
            self.add_component(*choice)

    def add_component(self, part: Part, quantity: int, slot: str) -> None:
        """Fit `part`: a Hardware row, plus the ports of a NIC card."""
        component, interfaces = part.to_component(quantity, slot)
        required(self._hardware, "hardware tab").add(component)
        for iface in interfaces:
            self._interfaces._append_row(
                iface.name, iface.max_speed_mbps, "", iface.mac_address,
                iface.vlan_mode, "1", iface.id,
            )

    def _remove_components(self) -> None:
        """Remove the selected components, asking first whether a network
        card's ports go too. The question comes before anything is
        removed, and Cancel (or closing it) removes nothing (#230). The
        rows are read once, so what's removed is what was asked about."""
        hardware = required(self._hardware, "hardware tab")
        rows = hardware.selected_rows()
        chosen = hardware.components_in(rows)
        port_ids = {i for c in chosen for i in c.interface_ids}
        # Only the card's ports still in the table: some may have been
        # removed by hand already, and with none left there's nothing to ask.
        ports = len(self._interfaces.port_rows(port_ids))
        if not ports:
            hardware.remove_rows(rows)
            return
        cards = sum(1 for c in chosen if c.interface_ids)
        # Name the card's cabled ports, as Remove selected does (#211):
        # removing them leaves their cables without a port, so No is the
        # default when any is cabled.
        cabled = self._interfaces.cabled_port_names(port_ids)
        warning = f"{_cabled_ports_warning(cabled)}\n\n" if cabled else ""
        answer = PlainMessageBox.question(
            self,
            "Remove component",
            f"{warning}Remove the {'cards' if cards != 1 else 'card'} and also the "
            f"{ports} network port{'s' if ports != 1 else ''} "
            f"{'they' if cards != 1 else 'it'} added?\n\n"
            "Yes removes both, No keeps the ports, Cancel removes nothing.",
            buttons=(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel
            ),
            defaultButton=(
                QMessageBox.StandardButton.No if cabled else QMessageBox.StandardButton.NoButton
            ),
        )
        if answer not in (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No):
            return
        hardware.remove_rows(rows)
        if answer == QMessageBox.StandardButton.Yes:
            self._interfaces.remove_interfaces(port_ids)

    # -------------------------------------------------------------- modules
    def _choose_module(self) -> None:
        from netplanner.gui.template_picker import ModulePickerDialog

        model = f"{self.result_manufacturer()} {self.result_device_model()}".strip()
        host = find_template(f"{self.result_manufacturer()}/{self.result_device_model()}")
        if host is None:
            reason = (
                f"Modules can be added to a device placed from a template; "
                f"{shown(model or 'this device', _QUOTE_MAX)} isn't a catalog model."
            )
        elif not modules_for(host.manufacturer, host.model):
            reason = f"No network modules are listed for the {host.label}."
        else:
            current = self._interfaces.result_interfaces()
            slots = {
                m.kind: free_slots(host, current, m.kind)
                for m in modules_for(host.manufacturer, host.model)
            }
            usable = [m for m in modules_for(host.manufacturer, host.model) if slots[m.kind]]
            if not usable:
                PlainMessageBox.information(
                    self,
                    "Add module",
                    f"Every module slot on the {host.label} is in use. Remove a "
                    "module's ports first to fit a different one.",
                )
                return
            picker = ModulePickerDialog(usable, slots, parent=self)
            choice = picker.selection() if picker.exec() else None
            if choice is not None:
                self.add_module(*choice)
            return
        PlainMessageBox.information(self, "Add module", reason)

    def add_module(self, module: ModuleTemplate, slot: str) -> None:
        """Append `module`'s ports in `slot` as new rows.

        They are ordinary new interfaces from here on, committed with OK
        like any other edit and removed like any other port.
        """
        for iface in module.build_interfaces(slot):
            self._interfaces._append_row(
                iface.name, iface.max_speed_mbps, "", iface.mac_address,
                iface.vlan_mode, "1", None,
            )

    # -------------------------------------------------------------- syncing
    def _sync_interfaces_from_config(self, config: ConfigFile) -> None:
        """Parse the config picked in the Configs tab and merge its
        interface data into the Interfaces tab's working copy.

        Applied to the dialog's in-memory state, not committed via the
        controller — so it becomes part of the single undo step OK
        already produces for this dialog, and Cancel discards it along
        with every other edit.

        The table is rebuilt from its rows, so a row that can't be read
        as typed refuses the sync, and nothing changes. That includes a
        row just added and not named yet, which the rebuild would drop.
        """
        if self._refuse_interface_problems("Sync interfaces", rebuilding=True):
            return
        # This slot is wired straight to a signal, where an exception
        # escaping would end the app; the parsers aim never to raise, and
        # this keeps a slip in one to an error message.
        filename = shown(config.filename, _QUOTE_MAX)
        try:
            parsed = parse_interfaces(config.content, config.config_format)
        except Exception as exc:
            # Logged short, with where it failed and the frames: a parser
            # error's text can quote a line of the config in full.
            logger.error("Parsing interfaces from %s failed: %s\n%s",
                         filename, failure_summary(exc), failure_frames(exc))
            PlainMessageBox.warning(
                self,
                "Sync interfaces",
                f"The interfaces in {filename} couldn't be read, so "
                "nothing was changed.",
            )
            return
        if not parsed:
            PlainMessageBox.information(
                self,
                "Sync interfaces",
                f"No interface configuration was recognized in {filename}.",
            )
            return
        outcome = self._interfaces.apply_parsed_interfaces(parsed)
        touched, terminals = outcome.applied, outcome.terminals
        plural = "s" if touched != 1 else ""
        message = f"Synced {touched} interface{plural} from {filename}."
        if terminals:
            # A terminal carries no IP or VLAN, so the config's values for
            # it are left out; say so rather than drop them silently.
            message += (
                f"\n\nLeft {len(terminals)} terminal{'s' if len(terminals) != 1 else ''} "
                f"unchanged: {_listed_ports(terminals)}."
            )
        if outcome.ambiguous:
            # Several ports share these names' match key and none is named
            # exactly so: which one is meant is the user's call (#187).
            count = len(outcome.ambiguous)
            # Names from the config and the ports they could mean, each
            # on one line and cut short, the first few sets only.
            lines = "\n".join(
                f"  {escaped(name, _QUOTE_MAX)}: {_listed_ports(ports)}"
                for name, ports in outcome.ambiguous[:_PORTS_LISTED]
            )
            if count > _PORTS_LISTED:
                lines += f"\n  and {count - _PORTS_LISTED} more"
            message += (
                f"\n\nSkipped {count} interface{'s' if count != 1 else ''}, each matching "
                f"more than one port:\n{lines}\nRename one of each set of ports exactly "
                "as the config names it, or remove the extra port, then sync again."
            )
        PlainMessageBox.information(self, "Sync interfaces", message)


class _GeneralTab(QWidget):
    """Device model, loopback IP, native VLAN, status, and notes.

    All of these are shown by default on the card once set — native
    VLAN always shows (defaulting to 1, like an unconfigured switch)
    and status always shows via the card's color scheme (Active: type
    colors, Planned: type colors + diagonal stripes, Broken: grayed out).
    """

    def __init__(self, device: Device, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)

        self.manufacturer_edit = QLineEdit(device.manufacturer)
        self.manufacturer_edit.setPlaceholderText("e.g. Cisco, Meraki, MikroTik")
        form.addRow("Manufacturer:", self.manufacturer_edit)

        self.model_edit = QLineEdit(device.device_model)
        self.model_edit.setPlaceholderText("e.g. C9300-48P, MX68, RB5009UG+S+IN")
        form.addRow("Device model:", self.model_edit)

        self.apply_template_btn = QPushButton("Apply template…")
        self.apply_template_btn.setToolTip(
            "Replace this device's ports with a catalog model's: its real "
            "interfaces, console and management ports. Ports with the same "
            "name keep their cables and settings."
        )
        form.addRow("", self.apply_template_btn)

        self.loopback_edit = QLineEdit(device.loopback_ip or "")
        self.loopback_edit.setPlaceholderText("e.g. 10.255.0.1/32")
        form.addRow("Loopback IP:", self.loopback_edit)

        self.native_vlan_spin = QSpinBox()
        self.native_vlan_spin.setRange(VLAN_MIN, VLAN_MAX)
        self.native_vlan_spin.setValue(device.native_vlan)
        form.addRow("Native VLAN:", self.native_vlan_spin)

        self.status_combo = QComboBox()
        for choice in _STATUS_CHOICES:
            self.status_combo.addItem(choice.label, choice)
        self.status_combo.setCurrentIndex(_STATUS_CHOICES.index(device.status))
        form.addRow("Status:", self.status_combo)

        self.notes_edit = QPlainTextEdit(device.notes)
        self.notes_edit.setPlaceholderText("Free-form notes about this device...")
        form.addRow("Notes:", self.notes_edit)


class _InterfacesTab(QWidget):
    """Editable table of the device's ports: rate, IP, MAC, VLAN.

    The VLAN Mode column picks Access or Trunk; the VLAN(s) column's
    meaning depends on the mode — a single VLAN ID for Access, or a
    comma-separated list of VLAN IDs for Trunk (e.g. "10,20,30").

    Maximum Interface Speed is what the port can do on its own, entered
    as a plain number in whatever the Unit column says. Negotiated sits
    next to them and is not an input: it is what the port will actually
    run at once the far end has had its say, recomputed as the rate and
    the unit are edited.
    """

    def __init__(
        self,
        device: Device,
        peer_speeds: dict[str, float | None] | None = None,
        parent=None,
        *,
        linked_ports: set[str] | None = None,
    ):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        # interface id -> the rate of the port at the other end of its
        # link, or None when nothing is patched in.
        self._peer_speeds = peer_speeds or {}
        # Ports with a cable in them: removing one asks first (#163).
        self._linked_ports = linked_ports if linked_ports is not None else set()
        # Each stored port's VLAN fields. The table shows only the one its
        # mode uses, so the other (an access VLAN left on a port config
        # sync made a trunk, say) is carried through, not reset: OK with
        # nothing changed must leave the port as it was (#161).
        self._stored_vlans = {i.id: (i.access_vlan, list(i.trunk_vlans))
                              for i in device.interfaces}

        self.table = QTableWidget(0, len(_COLUMN_LABELS))
        self.table.setHorizontalHeaderLabels(_COLUMN_LABELS)
        required(self.table.horizontalHeader(), "table header").setStretchLastSection(True)
        # Wide enough for a part and its standard: "Cisco QSFP-100G-LR4-S (100GBASE-LR4)".
        self.table.setColumnWidth(COL_MODULE, 260)
        layout.addWidget(self.table)
        # Ticking or unticking a row's Terminal box locks or reopens its
        # network cells. _append_row blocks the table's signals while it
        # builds a row: filling a checkable cell emits itemChanged too,
        # before the row's other cells exist.
        self.table.itemChanged.connect(self._on_item_changed)

        for iface in device.interfaces:
            self._append_row(
                iface.name, iface.max_speed_mbps, iface.ip_address or "",
                iface.mac_address, iface.vlan_mode, _vlans_to_text(iface),
                iface.id, terminal=iface.terminal,
                cage=iface.cage, transceiver=iface.transceiver,
            )

        buttons_row = QHBoxLayout()
        add_btn = QPushButton("Add interface")
        add_btn.clicked.connect(
            lambda: self._append_row(
                "", DEFAULT_MAX_SPEED_MBPS, "", blank_mac(),
                VlanMode.ACCESS, "1", None,
            )
        )
        remove_btn = QPushButton("Remove selected")
        remove_btn.clicked.connect(self._remove_selected)
        # Wired up by DevicePropertiesDialog, which knows the device's
        # model as edited on the General tab.
        self.add_module_btn = QPushButton("Add module…")
        self.add_module_btn.setToolTip(
            "Add an uplink network module's ports, for a device placed from a "
            "template whose model takes modules."
        )
        buttons_row.addWidget(add_btn)
        buttons_row.addWidget(remove_btn)
        buttons_row.addWidget(self.add_module_btn)
        buttons_row.addStretch()
        layout.addLayout(buttons_row)

        layout.addWidget(_hint_label())

    # ------------------------------------------------------------ row helpers
    def _append_row(
        self,
        name: str,
        max_speed_mbps: float | None,
        ip: str,
        mac: str,
        vlan_mode: VlanMode,
        vlans_text: str,
        iface_id: str | None,
        *,
        terminal: bool = False,
        cage: str | None = None,
        transceiver: Transceiver | None = None,
    ) -> None:
        """Add one editable row; iface_id is stashed in UserRole for reuse.

        New rows start at one gigabit, with an all-zeros placeholder MAC
        (see domain.entities.blank_mac) and access-mode VLAN 1; the user
        fills in real values, or leaves them as-is for a rough sketch.

        A field-wiring terminal's row keeps only its name editable: it
        has no rate, IP, MAC or VLAN, so those cells read "—" and are
        locked rather than inviting values that would mean nothing. The
        Terminal checkbox is what says so, and the user can flip it: a
        port added by hand to a panel is often another terminal.
        """
        was_blocked = self.table.blockSignals(True)
        try:
            self._build_row(
                name, max_speed_mbps, ip, mac, vlan_mode, vlans_text, iface_id, terminal,
                cage, transceiver,
            )
        finally:
            self.table.blockSignals(was_blocked)

    def _build_row(
        self,
        name: str,
        max_speed_mbps: float | None,
        ip: str,
        mac: str,
        vlan_mode: VlanMode,
        vlans_text: str,
        iface_id: str | None,
        terminal: bool,
        cage: str | None = None,
        transceiver: Transceiver | None = None,
    ) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)

        name_item = QTableWidgetItem(name)
        name_item.setData(Qt.ItemDataRole.UserRole, iface_id)
        self.table.setItem(row, COL_NAME, name_item)

        terminal_item = QTableWidgetItem()
        terminal_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
        terminal_item.setCheckState(
            Qt.CheckState.Checked if terminal else Qt.CheckState.Unchecked
        )
        terminal_item.setToolTip(
            "Tick for a terminal rather than a network port: field wiring "
            "(reader bus, dry contact, alarm zone) or a serial console. It "
            "has no rate, IP address, MAC address or VLAN."
        )
        self.table.setItem(row, COL_TERMINAL, terminal_item)

        # A rate is shown in the unit it reads best in, so a 1000 Mbps
        # port opens as "1" beside Gbps rather than "1000" beside Mbps.
        unit = best_unit_for(max_speed_mbps) if max_speed_mbps is not None else GBPS
        unit_combo = _UnitCombo()
        unit_combo.set_unit(unit)
        unit_combo.setToolTip(
            "Unit for this row's maximum and negotiated figures. Gbps by "
            "default; switching re-expresses the rate rather than changing it."
        )

        speed_edit = _SpeedEdit(max_speed_mbps, unit)
        speed_edit.setToolTip(
            "The fastest this port can run, in the unit beside it. Leave "
            "blank when the rate is not known — a radio nobody has "
            "measured — and nothing will be assumed on its behalf."
        )
        self.table.setCellWidget(row, COL_MAX_SPEED, speed_edit)
        self.table.setCellWidget(row, COL_UNIT, unit_combo)

        negotiated_item = QTableWidgetItem()
        # Derived, so not editable: what this port runs at is decided by
        # its own maximum and the far end's, never typed here.
        negotiated_item.setFlags(negotiated_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        negotiated_item.setToolTip(
            "What this port will run at: the slower of its own maximum and "
            "the maximum of the port it is patched into."
        )
        self.table.setItem(row, COL_NEGOTIATED, negotiated_item)

        # Both figures follow the inputs as they are edited, so the row
        # always shows what pressing OK would produce. The handlers find
        # their row from the widget rather than closing over the index,
        # which would go stale the moment a row above them is removed.
        speed_edit.textChanged.connect(
            lambda _text, w=speed_edit: self._refresh_negotiated(
                self._row_of(w, COL_MAX_SPEED)
            )
        )
        unit_combo.currentIndexChanged.connect(
            lambda _index, w=unit_combo: self._on_unit_changed(w)
        )

        cage_combo = QComboBox()
        cage_combo.addItem("—", None)
        for form in optics.cages():
            cage_combo.addItem(form, form)
        cage_combo.setCurrentIndex(max(0, cage_combo.findData(cage)))
        cage_combo.setToolTip(
            "The port's socket: RJ45 for fixed copper, or the cage a module "
            "plugs into. — when not known, which accepts any module."
        )
        self.table.setCellWidget(row, COL_CAGE, cage_combo)

        module_combo = QComboBox()
        module_combo.setToolTip(
            "The transceiver fitted in the cage: an optic, a copper module or "
            "a DAC/AOC. A module slower than the port caps its rate."
        )
        self.table.setCellWidget(row, COL_MODULE, module_combo)
        _fill_modules(module_combo, cage, transceiver)
        cage_combo.currentIndexChanged.connect(
            lambda _index, w=cage_combo: self._on_cage_changed(w)
        )
        module_combo.currentIndexChanged.connect(
            lambda _index, w=module_combo: self._refresh_negotiated(
                self._row_of(w, COL_MODULE)
            )
        )

        self.table.setItem(row, COL_IP, QTableWidgetItem(ip))
        self.table.setItem(row, COL_MAC, QTableWidgetItem(mac))

        vlan_mode_combo = QComboBox()
        for choice in _VLAN_MODE_CHOICES:
            vlan_mode_combo.addItem(choice.label, choice)
        vlan_mode_combo.setCurrentIndex(_VLAN_MODE_CHOICES.index(vlan_mode))
        self.table.setCellWidget(row, COL_VLAN_MODE, vlan_mode_combo)

        vlans_item = QTableWidgetItem(vlans_text)
        vlans_item.setToolTip(
            "Access: a single VLAN ID. Trunk: comma-separated VLAN IDs, e.g. 10,20,30"
        )
        self.table.setItem(row, COL_VLANS, vlans_item)

        self._refresh_negotiated(row)  # draw the figure the row starts with

        if terminal:
            self._set_terminal_cells(row, True)

    def _is_terminal(self, row: int) -> bool:
        item = required(self.table.item(row, COL_TERMINAL), "terminal cell")
        return item.checkState() == Qt.CheckState.Checked

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == COL_TERMINAL:
            self._set_terminal_cells(item.row(), self._is_terminal(item.row()))

    def _set_terminal_cells(self, row: int, terminal: bool) -> None:
        """Lock a terminal's network cells, or reopen them for a port.

        Locked cells read "—". Reopened ones start from the defaults a
        new row gets (no IP, placeholder MAC, VLAN 1): whatever they
        held before the row became a terminal was discarded with it.
        """
        for col in (COL_MAX_SPEED, COL_UNIT, COL_CAGE, COL_MODULE, COL_VLAN_MODE):
            required(self.table.cellWidget(row, col), "interface cell widget").setEnabled(
                not terminal
            )
        for col, default in ((COL_IP, ""), (COL_MAC, blank_mac()), (COL_VLANS, "1")):
            item = QTableWidgetItem("—" if terminal else default)
            if terminal:
                item.setFlags(
                    item.flags() & ~Qt.ItemFlag.ItemIsEditable & ~Qt.ItemFlag.ItemIsEnabled
                )
            self.table.setItem(row, col, item)
        self._refresh_negotiated(row)

    def _row_of(self, widget: QWidget, column: int) -> int:
        """Which row holds `widget` in `column`, or -1 if it has gone.

        Row indices shift when a row above is removed, so a signal
        handler cannot hold one. Looking the widget up at signal time is
        the only index that is right when it is used.
        """
        for row in range(self.table.rowCount()):
            if self.table.cellWidget(row, column) is widget:
                return row
        return -1

    def _on_cage_changed(self, cage_combo: QComboBox) -> None:
        """Offer the modules the newly chosen cage takes, keeping the fitted one."""
        row = self._row_of(cage_combo, COL_CAGE)
        # Always a combo: _build_row fills this column and nothing else does.
        module_combo = cast(QComboBox, self.table.cellWidget(row, COL_MODULE))
        _fill_modules(module_combo, cage_combo.currentData(), module_combo.currentData())

    def _row_cage(self, row: int) -> str | None:
        combo = self.table.cellWidget(row, COL_CAGE)
        return combo.currentData() if isinstance(combo, QComboBox) else None

    def _row_module(self, row: int) -> Transceiver | None:
        combo = self.table.cellWidget(row, COL_MODULE)
        return combo.currentData() if isinstance(combo, QComboBox) else None

    def _remove_selected(self) -> None:
        """Remove the selected rows, asking first when any has a cable
        plugged in: the cable would be left without a port (#163)."""
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        cabled = self._cabled_names(sorted(rows))
        if cabled:
            answer = PlainMessageBox.question(
                self,
                "Remove port" + ("s" if len(cabled) != 1 else ""),
                f"{_cabled_ports_warning(cabled)}\n\nRemove anyway?",
                defaultButton=QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        for row in rows:
            self.table.removeRow(row)

    def port_rows(self, ids: set[str]) -> list[int]:
        """The rows, in table order, of the ports with these ids."""
        return [
            row for row in range(self.table.rowCount())
            if required(self.table.item(row, COL_NAME), "name cell").data(
                Qt.ItemDataRole.UserRole
            ) in ids
        ]

    def cabled_port_names(self, ids: set[str]) -> list[str]:
        """Names of the ports with these ids that have a cable plugged in,
        in table order."""
        return self._cabled_names(self.port_rows(ids))

    def _cabled_names(self, rows: list[int]) -> list[str]:
        """Names of the cabled ports among `rows`, in the order given."""
        names = []
        for row in rows:
            item = self.table.item(row, COL_NAME)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) in self._linked_ports:
                names.append(item.text().strip() or "(unnamed)")
        return names

    def _on_unit_changed(self, unit_combo: _UnitCombo) -> None:
        """Re-express this row's maximum in the newly chosen unit.

        Switching the selector is a change of how the rate is written,
        not of the rate: 2.5 under Gbps becomes 2500 under Mbps, and the
        port still runs at the same speed. Rescaling instead — leaving
        2.5 in place to mean 2.5 Mbps — would silently cut a port to a
        thousandth of its rate for the price of one dropdown.
        """
        row = self._row_of(unit_combo, COL_UNIT)
        if row < 0:
            return
        speed_edit = self.table.cellWidget(row, COL_MAX_SPEED)
        # Always a _SpeedEdit: _append_row is the only thing that fills
        # this column. The check is a type narrowing for the lines
        # below, not a case that occurs.
        if isinstance(speed_edit, _SpeedEdit):
            mbps = speed_edit.mbps(unit_combo.previous_unit())
            speed_edit.set_mbps(mbps, unit_combo.unit())
        unit_combo.remember_unit()
        self._refresh_negotiated(row)

    # ----------------------------------------------------------------- result
    def _row_rate_mbps(self, row: int) -> float | None:
        """The maximum this row's port states for itself, in Mbps."""
        speed_edit = self.table.cellWidget(row, COL_MAX_SPEED)
        unit_combo = self.table.cellWidget(row, COL_UNIT)
        if not isinstance(speed_edit, _SpeedEdit):
            return None
        unit = unit_combo.unit() if isinstance(unit_combo, _UnitCombo) else GBPS
        return speed_edit.mbps(unit)

    def _refresh_negotiated(self, row: int) -> None:
        """Redraw one row's negotiated figure from the current inputs."""
        if row < 0:
            return
        item = self.table.item(row, COL_NEGOTIATED)
        unit_combo = self.table.cellWidget(row, COL_UNIT)
        name_item = self.table.item(row, COL_NAME)
        if item is None or name_item is None:
            return

        if self._is_terminal(row):
            item.setText("—")  # a terminal runs at no rate at all
            return
        iface_id = name_item.data(Qt.ItemDataRole.UserRole)
        # The same rule Interface.speed_mbps applies, over the row's cells.
        own = Interface(
            name="", max_speed_mbps=self._row_rate_mbps(row),
            transceiver=self._row_module(row),
        ).speed_mbps
        peer = self._peer_speeds.get(iface_id)
        negotiated = negotiate_rates(own, peer)

        if negotiated is None:
            # A port with no rate of its own, patched into nothing or
            # into another port with no rate: there is nothing to state.
            item.setText("—")
            return
        # Shown in the row's own unit, not whichever unit reads best.
        # Choosing the unit here would move the selector under the
        # person editing the maximum beside it.
        unit = unit_combo.unit() if isinstance(unit_combo, _UnitCombo) else GBPS
        item.setText(_in_locale(format_speed_value(negotiated, unit), self.table.locale()))

    def result_interfaces(self) -> list[Interface]:
        """Collect the edited rows back into Interface objects.

        A row with an empty name is left out: OK, Sync interfaces and
        Apply template first refuse one that was a port (see problems),
        so only a new row nobody named is ever dropped here. VLAN(s) text is parsed
        leniently, as the table is also read mid-edit; the strict check
        is problems().
        """
        result: list[Interface] = []
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, COL_NAME)
            ip_item = self.table.item(row, COL_IP)
            mac_item = self.table.item(row, COL_MAC)
            vlans_item = self.table.item(row, COL_VLANS)
            vlan_mode_combo = self.table.cellWidget(row, COL_VLAN_MODE)

            # Skipped outright rather than read through a ternary: a row
            # with no name cell is not a port, and returning early is
            # also what lets the id below be read without a second guard.
            if name_item is None:
                continue
            name = name_item.text().strip()
            if not name:
                continue
            ip = (ip_item.text() if ip_item else "").strip() or None
            mac = (mac_item.text() if mac_item else "").strip() or blank_mac()
            vlan_mode = (
                vlan_mode_combo.currentData()
                if isinstance(vlan_mode_combo, QComboBox)
                else VlanMode.ACCESS
            )
            vlans_text = (vlans_item.text() if vlans_item else "").strip()
            access_vlan, trunk_vlans = _parse_vlans(vlan_mode, vlans_text)
            iface_id = name_item.data(Qt.ItemDataRole.UserRole)
            if iface_id in self._stored_vlans:
                stored_access, stored_trunk = self._stored_vlans[iface_id]
                if vlan_mode is VlanMode.TRUNK:
                    access_vlan = stored_access
                else:
                    trunk_vlans = list(stored_trunk)
            if self._is_terminal(row):
                # The locked cells hold "—", not values: a terminal
                # keeps the defaults and only its name is ever edited.
                terminal = Interface(name=name, max_speed_mbps=None, terminal=True)
                # A row ticked as a terminal after Add interface has no
                # id yet and keeps the fresh one Interface made.
                if iface_id:
                    terminal.id = iface_id
                result.append(terminal)
                continue

            # Built directly rather than splatted from a dict: a dict
            # of mixed value types has no per-key type, so **kwargs
            # discards every field's type on the way into Interface.
            interface = Interface(
                name=name,
                max_speed_mbps=self._row_rate_mbps(row),
                ip_address=ip,
                mac_address=mac,
                vlan_mode=vlan_mode,
                access_vlan=access_vlan,
                trunk_vlans=trunk_vlans,
                cage=self._row_cage(row),
                transceiver=self._row_module(row),
            )
            # An id only exists for a row that came from a saved port;
            # a row the user just added gets the one Interface made.
            if iface_id:
                interface.id = iface_id
            result.append(interface)
        return result

    def show_cell(self, row: int, column: int) -> None:
        """Select a cell and scroll it into view: the one a refusal names."""
        self.table.setCurrentCell(row, column)
        self.table.setFocus()  # so typing reaches the cell once the warning closes
        item = self.table.item(row, column)
        if item is not None:
            self.table.scrollToItem(item)

    def problems(self, *, rebuilding: bool = False) -> list[_RowProblem]:
        """Rows OK would refuse, each named by its row number, with the
        cell to fix.

        A port whose name was cleared is refused rather than dropped:
        dropping it would take its IP, VLANs and module with it and leave
        any cable on it pointing at a port that no longer exists. A row
        carrying an id is such a port, whether it was saved or came from
        a template or a fitted card. A new row nobody named is dropped,
        so Add interface followed by OK doesn't trap the user; when
        `rebuilding` (a config sync or a template, which reload the table
        from its rows), it is refused too, since the reload would drop it
        while it is still being filled in. A VLAN cell must hold a VLAN,
        or for a trunk a comma-separated list of them; a terminal has
        none. On OK, an IP cell must be empty or hold an address, with or
        without a prefix length (#286): it was stored as typed and only
        surfaced later as an unreadable address in Validate. Only the
        form is checked, as Validate checks it. Not when `rebuilding`: a
        sync or template keeps the cell's text, and a sync may be the
        very thing that replaces it with a good address. A MAC cell is
        checked the same way (#305): empty, or a MAC in a usual form.
        """
        found = []
        for row in range(self.table.rowCount()):
            number = row + 1
            name_item = self.table.item(row, COL_NAME)
            if name_item is None:
                continue
            name = name_item.text().strip()
            if not name:
                if name_item.data(Qt.ItemDataRole.UserRole):
                    found.append(_RowProblem(
                        row, COL_NAME,
                        f"Row {number}: the port's name is empty; name it or remove the row",
                    ))
                elif rebuilding:
                    found.append(_RowProblem(
                        row, COL_NAME,
                        f"Row {number}: the new port has no name yet; name it or "
                        "remove the row first",
                    ))
                continue
            if self._is_terminal(row):
                continue
            ip_item = self.table.item(row, COL_IP)
            ip_text = (ip_item.text() if ip_item else "").strip()
            if ip_text and not rebuilding:
                try:
                    ip_interface(ip_text)
                except ValueError:
                    found.append(_RowProblem(
                        row, COL_IP,
                        f"Row {number} ({shown(name, _QUOTE_MAX)}): the IP address "
                        f"{shown(ip_text, _QUOTE_MAX)} isn't an address; enter one such as "
                        "10.0.0.1/24, or leave it empty",
                    ))
            mac_item = self.table.item(row, COL_MAC)
            mac_text = (mac_item.text() if mac_item else "").strip()
            if mac_text and not rebuilding and not is_mac(mac_text):
                found.append(_RowProblem(
                    row, COL_MAC,
                    f"Row {number} ({shown(name, _QUOTE_MAX)}): the MAC address "
                    f"{shown(mac_text, _QUOTE_MAX)} isn't a MAC address; enter one such as "
                    "00:11:22:33:44:55, or leave it empty",
                ))
            vlans_item = self.table.item(row, COL_VLANS)
            mode_combo = self.table.cellWidget(row, COL_VLAN_MODE)
            vlan_mode = (
                mode_combo.currentData()
                if isinstance(mode_combo, QComboBox)
                else VlanMode.ACCESS
            )
            problem = _vlans_problem(vlan_mode, vlans_item.text() if vlans_item else "")
            if problem:
                found.append(_RowProblem(
                    row, COL_VLANS,
                    f"Row {number} ({shown(name, _QUOTE_MAX)}): {problem}; "
                    "fix the row or remove it",
                ))
        return found

    def apply_parsed_interfaces(self, parsed: list[ParsedInterface]) -> SyncOutcome:
        """Merge parsed config values into the table (Sync from the
        Configs tab): a matching row's IP/VLAN cells are overwritten,
        an unmatched parsed interface becomes a new row, and a matching
        terminal row is left as it is (#193). Rebuilds the table from
        result_interfaces() + mirror_interfaces() rather than patching
        cells in place, so this stays in lockstep with the exact same
        matching and merge rules a headless caller gets from
        config_interfaces directly. Returns its SyncOutcome: how many
        parsed interfaces were applied (matched or added), the terminals
        left unchanged, and the names left out as ambiguous (#187).
        """
        current = self.result_interfaces()
        outcome = sync_outcome(current, parsed)
        self.load_interfaces(mirror_interfaces(current, parsed))
        return outcome

    def remove_interfaces(self, ids: set[str]) -> None:
        """Drop the rows of these interface ids (a removed NIC card's ports)."""
        for row in reversed(range(self.table.rowCount())):
            item = required(self.table.item(row, COL_NAME), "name cell")
            if item.data(Qt.ItemDataRole.UserRole) in ids:
                self.table.removeRow(row)

    def load_interfaces(self, interfaces: list[Interface]) -> None:
        """Replace every row with `interfaces` (config sync, templates)."""
        self.table.setRowCount(0)
        for iface in interfaces:
            self._append_row(
                iface.name, iface.max_speed_mbps, iface.ip_address or "",
                iface.mac_address, iface.vlan_mode, _vlans_to_text(iface),
                iface.id, terminal=iface.terminal,
                cage=iface.cage, transceiver=iface.transceiver,
            )


def _fill_modules(
    combo: QComboBox, cage: str | None, current: Transceiver | None
) -> None:
    """List the modules `cage` takes, with `current` selected.

    A fitted module the cage does not take stays in the list, marked, so
    changing the cage never silently unplugs it; validation reports it.
    """
    was_blocked = combo.blockSignals(True)
    try:
        combo.clear()
        combo.addItem("None", None)
        for spec in optics.transceivers_for(cage):
            combo.addItem(spec.label, spec.build())
        if current is not None:
            # Compared by value: each listed module is a fresh snapshot,
            # so the fitted one is never the same object as its entry.
            index = next(
                (i for i in range(combo.count()) if combo.itemData(i) == current), -1
            )
            if index < 0:
                note = "" if optics.fits(cage, current.form) else " — does not fit"
                maker = f"{current.manufacturer} " if current.manufacturer else ""
                combo.addItem(f"{maker}{current.label}{note}", current)
                index = combo.count() - 1
            combo.setCurrentIndex(index)
    finally:
        combo.blockSignals(was_blocked)


def _vlans_to_text(iface: Interface) -> str:
    """Render an interface's VLAN membership for the editable text cell."""
    if iface.vlan_mode is VlanMode.TRUNK:
        return ",".join(str(v) for v in iface.trunk_vlans)
    return str(iface.access_vlan)


def _parse_vlans(vlan_mode: VlanMode, text: str) -> tuple[int, list[int]]:
    """Parse the VLAN(s) cell into (access_vlan, trunk_vlans).

    Lenient, since the table is also read mid-edit: out-of-range or
    non-numeric entries are skipped, and a safe default (VLAN 1 / an
    empty trunk list) is used when nothing valid was entered. OK never
    gets this far with such text: _vlans_problem refuses it first.
    """
    if vlan_mode is VlanMode.TRUNK:
        vlans: dict[int, None] = {}  # each VLAN once, in the order typed
        for part in text.split(","):
            vlan = _cell_vlan(part.strip())
            if vlan is not None:
                vlans[vlan] = None
        return 1, list(vlans)
    vlan = _cell_vlan(text)
    return (vlan, []) if vlan is not None else (1, [])


def _vlans_problem(vlan_mode: VlanMode, text: str) -> str | None:
    """What is wrong with a VLAN(s) cell's text, or None if it reads.

    The strict reading _parse_vlans is lenient about. An empty cell is
    fine: an access port then sits in VLAN 1, and a trunk carries no
    VLANs, which Validate reports. A stray comma in a trunk list
    ("10,20,") is let through, as _parse_vlans reads it. The text is
    quoted shortened and on one line (see shown), so a huge or
    multi-line cell can't make a giant warning.
    """
    text = text.strip()
    if not text:
        return None
    parts = [p.strip() for p in text.split(",")]
    typed = [p for p in parts if p]
    bad = [p for p in typed if _cell_vlan(p) is None]
    quoted = shown(text, _QUOTE_MAX)
    ranges = (
        "; the cell takes single IDs or comma-separated IDs, not ranges"
        if any(_VLAN_RANGE.fullmatch(p) for p in bad)
        else ""
    )
    valid = f"a VLAN ID from {VLAN_MIN} to {VLAN_MAX}"
    if vlan_mode is VlanMode.ACCESS and not bad:
        if len(parts) == 1:
            return None
        if len(typed) > 1:
            return (
                f"VLAN(s) {quoted} is a list, but an access port takes one VLAN; "
                "set VLAN mode to Trunk for several"
            )
        return f"VLAN(s) {quoted} has a stray comma; an access port takes one VLAN ID"
    if not bad:
        return None
    if vlan_mode is VlanMode.ACCESS and len(parts) == 1:
        return f"VLAN(s) {quoted} isn't {valid}{ranges}"
    listed = ", ".join(shown(p, _PART_QUOTE_MAX) for p in bad[:_PARTS_LISTED])
    if len(bad) > _PARTS_LISTED:
        listed += f" and {len(bad) - _PARTS_LISTED} more"
    verb = "isn't" if len(bad) == 1 else "aren't"
    one = (
        "; and an access port takes one VLAN, so set VLAN mode to Trunk for several"
        if vlan_mode is VlanMode.ACCESS and len(typed) > 1
        else ""
    )
    return f"in VLAN(s) {quoted}, {listed} {verb} {valid}{ranges}{one}"


def _cell_vlan(text: str) -> int | None:
    """A VLAN ID typed in a cell, or None. Text of digits can still fail
    to convert (a digit-like character int() doesn't take, or more digits
    than it reads), so the conversion is checked, not trusted."""
    if not text.isdigit():
        return None
    try:
        vlan = int(text)
    except ValueError:
        return None
    return vlan if VLAN_MIN <= vlan <= VLAN_MAX else None


def _hint_label() -> QLabel:
    label = QLabel(
        "VLAN(s): a single ID for Access, or comma-separated IDs for Trunk (e.g. 10,20,30)"
    )
    mute(label)
    return label


class _ConfigsTab(QWidget):
    """Attached configuration files: import, view, rename, remove.

    Files are copied into the plan on import, so the plan stays
    self-contained — a saved plan or exported .netplan carries its
    configs with it and remains readable on another machine.
    """

    # Emitted with the selected ConfigFile when "Sync interfaces" is
    # clicked. This tab only has a Device reference, not the sibling
    # Interfaces tab, so the merge itself happens in
    # DevicePropertiesDialog, which owns both.
    sync_requested = pyqtSignal(object)
    # Emitted with the number of configs each time the table is rebuilt,
    # so the dialog's tab title can follow imports and removals (#205).
    count_changed = pyqtSignal(int)

    def __init__(self, device: Device, parent=None):
        super().__init__(parent)
        self.device = device
        # Work on copies, each config too: a rename here used to change the
        # plan's own ConfigFile at once, even on Cancel, outside undo and
        # the unsaved-changes tracking (#139). The dialog commits on OK.
        self._configs: list[ConfigFile] = [replace(c) for c in device.configs]

        layout = QVBoxLayout(self)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["File name", "Format", "Size"])
        required(self.table.horizontalHeader(), "table header").setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Every button acts on one config, so one row is selected at a time,
        # and selecting the current row again in code keeps it selected.
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        # Double-clicking a row opens the viewer rather than editing in place.
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.doubleClicked.connect(self._view_selected)
        layout.addWidget(self.table)

        buttons_row = QHBoxLayout()
        import_btn = QPushButton("Import config…")
        import_btn.clicked.connect(self._import_configs)
        view_btn = QPushButton("View")
        view_btn.clicked.connect(self._view_selected)
        rename_btn = QPushButton("Rename")
        rename_btn.clicked.connect(self._rename_selected)
        format_btn = QPushButton("Format…")
        format_btn.setToolTip(
            "Change the format this config is read as, when the guess made at "
            "import is wrong. It decides what Sync interfaces looks for."
        )
        format_btn.clicked.connect(self._change_format_of_selected)
        export_btn = QPushButton("Save a copy…")
        export_btn.clicked.connect(self._export_selected)
        remove_btn = QPushButton("Remove")
        remove_btn.clicked.connect(self._remove_selected)
        sync_btn = QPushButton("Sync interfaces from this…")
        sync_btn.setToolTip(
            "Read this config's interface names, IP addresses, and VLAN "
            "membership (Cisco and MikroTik) and apply them to the "
            "Interfaces tab. Matched by interface name; interfaces the "
            "config doesn't mention are left alone."
        )
        sync_btn.clicked.connect(self._sync_interfaces_from_selected)
        for btn in (
            import_btn, view_btn, rename_btn, format_btn, export_btn, remove_btn, sync_btn
        ):
            buttons_row.addWidget(btn)
        # Everything but Import acts on the selected row, so those buttons
        # are off while nothing is selected rather than doing nothing (#167).
        self._row_buttons = (
            view_btn, rename_btn, format_btn, export_btn, remove_btn, sync_btn
        )
        self.table.itemSelectionChanged.connect(self._update_row_buttons)
        buttons_row.addStretch()
        layout.addLayout(buttons_row)

        hint = QLabel(
            "Configs are stored inside the plan. Double-click a file to open it. "
            "Viewing is read-only — re-import to update a file."
        )
        mute(hint)
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self._refresh_table()

    # ------------------------------------------------------------ helpers
    def _refresh_table(self, select: int = -1) -> None:
        """Rebuild the row list from self._configs, then select row
        `select` if there is one: rebuilding clears the selection, and the
        row the user just renamed or imported is the one they act on next."""
        self.table.setRowCount(0)
        for cfg in self._configs:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(cfg.filename))
            self.table.setItem(row, 1, QTableWidgetItem(cfg.config_format.label))
            self.table.setItem(
                row, 2, QTableWidgetItem(f"{cfg.line_count} lines · {cfg.size_label}")
            )
        if 0 <= select < self.table.rowCount():
            self.table.selectRow(select)
        self._update_row_buttons()
        self.count_changed.emit(len(self._configs))

    def config_count(self) -> int:
        """How many configs the tab holds now, OK not yet pressed."""
        return len(self._configs)

    def _update_row_buttons(self) -> None:
        selected = self._selected_index() >= 0
        for btn in self._row_buttons:
            btn.setEnabled(selected)

    def _selected_index(self) -> int:
        """Row index of the current selection, or -1 when nothing is picked."""
        rows = {i.row() for i in self.table.selectedIndexes()}
        return min(rows) if rows else -1

    # ------------------------------------------------------------ actions
    def _import_configs(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Import configuration files",
            "",
            "Config files (*.cfg *.conf *.txt *.rsc *.boot);;All files (*)",
        )
        before = len(self._configs)
        notes: list[str] = []
        for path_str in paths:
            try:
                # Import via the controller helper so format detection and
                # tolerant decoding behave the same everywhere.
                from pathlib import Path

                from netplanner.app.controller import AppController

                config, note = AppController.read_config(Path(path_str))
                self._configs.append(config)
                if note:
                    notes.append(note)
            except (ConfigImportError, OSError) as exc:
                # read_config wraps OSError as ConfigImportError, logs it
                # where it was raised, and words it naming the file: shown
                # as written, with only the outcome logged here (#202: once
                # each, and "Could not read" said once). A bare OSError, from
                # a future caller reading the file directly, gets the file
                # and its strerror (the path escaped, so a line break in a
                # name can't split the log line) and is logged here.
                if isinstance(exc, OSError):
                    message = f"Could not read {path_text(path_str)}: {os_reason(exc)}"
                    logger.warning("Config import skipped for %s: %s",
                                   path_text(path_str), os_reason(exc))
                else:
                    message = str(exc)
                    logger.info("Config import skipped for %s", path_text(path_str))
                PlainMessageBox.warning(self, "Import failed", message)
        if notes:
            # Capped, so a batch of files can't make a box taller than the
            # screen; the log has a line for each (review, #202).
            shown_notes = notes[:_MAX_NOTES]
            if len(notes) > _MAX_NOTES:
                shown_notes.append(f"…and {len(notes) - _MAX_NOTES} more; the log lists them all.")
            PlainMessageBox.information(self, "Imported with changes",
                                        "\n\n".join(shown_notes))
        # Select the last file imported, or keep the current row if none was.
        self._refresh_table(
            len(self._configs) - 1 if len(self._configs) > before else self._selected_index()
        )

    def _view_selected(self) -> None:
        index = self._selected_index()
        if index < 0:
            return
        ConfigViewerDialog(self._configs[index], self.device.name, self).exec()

    def _rename_selected(self) -> None:
        index = self._selected_index()
        if index < 0:
            return
        current = self._configs[index]
        name, ok = QInputDialog.getText(
            self, "Rename config", "File name:", text=current.filename
        )
        if not ok:
            return
        if not name.strip():
            # Was ignored without a word, which read as a rename that
            # didn't take (#202).
            PlainMessageBox.warning(
                self, "Rename config",
                f"A config needs a file name; {shown(current.filename, _QUOTE_MAX)} "
                "keeps its name.",
            )
            return
        current.filename = name.strip()
        self._refresh_table(index)

    def _change_format_of_selected(self) -> None:
        """Override the detected format: detection is a guess, and Sync
        interfaces parses by format (#166)."""
        index = self._selected_index()
        if index < 0:
            return
        current = self._configs[index]
        formats = list(ConfigFormat)
        label, ok = QInputDialog.getItem(
            self, "Config format", f"Read {shown(current.filename, _QUOTE_MAX)} as:",
            [fmt.label for fmt in formats], formats.index(current.config_format), False,
        )
        if ok:
            current.config_format = next(fmt for fmt in formats if fmt.label == label)
            self._refresh_table(index)

    def _export_selected(self) -> None:
        """Write a stored config back out to disk."""
        index = self._selected_index()
        if index < 0:
            return
        cfg = self._configs[index]
        path, _ = QFileDialog.getSaveFileName(self, "Save config copy", cfg.filename)
        if path:
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(cfg.content)
            except OSError as exc:
                # The save dialog offers the stored filename, so the path
                # can carry it: shown escaped and cut short, and the
                # error's own text, which repeats the path, left out.
                shown_path = path_text(path)
                why = os_reason(exc)
                logger.error("Config export failed writing %s: %s\n%s",
                             shown_path, failure_summary(exc, why), failure_frames(exc))
                PlainMessageBox.warning(
                    self, "Save failed", f"Could not write {shown_path}:\n\n{why}"
                )

    def _remove_selected(self) -> None:
        index = self._selected_index()
        if index < 0:
            return
        cfg = self._configs[index]
        confirm = PlainMessageBox.question(
            self,
            "Remove config",
            f"Remove {shown(cfg.filename, _QUOTE_MAX)} from this device?\n\n"
            "The original file on disk is not affected.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm is QMessageBox.StandardButton.Yes:
            del self._configs[index]
            # The row that slid into its place, or the new last row.
            self._refresh_table(min(index, len(self._configs) - 1))

    def _sync_interfaces_from_selected(self) -> None:
        index = self._selected_index()
        if index < 0:
            return
        self.sync_requested.emit(self._configs[index])

    def result_configs(self) -> list[ConfigFile]:
        return list(self._configs)


# Backward-compatible alias: earlier code referred to this dialog as
# InterfacesDialog before it grew a General tab.
InterfacesDialog = DevicePropertiesDialog


class TextBoxDialog(QDialog):
    """Edit a canvas text annotation: content, size, weight, color, width.

    All fields commit together as one undo step, matching how the device
    properties dialog behaves.
    """

    # Named colors keep the picker simple and the palette consistent with
    # the rest of the diagram (same hues as the device/link styles).
    COLOR_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("Default", "#1a1a1a"),
        ("Muted gray", "#5f6368"),
        ("Blue", "#1a56db"),
        ("Green", "#137333"),
        ("Red", "#c5221f"),
        ("Purple", "#7627bb"),
        ("Orange", "#b06000"),
    ]

    def __init__(self, textbox: TextBox, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Text box")
        self.resize(460, 340)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.text_edit = QPlainTextEdit(textbox.text)
        self.text_edit.setPlaceholderText(
            "Label a region, note a caveat, mark a planned change…"
        )
        layout.addWidget(QLabel("Text:"))
        layout.addWidget(self.text_edit)

        self.size_spin = QSpinBox()
        self.size_spin.setRange(6, 48)
        self.size_spin.setValue(int(textbox.font_size))
        self.size_spin.setSuffix(" pt")
        form.addRow("Font size:", self.size_spin)

        self.bold_check = QCheckBox("Bold")
        self.bold_check.setChecked(textbox.bold)
        form.addRow("Weight:", self.bold_check)

        self.color_combo = QComboBox()
        for name, value in self.COLOR_CHOICES:
            self.color_combo.addItem(name, value)
        existing = [v for _, v in self.COLOR_CHOICES].index(
            textbox.color
        ) if textbox.color in [v for _, v in self.COLOR_CHOICES] else 0
        self.color_combo.setCurrentIndex(existing)
        form.addRow("Color:", self.color_combo)

        self.width_spin = QSpinBox()
        self.width_spin.setRange(60, 900)
        self.width_spin.setValue(int(textbox.width))
        self.width_spin.setSuffix(" px")
        self.width_spin.setToolTip("Text wraps at this width; height follows the content.")
        form.addRow("Wrap width:", self.width_spin)

        layout.addLayout(form)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def result_text(self) -> str:
        return self.text_edit.toPlainText()

    def result_font_size(self) -> float:
        return float(self.size_spin.value())

    def result_bold(self) -> bool:
        return self.bold_check.isChecked()

    def result_color(self) -> str:
        return self.color_combo.currentData()

    def result_width(self) -> float:
        return float(self.width_spin.value())


class LinkPropertiesDialog(QDialog):
    """Edit a cable: its label, media type, and bandwidth.

    The label is the headline field — it's what shows on the diagram —
    so it takes focus when the dialog opens.
    """

    # Order shown in the media dropdown; matches the palette's order.
    LINK_TYPE_CHOICES: ClassVar[list[LinkType]] = [
        LinkType.ETHERNET,
        LinkType.FIBER,
        LinkType.WIRELESS,
        LinkType.SERIAL,
        LinkType.WAN,
    ]

    def __init__(
        self,
        link: Link,
        endpoints: str = "",
        derived_speed_mbps: float | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Link properties")
        self.resize(420, 260)

        layout = QVBoxLayout(self)

        if endpoints:
            header = plain(QLabel(endpoints))
            # Bold in the theme's own text color: a fixed #444 vanished
            # against the dark theme's window.
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            layout.addWidget(header)

        form = QFormLayout()

        self.label_edit = QLineEdit(link.label)
        self.label_edit.setPlaceholderText("e.g. Core uplink, MPLS circuit 4471")
        form.addRow("Label:", self.label_edit)

        self.type_combo = QComboBox()
        for choice in self.LINK_TYPE_CHOICES:
            # Media names live on the style table, not the enum, so the
            # dropdown reads the same as the palette does.
            self.type_combo.addItem(link_style_for(choice).label, choice)
        if link.link_type in self.LINK_TYPE_CHOICES:
            self.type_combo.setCurrentIndex(self.LINK_TYPE_CHOICES.index(link.link_type))
        form.addRow("Media:", self.type_combo)

        # The cable run: what it is and how long. Both optional, and
        # checked against the modules at either end by validation.
        self.cable_combo = QComboBox()
        self.cable_combo.addItem("Not stated", None)
        for media in optics.load_media():
            self.cable_combo.addItem(media.label, media.key)
        self.cable_combo.setCurrentIndex(max(0, self.cable_combo.findData(link.cable)))
        self.cable_combo.setToolTip(
            "The cable type. Checked against the optics at both ends: their "
            "media, and their rated reach over this cable."
        )
        self.cable_combo.currentIndexChanged.connect(self._on_cable_changed)
        form.addRow("Cable:", self.cable_combo)

        self.length_spin = QDoubleSpinBox()
        self.length_spin.setDecimals(1)
        self.length_spin.setRange(0, 200_000)
        self.length_spin.setSuffix(" m")
        self.length_spin.setSpecialValueText("not set")  # 0, as for bandwidth
        self.length_spin.setValue(link.length_m or 0)
        form.addRow("Length:", self.length_spin)

        # Bandwidth is stored in Mbps but entered in whichever unit suits
        # the number: 500 Mbps and 100 Gbps are both natural to type, and
        # forcing one unit makes the other awkward.
        self.bandwidth_spin = _RateSpinBox()
        self.bandwidth_spin.setRange(0, MAX_SPEED_MBPS)
        # 0 doubles as "unset": a spinbox has no empty state, and a link
        # with no recorded bandwidth is normal rather than an error.
        self.bandwidth_spin.setSpecialValueText("not set")

        self.unit_combo = QComboBox()
        for name, factor in BANDWIDTH_UNITS:
            self.unit_combo.addItem(name, factor)
        # Default to whichever unit renders the stored value most
        # readably: 10000 Mbps reads better as 10 Gbps.
        default_unit = 1 if (link.bandwidth_mbps or 0) >= 1000 else 0
        self.unit_combo.setCurrentIndex(default_unit)
        self._apply_unit(default_unit, link.bandwidth_mbps)
        self.unit_combo.currentIndexChanged.connect(self._on_unit_changed)

        bandwidth_row = QHBoxLayout()
        bandwidth_row.addWidget(self.bandwidth_spin)
        bandwidth_row.addWidget(self.unit_combo)

        bandwidth_row.addStretch()
        form.addRow("Bandwidth:", bandwidth_row)

        # Auto-tracking: while ticked, the speed follows the slower of
        # the two interfaces and updates when either port's type
        # changes. The field is locked while it's ticked. Unticking it
        # unlocks the field and makes whatever figure it holds on OK the
        # link's own, so a measured or contracted rate is never
        # overwritten by a later port edit.
        self._derived = derived_speed_mbps
        derived_text = (
            "not available" if derived_speed_mbps is None else _format_mbps(derived_speed_mbps)
        )
        self.auto_check = QCheckBox(f"Track interface speeds (currently {derived_text})")
        self.auto_check.setToolTip(
            "Keep bandwidth equal to the slower of the two connected "
            "interfaces, updating automatically if either port's type changes."
        )
        # A tracking link with a port keeps its tick when the port's speed
        # isn't known yet: OK after editing only the label must not turn
        # tracking off, or the speed isn't filled in once the port gets a
        # type (#197). The box stays enabled so the user can still untick
        # it and type a figure; while it's ticked with no speed, the field
        # reads "not set" and OK saves none, as the model's recompute
        # would. A link with a figure of its own opens unticked instead, so
        # OK keeps the figure rather than saving it as tracking for the next
        # recompute to wipe. A link with no port has nothing to track.
        has_speed = derived_speed_mbps is not None
        keeps_tracking = (
            bool(link.bandwidth_auto)
            and bool(link.a_interface_id or link.b_interface_id)
            and not link.bandwidth_mbps
        )
        self.auto_check.setEnabled(has_speed or keeps_tracking)
        self.auto_check.setChecked(bool(link.bandwidth_auto) and (has_speed or keeps_tracking))
        self.auto_check.toggled.connect(self._on_auto_toggled)
        form.addRow("", self.auto_check)

        self._on_auto_toggled(self.auto_check.isChecked())
        # OK keeps the stored figure exactly, whatever the field can show
        # of it, until the user edits the field or ticks the box (#182).
        # Changes the dialog makes itself (a unit switch, a re-tick) run
        # with _setting_field up, and don't count as edits.
        self._stored = link.bandwidth_mbps
        self._keeps_stored = not self.auto_check.isChecked()
        self.bandwidth_spin.valueChanged.connect(self._on_field_edited)

        layout.addLayout(form)

        hint = QLabel("The label is drawn on the cable, on the canvas and in exports.")
        mute(hint)
        hint.setWordWrap(True)
        layout.addWidget(hint)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self.label_edit.setFocus()

    def result_label(self) -> str:
        return self.label_edit.text().strip()

    def result_link_type(self) -> LinkType:
        return self.type_combo.currentData()

    def result_cable(self) -> str | None:
        return self.cable_combo.currentData()

    def result_length_m(self) -> float | None:
        return self.length_spin.value() or None

    def _on_cable_changed(self, _index: int) -> None:
        """Draw a wired link in the style of the cable just chosen.

        Only between Ethernet and Fiber: a WAN, serial or wireless link
        says what the circuit is, and keeps saying it.
        """
        media = optics.find_media(self.result_cable())
        if media is not None and self.result_link_type() in (LinkType.ETHERNET, LinkType.FIBER):
            self.type_combo.setCurrentIndex(self.LINK_TYPE_CHOICES.index(media.link_type))

    # ------------------------------------------------------------ bandwidth
    def _apply_unit(self, index: int, mbps: float | None) -> None:
        """Configure the spinbox for a unit and show `mbps` in it."""
        _, factor = BANDWIDTH_UNITS[index]
        # Remember the unit the displayed number is currently in. On a
        # unit change the combo has already moved, so converting with
        # currentData() would use the new factor against the old number
        # and silently divide the value by 1000.
        self._display_factor = factor
        self._setting_field = True
        self.bandwidth_spin.setSuffix(f" {BANDWIDTH_UNITS[index][0]}")
        self.bandwidth_spin.setRange(0, MAX_SPEED_MBPS / factor)
        # Rates are kept to the kilobit (normalize_mbps): three decimals
        # in Mbps hold a T1's 1.544, and six in Gbps hold any such figure
        # (1.544 Mbps is 0.001544 Gbps). Fewer would round the value
        # itself, not just how it reads.
        self.bandwidth_spin.setDecimals(SPEED_DECIMALS if factor == 1 else SPEED_DECIMALS + 3)
        self.bandwidth_spin.setValue((mbps or 0) / factor)
        self._setting_field = False

    def _on_field_edited(self, _value: float) -> None:
        """A figure the user sets is the one OK stores (#182)."""
        if not self._setting_field:
            self._keeps_stored = False

    def _on_unit_changed(self, index: int) -> None:
        """Switch units, preserving the value rather than the number."""
        current = normalize_mbps(self.bandwidth_spin.value() * self._display_factor)
        self._apply_unit(index, current)

    def _current_mbps(self) -> float | None:
        """The field's value in Mbps, whatever unit it's displayed in."""
        return normalize_mbps(self.bandwidth_spin.value() * self._display_factor)

    def _set_mbps(self, mbps: float) -> None:
        """Set the field from a Mbps figure, picking a readable unit."""
        index = 1 if mbps >= 1000 else 0
        self.unit_combo.setCurrentIndex(index)
        self._apply_unit(index, mbps)
        self._keeps_stored = False  # a figure set on purpose is the one OK stores

    def _on_auto_toggled(self, checked: bool) -> None:
        """Lock the field to the derived rate while tracking is on."""
        self.bandwidth_spin.setReadOnly(checked)
        self.bandwidth_spin.setEnabled(not checked)
        self.unit_combo.setEnabled(not checked)
        if checked:
            self._keeps_stored = False  # the field no longer shows the stored figure
            self._set_mbps(self._derived or 0)  # 0 shows "not set"

    def result_bandwidth_auto(self) -> bool:
        return self.auto_check.isChecked()

    def result_bandwidth(self) -> float | None:
        if self.auto_check.isChecked():
            return self._derived  # as the model's recompute would store it
        if self._keeps_stored:
            return self._stored  # untouched: kept exactly (#182)
        return self._current_mbps()  # 0 means "not set"


class SiteDialog(QDialog):
    """Edit a site box: its name, notes, and color."""

    # Same hues as the text box palette, so annotations and sites read
    # as one visual family.
    COLOR_CHOICES: ClassVar[list[tuple[str, str]]] = [
        ("Blue", "#1a73e8"),
        ("Green", "#137333"),
        ("Purple", "#7627bb"),
        ("Orange", "#b06000"),
        ("Red", "#c5221f"),
        ("Teal", "#00838f"),
        ("Gray", "#5f6368"),
    ]

    def __init__(self, site: Site, contained: int = 0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Site")
        self.resize(460, 340)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit(site.name)
        self.name_edit.setPlaceholderText("e.g. IDF 1, HQ Server Room, Rack 12")
        form.addRow("Name:", self.name_edit)

        self.color_combo = QComboBox()
        for name, value in self.COLOR_CHOICES:
            self.color_combo.addItem(name, value)
        values = [v for _, v in self.COLOR_CHOICES]
        self.color_combo.setCurrentIndex(values.index(site.color) if site.color in values else 0)
        form.addRow("Color:", self.color_combo)

        layout.addLayout(form)

        layout.addWidget(QLabel("Notes:"))
        self.notes_edit = QPlainTextEdit(site.notes)
        self.notes_edit.setPlaceholderText(
            "Address, rack numbers, access instructions, contacts…"
        )
        layout.addWidget(self.notes_edit)

        # Membership is positional, so tell the user what the box
        # currently covers rather than making them count devices.
        summary = QLabel(
            f"{contained} device(s) currently sit inside this site's box. "
            "Membership follows position — drag equipment in or out to change it."
        )
        summary.setWordWrap(True)
        mute(summary)
        layout.addWidget(summary)

        box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

        self.name_edit.setFocus()

    def result_name(self) -> str:
        return self.name_edit.text().strip()

    def result_notes(self) -> str:
        return self.notes_edit.toPlainText()

    def result_color(self) -> str:
        return self.color_combo.currentData()
