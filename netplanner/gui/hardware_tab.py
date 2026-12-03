"""The Hardware tab of a server's properties, and the part picker behind it.

A server template says how many sockets, DIMM slots and drive bays its
chassis has and which named slots (PCIe, OCP, RAID, boot) it offers; the
tab lists what is fitted and adds parts from the template's options. Like
every other tab it edits a working copy, committed with OK as one undo
step.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from netplanner.domain.catalog.hardware import (
    CAPACITY_KINDS,
    Part,
    ServerHardware,
    capacity_left,
    capacity_room,
    fits_chassis,
    free_hw_slots,
    unplaced_drives,
)
from netplanner.domain.entities import (
    COMPONENT_KINDS,
    Component,
    hardware_summary,
    sized_model,
)
from netplanner.gui.qtutil import mute, plain, required

_COLUMNS = ["Kind", "Slot", "Model", "Qty", "Detail"]
_PART_ROLE = Qt.ItemDataRole.UserRole
KIND_LABELS = {
    "cpu": "Processor", "memory": "Memory", "drive": "Drive", "controller": "RAID / HBA",
    "boot": "Boot device", "nic": "Network card", "gpu": "GPU", "psu": "Power supply",
}


class HardwareTab(QWidget):
    """Fitted parts: one row per kind of part, quantity in its own column."""

    def __init__(self, components: list[Component], parent=None):
        super().__init__(parent)
        self._components: list[Component] = []
        self._hardware: ServerHardware | None = None
        layout = QVBoxLayout(self)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        required(self.table.horizontalHeader(), "table header").setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        layout.addWidget(self.table)

        self.totals = plain(mute(QLabel("")))
        self.totals.setWordWrap(True)
        layout.addWidget(self.totals)

        buttons = QHBoxLayout()
        self.add_btn = QPushButton("Add component…")
        self.remove_btn = QPushButton("Remove selected")
        buttons.addWidget(self.add_btn)
        buttons.addWidget(self.remove_btn)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.load(components)

    # ---------------------------------------------------------------- state
    def set_hardware(self, hardware: ServerHardware | None) -> None:
        """The chassis the totals are measured against (None: not a template)."""
        self._hardware = hardware
        self._refresh_totals()

    def load(self, components: list[Component]) -> None:
        self._components = list(components)
        self.table.setRowCount(0)
        for c in self._components:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [
                KIND_LABELS.get(c.kind, c.kind), c.slot,
                sized_model(c.kind, c.model, c.capacity_gb), str(c.quantity), c.detail,
            ]
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self._refresh_totals()

    def components(self) -> list[Component]:
        return list(self._components)

    def add(self, component: Component) -> None:
        self.load([*self._components, component])

    def selected(self) -> list[Component]:
        """The components in the selected rows, left in place."""
        rows = {i.row() for i in self.table.selectedIndexes()}
        return [c for r, c in enumerate(self._components) if r in rows]

    def take_selected(self) -> list[Component]:
        """Remove the selected rows and return the components they held."""
        rows = {i.row() for i in self.table.selectedIndexes()}
        taken = [c for r, c in enumerate(self._components) if r in rows]
        self.load([c for r, c in enumerate(self._components) if r not in rows])
        return taken

    def _refresh_totals(self) -> None:
        text = hardware_summary(self._components) or "Nothing fitted yet."
        if self._hardware is not None:
            left = capacity_left(self._hardware, self._components)
            hw = self._hardware
            usage = [f"sockets {hw.cpu - left['cpu']}/{hw.cpu}",
                     f"DIMM slots {hw.dimm - left['dimm']}/{hw.dimm}"]
            usage += [f"{hw.bay_label(form)} bays {n - left[f'bay:{form}']}/{n}"
                      for form, n in hw.bays]
            if hw.psu:
                usage.append(f"PSUs {hw.psu - left['psu']}/{hw.psu}")
            if unplaced := unplaced_drives(hw, self._components):
                usage.append(f"{unplaced} drive{'s' if unplaced != 1 else ''} in no bay")
            text += "\nUsed: " + ", ".join(usage)
        self.totals.setText(text)


class ComponentPickerDialog(QDialog):
    """Pick a part this server takes, and how many / which slot."""

    def __init__(
        self, parts: list[Part], hardware: ServerHardware, fitted: list[Component], parent=None
    ):
        super().__init__(parent)
        self.setWindowTitle("Add a component")
        self.resize(640, 460)
        self._hardware, self._fitted = hardware, fitted
        parts = [p for p in parts if fits_chassis(hardware, p)]
        layout = QVBoxLayout(self)

        self.kind = QComboBox()
        self.kind.addItem("All kinds", None)
        for kind in COMPONENT_KINDS:
            if any(p.kind == kind for p in parts):
                self.kind.addItem(KIND_LABELS[kind], kind)
        self.kind.currentIndexChanged.connect(self._apply_filter)
        layout.addWidget(self.kind)

        self.parts = QListWidget()
        for part in parts:
            item = QListWidgetItem(f"{KIND_LABELS[part.kind]}: {part.label}")
            item.setData(_PART_ROLE, part)
            self.parts.addItem(item)
        self.parts.currentItemChanged.connect(self._on_current_changed)
        layout.addWidget(self.parts, 1)

        form = QFormLayout()
        self.quantity = QSpinBox()
        self.slot = QComboBox()
        form.addRow("Quantity:", self.quantity)
        form.addRow("Slot:", self.slot)
        layout.addLayout(form)
        self.room = mute(QLabel(""))
        layout.addWidget(self.room)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._ok_button().setEnabled(False)
        layout.addWidget(self.buttons)

    def _ok_button(self):
        return required(self.buttons.button(QDialogButtonBox.StandardButton.Ok), "OK button")

    def _apply_filter(self, *_args) -> None:
        kind = self.kind.currentData()
        for i in range(self.parts.count()):
            item = required(self.parts.item(i), "part item")
            item.setHidden(kind is not None and item.data(_PART_ROLE).kind != kind)

    def _on_current_changed(self, current, _previous) -> None:
        part: Part | None = current.data(_PART_ROLE) if current is not None else None
        self.slot.clear()
        self.quantity.setRange(0, 0)
        if part is None:
            self.room.setText("")
            self._ok_button().setEnabled(False)
            return
        if part.kind in CAPACITY_KINDS:
            room = capacity_room(self._hardware, self._fitted, part)
            self.quantity.setRange(min(1, room), room)
            # Sockets are filled as a set; everything else starts at one.
            self.quantity.setValue(room if part.kind == "cpu" else min(1, room))
            self.room.setText(f"{room} free" if room else "No room left for this part.")
            ok = room > 0
        else:
            slots = free_hw_slots(self._hardware, self._fitted, part.slot_kinds)
            self.quantity.setRange(1, 1)
            self.slot.addItems(slots)
            self.room.setText("" if slots else "No free slot for this part.")
            ok = bool(slots)
        self.slot.setEnabled(part.kind not in CAPACITY_KINDS)
        self._ok_button().setEnabled(ok)

    def selection(self) -> tuple[Part, int, str] | None:
        item = self.parts.currentItem()
        if item is None:
            return None
        part: Part = item.data(_PART_ROLE)
        slot = self.slot.currentText() if part.kind not in CAPACITY_KINDS else ""
        return part, self.quantity.value(), slot
