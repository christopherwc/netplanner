"""Dockable side panels (properties editor, etc.)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDockWidget, QLabel, QVBoxLayout, QWidget

from netplanner.app.controller import AppController

# Until the docked inspector exists (#75), the panel says where editing
# lives instead of inviting a selection that does nothing.
PLACEHOLDER_TEXT = (
    "To edit a device, right-click it and choose Edit properties…\n\n"
    "Double-click a device to rename it, or a cable to edit it."
)


class PropertiesPanel(QDockWidget):
    """Placeholder properties panel; wire selection -> fields here."""

    def __init__(self, controller: AppController, parent=None):
        super().__init__("Properties", parent)
        self.controller = controller
        body = QWidget()
        layout = QVBoxLayout(body)
        hint = QLabel(PLACEHOLDER_TEXT)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        self.setWidget(body)

    @staticmethod
    def preferred_area() -> Qt.DockWidgetArea:
        return Qt.DockWidgetArea.RightDockWidgetArea
