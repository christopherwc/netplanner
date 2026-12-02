"""Dockable side panels (properties editor, etc.)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDockWidget, QLabel, QVBoxLayout, QWidget

from netplanner.app.controller import AppController
from netplanner.gui.canvas import EDIT_PROPERTIES_LABEL

# Selection doesn't fill this panel yet (a docked inspector is planned
# under the GUI rehaul, #75), so it says where editing lives instead of
# inviting a selection that does nothing.
PLACEHOLDER_TEXT = (
    f"To edit a device, right-click it and choose {EDIT_PROPERTIES_LABEL}\n\n"
    "To edit a cable, site or text box, right-click or double-click it."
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
