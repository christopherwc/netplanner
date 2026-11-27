"""Plan → Subnets…: the plan's IP subnets, as a small editable table.

Subnets carry no device or port: they are the address plan Validate
checks for overlaps. Each row keeps the id (and any VLAN tie) of the
subnet it was opened with, so editing a CIDR or name changes that subnet
rather than replacing it.
"""

from __future__ import annotations

from ipaddress import IPv4Network

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from netplanner.domain.entities import Subnet
from netplanner.gui.qtutil import PlainMessageBox, mute, required

COL_CIDR = 0
COL_NAME = 1


class SubnetsDialog(QDialog):
    """Add, edit and remove the plan's subnets; OK applies them as one edit."""

    def __init__(self, subnets: list[Subnet], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Subnets")
        self.resize(460, 340)
        self._originals = {s.id: s for s in subnets}
        layout = QVBoxLayout(self)
        layout.addWidget(mute(QLabel(
            "The plan's address space. Plan → Validate flags subnets that overlap."
        )))

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Network (CIDR)", "Name"])
        header = required(self.table.horizontalHeader(), "subnet table header")
        header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        for subnet in subnets:
            self._append_row(subnet.cidr, subnet.name, subnet.id)

        buttons_row = QHBoxLayout()
        self.add_btn = QPushButton("Add subnet")
        self.add_btn.clicked.connect(self._add_blank)
        self.remove_btn = QPushButton("Remove selected")
        self.remove_btn.clicked.connect(self._remove_selected)
        buttons_row.addWidget(self.add_btn)
        buttons_row.addWidget(self.remove_btn)
        buttons_row.addStretch()
        layout.addLayout(buttons_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _append_row(self, cidr: str, name: str, subnet_id: str | None) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        cidr_item = QTableWidgetItem(cidr)
        cidr_item.setData(Qt.ItemDataRole.UserRole, subnet_id)
        cidr_item.setToolTip("A network address and prefix, e.g. 10.0.1.0/24")
        self.table.setItem(row, COL_CIDR, cidr_item)
        self.table.setItem(row, COL_NAME, QTableWidgetItem(name))

    def _add_blank(self) -> None:
        self._append_row("", "", None)
        self.table.setCurrentCell(self.table.rowCount() - 1, COL_CIDR)

    def _remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)

    def _rows(self) -> list[tuple[str, str, str | None]]:
        rows = []
        for row in range(self.table.rowCount()):
            cidr_item = required(self.table.item(row, COL_CIDR), "CIDR cell")
            name_item = required(self.table.item(row, COL_NAME), "name cell")
            rows.append((cidr_item.text().strip(), name_item.text().strip(),
                         cidr_item.data(Qt.ItemDataRole.UserRole)))
        return rows

    def problems(self) -> list[str]:
        """Rows OK would refuse: a CIDR that isn't a network address.

        A blank row is dropped rather than refused, so Add followed by OK
        doesn't trap the user. Host bits must be clear ("10.0.1.0/24", not
        "10.0.1.1/24"), as Validate parses them strictly.
        """
        found = []
        for number, (cidr, _name, _id) in enumerate(self._rows(), start=1):
            if not cidr:
                continue
            try:
                IPv4Network(cidr)
            except ValueError as exc:
                found.append(f"Row {number}: {cidr!r} is not a network address ({exc})")
        return found

    def accept(self) -> None:
        problems = self.problems()
        if problems:
            PlainMessageBox.warning(self, "Subnets", "\n".join(problems))
            return
        super().accept()

    def result_subnets(self) -> list[Subnet]:
        """The table as subnets, keeping each original's id and VLAN."""
        result = []
        for cidr, name, subnet_id in self._rows():
            if not cidr:
                continue
            original = self._originals.get(subnet_id) if subnet_id else None
            if original is not None:
                result.append(Subnet(cidr=cidr, name=name, vlan_id=original.vlan_id,
                                     id=original.id))
            else:
                result.append(Subnet(cidr=cidr, name=name))
        return result
