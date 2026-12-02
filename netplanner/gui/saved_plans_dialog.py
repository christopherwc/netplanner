"""File → Open saved plan…: pick a plan stored in the local database.

The dialog only lists and picks. The main window builds the rows (it
owns how a name from an imported file is shown) and does the opening.
"""

from __future__ import annotations

from typing import NamedTuple

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from netplanner.gui.qtutil import required


class SavedPlanEntry(NamedTuple):
    """One row: the plan's id, its label, and its tooltip, ready to show."""

    plan_id: str
    label: str
    tooltip: str


class SavedPlansDialog(QDialog):
    """A list of stored plans; Open (or a double click) opens the one picked."""

    def __init__(self, entries: list[SavedPlanEntry], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Open saved plan")
        self.resize(460, 340)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Plans saved in your local plan database:"))

        self.list = QListWidget()
        # A list item's text is never read as markup or a mnemonic, so
        # the label shows exactly as built.
        for entry in entries:
            item = QListWidgetItem(entry.label)
            item.setData(Qt.ItemDataRole.UserRole, entry.plan_id)
            item.setToolTip(entry.tooltip)
            self.list.addItem(item)
        layout.addWidget(self.list)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.list.itemSelectionChanged.connect(self._update_open_button)
        self.list.itemDoubleClicked.connect(self.accept)
        if entries:
            self.list.setCurrentRow(0)
        self._update_open_button()

    def _open_button(self):
        return required(
            self.buttons.button(QDialogButtonBox.StandardButton.Open), "Open button")

    def _update_open_button(self) -> None:
        self._open_button().setEnabled(bool(self.list.selectedItems()))

    def selected_plan_id(self) -> str | None:
        """The id of the plan picked, or None with nothing selected."""
        selected = self.list.selectedItems()
        if not selected:
            return None
        return selected[0].data(Qt.ItemDataRole.UserRole)
