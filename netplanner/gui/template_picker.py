"""Pick a vendor model from the equipment template catalog.

Used two ways: from the palette, to place a new device already filled
in, and from a device's properties, to give an existing device a
model's ports. The second is limited to the device's own type, since
the type decides a device's colors and auto-name and is not something
the properties dialog changes.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from netplanner.domain.catalog import DeviceTemplate, ModuleTemplate, find_template, load_catalog
from netplanner.domain.entities import DeviceType
from netplanner.gui.qtutil import mute, required

ALL_MANUFACTURERS = "All manufacturers"
_KEY_ROLE = Qt.ItemDataRole.UserRole


def _port_summary(template: DeviceTemplate) -> str:
    """'52 ports + console' — the count a person scans the list by."""
    network = sum(1 for p in template.ports if p.role != "console")
    consoles = len(template.ports) - network
    text = f"{network} port{'s' if network != 1 else ''}"
    return text + (" + console" if consoles else "")


class TemplatePickerDialog(QDialog):
    def __init__(self, device_type: DeviceType | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose an equipment template")
        self.resize(820, 520)
        self._templates = [
            t for t in load_catalog() if device_type is None or t.device_type is device_type
        ]

        layout = QVBoxLayout(self)
        if device_type is not None:
            layout.addWidget(
                mute(QLabel(f"Showing {device_type.label} templates, to match this device."))
            )

        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search model, family or spec (e.g. 48P, SFP+, PoE)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        filters.addWidget(self.search, 1)
        self.manufacturer = QComboBox()
        self.manufacturer.addItem(ALL_MANUFACTURERS)
        for name in dict.fromkeys(t.manufacturer for t in self._templates):
            self.manufacturer.addItem(name)
        self.manufacturer.currentTextChanged.connect(self._apply_filter)
        filters.addWidget(self.manufacturer)
        layout.addLayout(filters)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Model", "Type", "Ports", "Spec"])
        self.tree.setColumnWidth(0, 260)
        self.tree.setColumnWidth(1, 90)
        self.tree.setColumnWidth(2, 120)
        self.tree.currentItemChanged.connect(self._on_current_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_clicked)
        layout.addWidget(self.tree, 1)
        self._populate()

        self.source = mute(QLabel(""))
        self.source.setWordWrap(True)
        self.source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.source)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._ok_button().setEnabled(False)
        layout.addWidget(self.buttons)
        self.search.setFocus()

    def _ok_button(self):
        return required(self.buttons.button(QDialogButtonBox.StandardButton.Ok), "OK button")

    def _populate(self) -> None:
        vendors: dict[str, QTreeWidgetItem] = {}
        families: dict[tuple[str, str], QTreeWidgetItem] = {}
        for t in self._templates:
            if t.manufacturer not in vendors:
                vendors[t.manufacturer] = QTreeWidgetItem(self.tree, [t.manufacturer])
            family_key = (t.manufacturer, t.family)
            if family_key not in families:
                families[family_key] = QTreeWidgetItem(vendors[t.manufacturer], [t.family])
            item = QTreeWidgetItem(
                families[family_key],
                [t.model, t.device_type.label, _port_summary(t), t.summary],
            )
            item.setData(0, _KEY_ROLE, t.key)
            item.setToolTip(3, t.summary)
        self.tree.expandToDepth(0)

    def _apply_filter(self, *_args) -> None:
        """Hide models that don't match, and any family or vendor left empty."""
        words = self.search.text().lower().split()
        vendor_filter = self.manufacturer.currentText()
        searching = bool(words)
        root = required(self.tree.invisibleRootItem(), "tree root")
        for v in range(root.childCount()):
            vendor = required(root.child(v), "vendor item")
            vendor_shown = vendor_filter in (ALL_MANUFACTURERS, vendor.text(0))
            vendor_any = False
            for f in range(vendor.childCount()):
                family = required(vendor.child(f), "family item")
                family_any = False
                for m in range(family.childCount()):
                    model = required(family.child(m), "model item")
                    haystack = " ".join(
                        [vendor.text(0), family.text(0)] + [model.text(c) for c in range(4)]
                    ).lower()
                    shown = vendor_shown and all(w in haystack for w in words)
                    model.setHidden(not shown)
                    family_any = family_any or shown
                family.setHidden(not family_any)
                # While searching, open every family that has a hit.
                family.setExpanded(searching and family_any)
                vendor_any = vendor_any or family_any
            vendor.setHidden(not vendor_any)

    def _on_current_changed(self, current: QTreeWidgetItem | None, _previous) -> None:
        template = self._template_of(current)
        self._ok_button().setEnabled(template is not None)
        self.source.setText(
            f"{template.label}: transcribed from {template.source} (checked {template.checked})"
            if template is not None
            else ""
        )

    def _on_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        if self._template_of(item) is not None:
            self.accept()

    @staticmethod
    def _template_of(item: QTreeWidgetItem | None) -> DeviceTemplate | None:
        key = item.data(0, _KEY_ROLE) if item is not None else None
        return find_template(key) if key else None

    def selected_template(self) -> DeviceTemplate | None:
        return self._template_of(self.tree.currentItem())


