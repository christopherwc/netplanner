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
from netplanner.persistence.checks import escaped, shown

# How much of a typed network, and of the parser's reason, a refusal quotes.
_CIDR_QUOTE_MAX = 40
_CIDR_REASON_MAX = 120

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
        # Enter while typing in a cell means OK, not "add another row".
        for button in (self.add_btn, self.remove_btn):
            button.setAutoDefault(False)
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
        row = self.table.rowCount() - 1
        self.table.setCurrentCell(row, COL_CIDR)
        self.table.setFocus()
        self.table.editItem(self.table.item(row, COL_CIDR))  # type straight away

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
        """Rows OK would refuse, each named by its row number.

        A row with nothing in it is dropped rather than refused, so Add
        followed by OK doesn't trap the user; a name without a network is
        refused, so clearing a CIDR never deletes a subnet unseen. A
        network needs an explicit prefix ("10.0.1.0/24": a bare address
        would silently be a /32) and clear host bits ("10.0.1.1/24" is
        refused), as Validate parses it strictly.
        """
        found = []
        for number, (cidr, name, _id) in enumerate(self._rows(), start=1):
            if not cidr and not name:
                continue
            problem = _cidr_problem(cidr)
            if problem:
                found.append(f"Row {number}: {problem}; fix the row or remove it")
        return found

    def accept(self) -> None:
        problems = self.problems()
        if problems:
            PlainMessageBox.warning(self, "Subnets", "\n".join(problems))
            return
        super().accept()

    def result_subnets(self) -> list[Subnet]:
        """The table as subnets, keeping each original's id and VLAN.

        A network is stored in its canonical form ("10.0.1.0/24"); a row
        left as it was opened keeps its subnet exactly, so OK with nothing
        changed changes nothing.
        """
        result = []
        for cidr, name, subnet_id in self._rows():
            if not cidr and not name:
                continue
            original = self._originals.get(subnet_id) if subnet_id else None
            if original is not None and (cidr, name) == (original.cidr.strip(),
                                                         original.name.strip()):
                result.append(original)
                continue
            canonical = str(IPv4Network(cidr))
            if original is not None:
                result.append(Subnet(cidr=canonical, name=name, vlan_id=original.vlan_id,
                                     id=original.id))
            else:
                result.append(Subnet(cidr=canonical, name=name))
        return result


def _cidr_problem(cidr: str) -> str:
    """Why `cidr` isn't a network the plan can hold, or "" if it is."""
    if not cidr:
        return "a subnet needs a network, such as 10.0.1.0/24"
    # Quoted on one line and cut short: a subnet loaded from a file can
    # hold any text, and the error's own text quotes it again.
    if "/" not in cidr:
        # The example repeats the text with /24 added, so it is offered
        # only when the text shows whole, with nothing cut or escaped:
        # anything else wouldn't be a network to type.
        plain = len(cidr) <= _CIDR_QUOTE_MAX and escaped(cidr, _CIDR_QUOTE_MAX) == cidr
        example = f"such as {cidr}/24" if plain else "such as /24"
        return f"{shown(cidr, _CIDR_QUOTE_MAX)} needs a prefix length, {example}"
    try:
        IPv4Network(cidr)
    except ValueError as exc:
        return (f"{shown(cidr, _CIDR_QUOTE_MAX)} is not a network address "
                f"({escaped(str(exc), _CIDR_REASON_MAX)})")
    return ""
