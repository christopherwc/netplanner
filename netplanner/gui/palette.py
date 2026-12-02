"""Equipment & connections palette (Packet Tracer style).

Two sections:
- Equipment: pick a device type, then click the canvas to place it.
- Connections: pick a media type, then click two devices to link them.

Buttons are checkable and mutually exclusive across both sections.
Esc (or the Select button) returns to normal selection mode.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPalette
from PyQt6.QtWidgets import (
    QButtonGroup,
    QDockWidget,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from netplanner.domain.entities import DeviceType, LinkType
from netplanner.export.styles import link_style_for, style_for
from netplanner.gui.qtutil import required, weak_call

PALETTE_DEVICE_TYPES = [
    DeviceType.ROUTER,
    DeviceType.SWITCH,
    DeviceType.FIREWALL,
    DeviceType.SERVER,
    DeviceType.ENCLOSURE,
    DeviceType.ACCESS_POINT,
    DeviceType.DISH_RADIO,
    DeviceType.AP_RADIO,
    DeviceType.WORKSTATION,
    DeviceType.OTHER,
]

PALETTE_SECURITY_TYPES = [
    DeviceType.ACCESS_CONTROL_PANEL,
    DeviceType.CARD_READER,
    DeviceType.KEYPAD,
    DeviceType.REX_SENSOR,
    DeviceType.DOOR_CONTACT,
    DeviceType.SECURITY_CAMERA,
    DeviceType.INTRUSION_ALARM_PANEL,
    DeviceType.FIRE_ALARM_PANEL,
]

# Sentinel for the annotation tool. Device and link tools are carried by
# their own enums; a text box is neither, so the palette emits this
# marker and the canvas compares against it by value.
TEXT_TOOL = "text_box"
TEMPLATE_BUTTON_TEXT = "⧉  From template…"
SITE_TOOL = "site"

PALETTE_LINK_TYPES = [
    LinkType.ETHERNET,
    LinkType.FIBER,
    LinkType.WIRELESS,
    LinkType.SERIAL,
    LinkType.WAN,
]


class EquipmentPalette(QDockWidget):
    # Emits DeviceType (place mode), LinkType (connect mode) or None (select)
    tool_changed = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__("Palette", parent)
        # Set first: a palette change during construction restyles these.
        self._link_buttons: list[tuple[QPushButton, str]] = []
        body = QWidget()
        layout = QVBoxLayout(body)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        self._select_btn = self._make_button("Select / Move", None, layout)
        self._select_btn.setChecked(True)

        layout.addWidget(_section_label("Equipment"))
        for dtype in PALETTE_DEVICE_TYPES:
            self._make_button(_device_label(dtype), dtype, layout)
        # Not a fixed tool: it opens the catalog, and the model chosen
        # there becomes the tool. Wired with weak_call for the same
        # reason as _make_button's buttons.
        self._template_btn = QPushButton(TEMPLATE_BUTTON_TEXT)
        self._template_btn.setCheckable(True)
        self._template_btn.setStyleSheet("text-align: left; padding: 6px;")
        self._template_btn.setToolTip(
            "Place a Cisco, Meraki or MikroTik model with its real ports, "
            "console and management ports already filled in."
        )
        self._template_btn.clicked.connect(weak_call(self, "_choose_template"))
        self._group.addButton(self._template_btn)
        layout.addWidget(self._template_btn)

        layout.addWidget(_section_label("Security & Life Safety"))
        for dtype in PALETTE_SECURITY_TYPES:
            self._make_button(_device_label(dtype), dtype, layout)

        layout.addWidget(_section_label("Connections"))
        for ltype in PALETTE_LINK_TYPES:
            lstyle = link_style_for(ltype)
            btn = self._make_button(f"— {lstyle.label}", ltype, layout)
            self._link_buttons.append((btn, lstyle.color))
        self._style_link_buttons()

        layout.addWidget(_section_label("Annotations"))
        text_btn = self._make_button("🗨  Text box", TEXT_TOOL, layout)
        text_btn.setToolTip(
            "Click the canvas to place a text label. Annotations are not part "
            "of the topology — they carry no ports and never affect validation."
        )

        site_btn = self._make_button("▭  Site", SITE_TOOL, layout)
        site_btn.setToolTip(
            "Click the canvas to place a location box. Sites sit behind "
            "everything else; drag the bottom-right corner to resize."
        )

        layout.addStretch()
        self.setWidget(_scrolling(body))

    def _make_button(self, text: str, tool, layout) -> QPushButton:
        btn = QPushButton(text)
        btn.setCheckable(True)
        btn.setStyleSheet("text-align: left; padding: 6px;")
        # weak_call, not a lambda closing over self: btn is a Qt child
        # of this dock widget (via layout -> body -> setWidget), so a
        # closure capturing self here would complete a reference cycle
        # back to it -- the same bug class fixed in MainWindow (see
        # qtutil.weak_call and issue #23), and this dock lives for the
        # app's whole lifetime just like MainWindow does.
        btn.clicked.connect(weak_call(self, "_emit_tool_changed", tool))
        self._group.addButton(btn)
        layout.addWidget(btn)
        return btn

    def _emit_tool_changed(self, tool) -> None:
        self.tool_changed.emit(tool)

    def reset_to_select(self) -> None:
        self._select_btn.setChecked(True)
        self._template_btn.setText(TEMPLATE_BUTTON_TEXT)
        self.tool_changed.emit(None)

    def _choose_template(self) -> None:
        """Pick a model; it stays armed (and named on the button) until
        another tool is chosen, so several can be placed in a row."""
        from netplanner.gui.template_picker import TemplatePickerDialog

        dialog = TemplatePickerDialog(parent=self.window())
        template = dialog.selected_template() if dialog.exec() else None
        if template is None:
            self.reset_to_select()
            return
        self._template_btn.setText(f"⧉  {template.label}")
        self.tool_changed.emit(template)

    @staticmethod
    def preferred_area() -> Qt.DockWidgetArea:
        return Qt.DockWidgetArea.LeftDockWidgetArea

    def _style_link_buttons(self) -> None:
        """Draw each cable button's label in its cable colour, as readable
        as the theme allows. Copper's #444444 was near invisible on the dark
        theme's buttons (issue #173), so a colour is blended toward the
        theme's button text until it reaches 4.5:1 (WCAG AA) on every
        shade the style really paints the button in. An armed (checked)
        button gets its own colour, as a native style may fill it with an
        accent no single colour reads on alongside the idle fill."""
        palette = self.palette()
        idle, checked = painted_button_backgrounds(palette)
        fallback = palette.color(QPalette.ColorRole.ButtonText)
        for btn, color in self._link_buttons:
            on_idle = readable_color(QColor(color), idle, fallback)
            on_checked = readable_color(QColor(color), checked, fallback)
            btn.setStyleSheet(
                f"QPushButton {{ {_LINK_BUTTON_LAYOUT} color: {on_idle.name()}; "
                "font-weight: bold; } "
                f"QPushButton:checked {{ color: {on_checked.name()}; }}"
            )

    def changeEvent(self, event: QEvent | None) -> None:
        """A theme switch changes the palette, the style or both: restyle
        the cable labels against what is now painted."""
        super().changeEvent(event)
        if event is not None and event.type() in _RESTYLING_CHANGES:
            self._style_link_buttons()


def _device_label(dtype: DeviceType) -> str:
    return f"{style_for(dtype).glyph}  {dtype.label}"


def _scrolling(body: QWidget) -> QScrollArea:
    """Put the tool column in a vertical scroll area (see _PaletteScroll)."""
    scroll = _PaletteScroll()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(body)
    scroll.fit_width()
    return scroll


class _PaletteScroll(QScrollArea):
    """The palette's scroll area.

    Unscrolled, the tool column's height became the dock's minimum
    height, and with it the main window's: about 1,200 px, taller than
    most screens, which kept the window from fitting a monitor or going
    full screen (issue #151). It never scrolls sideways, so its minimum
    width leaves room for the vertical bar beside the widest button, and
    is worked out again whenever a theme or font change resizes them.
    """

    def fit_width(self) -> None:
        body = required(self.widget(), "palette body")
        bar = required(self.style(), "palette style").pixelMetric(
            QStyle.PixelMetric.PM_ScrollBarExtent, None, self
        )
        self.setMinimumWidth(body.minimumSizeHint().width() + bar)

    def changeEvent(self, event: QEvent | None) -> None:
        super().changeEvent(event)
        if event is not None and event.type() in _RESIZING_CHANGES:
            self.fit_width()


_RESIZING_CHANGES = (QEvent.Type.StyleChange, QEvent.Type.FontChange)
_RESTYLING_CHANGES = (QEvent.Type.PaletteChange, QEvent.Type.StyleChange)
MIN_TEXT_CONTRAST = 4.5  # WCAG AA for normal text
_LINK_BUTTON_LAYOUT = "text-align: left; padding: 6px;"
# (checked, hovered, held down): every state a palette button is drawn in.
_PROBE_STATES = (
    (False, False, False), (False, True, False), (False, False, True),
    (True, False, False), (True, True, False), (True, False, True),
)


def _luminance(color: QColor) -> float:
    """WCAG relative luminance of an sRGB colour."""
    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    return (
        0.2126 * channel(color.redF())
        + 0.7152 * channel(color.greenF())
        + 0.0722 * channel(color.blueF())
    )


def contrast_ratio(a: QColor, b: QColor) -> float:
    """WCAG contrast ratio between two colours, from 1 to 21."""
    light, dark = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def painted_button_backgrounds(palette: QPalette) -> tuple[list[QColor], list[QColor]]:
    """The darkest and lightest shade the current style paints a palette
    button in: unchecked (idle, hovered or held down), then checked
    (idle, hovered or held down). A button held down isn't checked until
    it is released, so its label keeps the unchecked colour meanwhile.

    The palette's Button colour isn't what appears: Fusion draws a lighter
    gradient (#414141 to #494949 for the dark theme's #353535) and a darker
    checked state, and a native style may ignore the palette altogether.
    So a probe button is rendered in each state, with the window both
    focused and not (a desktop palette may dim inactive windows), and its
    pixels sampled.
    """
    roles = [r for r in QPalette.ColorRole if r is not QPalette.ColorRole.NColorRoles]
    groups = [palette]
    if any(
        palette.color(QPalette.ColorGroup.Active, r)
        != palette.color(QPalette.ColorGroup.Inactive, r)
        for r in roles
    ):
        inactive = QPalette(palette)
        for role in roles:
            inactive.setColor(
                QPalette.ColorGroup.Active, role,
                palette.color(QPalette.ColorGroup.Inactive, role),
            )
        groups.append(inactive)
    probe = QPushButton()
    probe.setCheckable(True)
    probe.setStyleSheet(_LINK_BUTTON_LAYOUT)
    probe.resize(160, 32)
    probe.setAttribute(Qt.WidgetAttribute.WA_Hover)
    idle: list[QColor] = []
    checked: list[QColor] = []
    for group in groups:
        probe.setPalette(group)
        for is_checked, hovered, down in _PROBE_STATES:
            probe.setChecked(is_checked)
            probe.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, hovered)
            probe.setDown(down)
            (checked if is_checked else idle).extend(_opaque_samples(probe.grab().toImage()))
    probe.deleteLater()
    button = palette.color(QPalette.ColorRole.Button)
    return _extremes(idle, button), _extremes(checked, button)


def _opaque_samples(image: QImage) -> list[QColor]:
    """Opaque pixels on a grid over the inside of a grabbed button, placed
    in proportion to the image so a high-DPI grab samples the same area."""
    width, height = image.width(), image.height()
    return [
        pixel
        for i in range(1, 20)
        for j in range(1, 5)
        if (pixel := image.pixelColor(width * i // 20, height * j // 5)).alpha() == 255
    ]


def _extremes(shades: list[QColor], button: QColor) -> list[QColor]:
    """The darkest and lightest of `shades`; the palette's Button colour
    when the style painted nothing opaque to sample."""
    if not shades:
        return [button]
    return [min(shades, key=_luminance), max(shades, key=_luminance)]


def readable_color(color: QColor, backgrounds: list[QColor], fallback: QColor) -> QColor:
    """`color` if it reads on every one of `backgrounds`, else the first
    blend toward `fallback` (the theme's text colour) that does, keeping as
    much of the original hue as it can. If none does, whichever of those
    blends, black or white reads best on the worst background."""
    candidates = []
    for step in range(11):
        t = step / 10
        mixed = QColor.fromRgbF(
            color.redF() + (fallback.redF() - color.redF()) * t,
            color.greenF() + (fallback.greenF() - color.greenF()) * t,
            color.blueF() + (fallback.blueF() - color.blueF()) * t,
        )
        if all(contrast_ratio(mixed, bg) >= MIN_TEXT_CONTRAST for bg in backgrounds):
            return mixed
        candidates.append(mixed)
    candidates += [QColor("#000000"), QColor("#ffffff")]
    return max(candidates, key=lambda c: min(contrast_ratio(c, bg) for bg in backgrounds))


def _section_label(text: str) -> QLabel:
    """A muted, bold heading that follows the active theme.

    The color comes from the palette's PlaceholderText role rather than
    a stylesheet: a hardcoded gray was readable on the light theme and
    nearly invisible on the dark one, and a palette role is re-read
    whenever the theme changes. No stylesheet at all, since a style
    sheet color would override the role.
    """
    label = QLabel(text)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    label.setForegroundRole(QPalette.ColorRole.PlaceholderText)
    label.setContentsMargins(0, 8, 0, 0)
    return label