class ModulePickerDialog(QDialog):
    """Pick a module and a free slot of the kind it goes in.

    `slots` maps a slot kind ("module", "supervisor", "linecard", ...) to
    the host's free slots of that kind; the slot list follows the module
    picked, so a line card is never offered a supervisor slot.
    """

    def __init__(
        self, modules: list[ModuleTemplate], slots: dict[str, list[str]], parent=None
    ):
        super().__init__(parent)
        self.setWindowTitle("Add a module")
        self.resize(560, 380)
        self._slots = slots
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.slot = QComboBox()
        form.addRow("Slot:", self.slot)
        layout.addLayout(form)

        self.modules = QListWidget()
        for module in modules:
            item = QListWidgetItem(f"{module.model}  —  {module.summary}")
            item.setData(_KEY_ROLE, module)
            self.modules.addItem(item)
        self.modules.currentItemChanged.connect(self._on_current_changed)
        self.modules.itemDoubleClicked.connect(lambda _item: self.accept())
        layout.addWidget(self.modules, 1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._ok_button().setEnabled(False)
        layout.addWidget(self.buttons)

    def _ok_button(self):
        return required(self.buttons.button(QDialogButtonBox.StandardButton.Ok), "OK button")

    def _on_current_changed(self, current, _previous) -> None:
        self._ok_button().setEnabled(current is not None)
        self.slot.clear()
        if current is not None:
            self.slot.addItems(self._slots.get(current.data(_KEY_ROLE).kind, []))

    def selection(self) -> tuple[ModuleTemplate, str] | None:
        item = self.modules.currentItem()
        if item is None:
            return None
        return item.data(_KEY_ROLE), self.slot.currentText()


class NodePickerDialog(QDialog):
    """Pick a compute node model and the enclosure bay it goes in."""

    def __init__(self, nodes: list[DeviceTemplate], bays: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add a compute node")
        self.resize(560, 380)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.bay = QComboBox()
        self.bay.addItems(bays)
        form.addRow("Bay:", self.bay)
        layout.addLayout(form)

        self.nodes = QListWidget()
        for node in nodes:
            item = QListWidgetItem(f"{node.model}  —  {node.summary}")
            item.setData(_KEY_ROLE, node)
            self.nodes.addItem(item)
        self.nodes.currentItemChanged.connect(self._on_current_changed)
        self.nodes.itemDoubleClicked.connect(lambda _item: self.accept())
        layout.addWidget(self.nodes, 1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self._ok_button().setEnabled(False)
        layout.addWidget(self.buttons)

    def _ok_button(self):
        return required(self.buttons.button(QDialogButtonBox.StandardButton.Ok), "OK button")

    def _on_current_changed(self, current, _previous) -> None:
        self._ok_button().setEnabled(current is not None)

    def selection(self) -> tuple[DeviceTemplate, str] | None:
        item = self.nodes.currentItem()
        if item is None:
            return None
        return item.data(_KEY_ROLE), self.bay.currentText()
