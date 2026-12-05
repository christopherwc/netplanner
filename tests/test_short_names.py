"""Names reach the log and messages short, escaped and on one line.

Devices, sites, enclosures, links, underlays, text boxes and config
files are named by the user, or by whatever file a plan was loaded
from, so a name can be any length and hold any character. Each route
that quotes one in a log line, an undo description, a validation
message or a dialog keeps it on one line and at a sane length; a short
name still reads as it always has.
"""

from __future__ import annotations

import base64
import contextlib
import io
import logging
import logging.handlers
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PIL import Image
from PyQt6.QtWidgets import QApplication, QMessageBox

from netplanner.app.commands import (
    AddDeviceCommand,
    AddSiteCommand,
    AddTextBoxCommand,
    AddUnderlayCommand,
    CommandStack,
    DeleteDeviceCommand,
    DeleteSiteCommand,
    DeleteUnderlayCommand,
    RenameDeviceCommand,
)
from netplanner.app.controller import AppController
from netplanner.app.validation import validate
from netplanner.domain.catalog import find_template, load_catalog, nodes_for, optics
from netplanner.domain.entities import (
    UNDERLAY_MAX_SIDE_PX,
    Component,
    ConfigFile,
    Device,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Site,
    Subnet,
    TextBox,
    Underlay,
    VlanMode,
)
from netplanner.domain.model import NetworkPlan
from netplanner.errors import ExportError
from netplanner.gui.qtutil import PlainMessageBox
from netplanner.persistence.checks import escaped

# A 5,000-character name that opens with a line break, a terminal color
# escape and what would read as a log line of its own.
_OPENING = "\r\n\x1b[31mINFO netplanner fake line\x1b[0m "
NAME = _OPENING + "n" * (5000 - len(_OPENING) - len("-TAIL")) + "-TAIL"
assert len(NAME) == 5000

SUPERBLADE = "Supermicro/SBE-610J"
CANVAS_NS = "netplanner.gui.canvas"


@pytest.fixture(scope="module")
def app():
    existing = QApplication.instance()
    yield existing or QApplication([])


@pytest.fixture()
def controller():
    return AppController(repository=MagicMock())


@contextlib.contextmanager
def _netplanner_log():
    """Every record the netplanner loggers emit, whatever else is set up."""
    handler = logging.handlers.BufferingHandler(capacity=1_000_000)
    root = logging.getLogger("netplanner")
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield handler.buffer
    finally:
        root.removeHandler(handler)
        root.setLevel(level)


_FORMATTER = logging.Formatter("%(levelname)s %(name)s %(funcName)s: %(message)s")


def _assert_short(text: str, limit: int) -> None:
    """One line, no control characters, bounded, and never the full name.
    (A name shortened in the middle keeps its end, so "-TAIL" may show.)"""
    assert "\n" not in text and "\r" not in text and "\x1b" not in text, text
    assert len(text) <= limit, len(text)
    assert NAME not in text and "n" * 200 not in text


def _assert_log_short(records, limit: int = 400) -> None:
    """Each record's first line is short. A failure's frames follow it on
    lines of their own; those quote code, never the name, and hold no
    control characters either."""
    assert records
    for record in records:
        text = _FORMATTER.format(record)
        first, *frames = text.split("\n")
        _assert_short(first, limit)
        for line in frames:
            assert "\r" not in line and "\x1b" not in line
            assert NAME not in line and "n" * 200 not in line


def _png(width: int = 40, height: int = 20) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), "#336699").save(out, "PNG")
    return out.getvalue()


# --------------------------------------------------------------- helpers
def test_escaped_keeps_a_name_on_one_line_unquoted_and_short():
    assert escaped("core-sw1") == "core-sw1"
    assert escaped("a\r\nb\x1b[0m") == "a\\r\\nb\\x1b[0m"
    assert escaped("x" * 100, 10) == "x" * 9 + "…"
    # Cut between whole characters, never inside an escape.
    assert escaped("x" * 7 + "\x1b", 10) == "x" * 7 + "…"


# --------------------------------------------------------- undo and log
def _commands(plan: NetworkPlan, name: str) -> list:
    device = Device(name=name, device_type=DeviceType.SWITCH)
    plan.add_device(device)
    site = Site(name=name)
    plan.add_site(site)
    underlay = Underlay(name=name, image_png_b64=base64.b64encode(_png()).decode())
    plan.add_underlay(underlay)
    return [
        AddDeviceCommand(plan, Device(name=name, device_type=DeviceType.ROUTER)),
        RenameDeviceCommand(plan, device.id, name),
        DeleteDeviceCommand(plan, device.id),
        AddTextBoxCommand(plan, TextBox(text="note " + name)),
        AddSiteCommand(plan, Site(name=name)),
        DeleteSiteCommand(plan, site.id),
        AddUnderlayCommand(plan, Underlay(name=name, image_png_b64="")),
        DeleteUnderlayCommand(plan, underlay.id),
    ]


def test_undo_descriptions_and_their_log_lines_quote_a_name_short():
    plan = NetworkPlan("short names")
    stack = CommandStack()
    with _netplanner_log() as records:
        for command in _commands(plan, NAME):
            _assert_short(command.description, 120)
            stack.push(command)
            stack.undo()
            stack.redo()
    _assert_log_short(records, 200)
    assert {r.getMessage().split(":")[0] for r in records} == {"Command", "Undo", "Redo"}


def test_short_names_read_naturally_in_undo_descriptions():
    plan = NetworkPlan("short names")
    descriptions = [c.description for c in _commands(plan, "core-sw1")]
    assert descriptions == [
        "Add device 'core-sw1'",
        "Rename device to 'core-sw1'",
        "Delete device 'core-sw1'",
        "Add text box 'note core-sw1'",
        "Add site 'core-sw1'",
        "Delete site 'core-sw1'",
        "Add underlay 'core-sw1'",
        "Delete underlay 'core-sw1'",
    ]


def test_controller_log_lines_quote_names_short(controller):
    with _netplanner_log() as records:
        a = controller.add_device(NAME, DeviceType.SWITCH, 0, 0)
        b = controller.add_device("rtr1", DeviceType.ROUTER, 200, 0)
        controller.add_site(NAME, 0, 0)
        controller.add_underlay(NAME, _png(), 0, 0, 40, 20)
        controller.add_textbox(NAME, 0, 0)
        link = controller.add_link(a.id, b.id, LinkType.ETHERNET)
        controller.edit_link(link.id, NAME, LinkType.ETHERNET, None, cable=NAME)
        controller.delete_device(a.id)
    _assert_log_short(records)


def test_seating_a_node_logs_the_enclosure_name_short():
    controller = AppController(repository=MagicMock())
    enclosure = controller.add_device_from_template(find_template(SUPERBLADE), 0, 0)
    enclosure.name = NAME
    node_t = nodes_for(find_template(SUPERBLADE))[0]
    with _netplanner_log() as records:
        controller.add_node(enclosure.id, node_t, NAME)
    _assert_log_short(records)


def test_a_device_edit_that_moves_link_speeds_logs_its_name_short(controller):
    a = controller.add_device(NAME, DeviceType.SWITCH, 0, 0)
    b = controller.add_device("rtr1", DeviceType.ROUTER, 200, 0)
    link = controller.add_link(a.id, b.id)
    # A stored speed set to track the ports: the edit re-derives it.
    controller.edit_link(link.id, "", LinkType.ETHERNET, 1000, True)
    with _netplanner_log() as records:
        controller.edit_device_properties(
            a.id, "", None, "", 1, a.status, [replace(i) for i in a.interfaces],
        )
    assert any("auto link speed" in r.getMessage() for r in records)
    _assert_log_short(records)


# ------------------------------------------------------------ validation
def _plan_with_problems(name: str) -> NetworkPlan:
    plan = NetworkPlan("checks")
    one = Device(name=name, device_type=DeviceType.SWITCH, interfaces=[
        Interface(name=name, ip_address=name),
        Interface(name=name, ip_address="10.0.0.1/24", mac_address="aa:" + name),
        Interface(name=name, vlan_mode=VlanMode.TRUNK, trunk_vlans=[]),
    ])
    two = Device(name=name, device_type=DeviceType.SWITCH, interfaces=[
        Interface(name="Gi0/1", ip_address="10.0.0.1/24", mac_address="aa:" + name),
    ])
    plan.add_device(one)
    plan.add_device(two)
    plan.subnets["bad"] = Subnet(cidr=name, name="bad", id="bad")
    return plan


def test_validation_messages_quote_names_short():
    issues = validate(_plan_with_problems(NAME))
    assert len(issues) >= 6
    for issue in issues:
        _assert_short(issue.message, 400)


def test_validation_names_a_short_name_as_before():
    messages = [i.message for i in validate(_plan_with_problems("core-sw1"))]
    assert "Device 'core-sw1' has no links" in messages
    assert "Device name 'core-sw1' is shared by 2 devices" in messages
    assert "Duplicate IP 10.0.0.1 on 'core-sw1' (also on 'core-sw1')" in messages


def test_link_and_enclosure_messages_quote_names_short():
    controller = AppController(repository=MagicMock())
    enclosure = controller.add_device_from_template(find_template(SUPERBLADE), 0, 0)
    node_t = nodes_for(find_template(SUPERBLADE))[0]
    first = controller.add_node(enclosure.id, node_t, "Bay 1")
    second = controller.add_node(enclosure.id, node_t, "Bay 1")
    for device in (enclosure, first, second):
        device.name = NAME
    first.enclosure_bay = second.enclosure_bay = NAME
    link = controller.add_link(first.id, second.id, LinkType.ETHERNET,
                               a_interface_id=first.interfaces[0].id)
    link.a_interface_id = "gone"
    messages = [i.message for i in validate(controller.plan)]
    assert any("shares the bay" in m for m in messages)
    assert any("no such bay" in m for m in messages)
    assert any("no longer has" in m for m in messages)
    for message in messages:
        _assert_short(message, 400)


def _module(key: str):
    found = optics.find_transceiver(key)
    assert found is not None, key
    return found.build()


def _pair(name: str, a: Interface, b: Interface, **link_fields) -> NetworkPlan:
    """Two devices named `name`, cabled port to port."""
    plan = NetworkPlan()
    da = Device(name=name, interfaces=[a])
    db = Device(name=name, interfaces=[b])
    plan.add_device(da)
    plan.add_device(db)
    plan.add_link(Link(da.id, db.id, a.id, b.id, **link_fields))
    return plan


@pytest.mark.parametrize(("ports", "link_fields", "expected"), [
    ((("SFP+", "/100GBASE-SR4"), (None, None)), {}, "module fitted"),
    (((None, "/10GBASE-LR"), (None, "/10GBASE-ER")), {}, "may not interoperate"),
    (((None, "Cisco/SFP-H10GB-CU3M"), (None, "/10GBASE-SR")), {}, "drive different media"),
    (((None, "/10GBASE-SR"), (None, "/10GBASE-SR")),
     {"link_type": LinkType.FIBER, "cable": "os2"}, "but the cable is OS2"),
    (((None, None), (None, None)),
     {"link_type": LinkType.ETHERNET, "cable": "om4"}, "is drawn as"),
])
def test_optics_messages_quote_names_short(ports, link_fields, expected):
    ends = [Interface(name=NAME, cage=cage, transceiver=_module(key) if key else None)
            for cage, key in ports]
    plan = _pair(NAME, *ends, **link_fields)
    messages = [i.message for i in validate(plan)]
    assert any(expected in m for m in messages), messages
    for message in messages:
        _assert_short(message, 400)


def test_server_advice_quotes_the_server_name_short():
    template = next(t for t in load_catalog() if t.hardware is not None)
    controller = AppController(repository=MagicMock())
    server = controller.add_device_from_template(template, 0, 0)
    server.name = NAME
    server.components = [Component(kind="cpu", model=NAME)]
    with patch("netplanner.app.validation.compatibility_warnings",
               return_value=[f"{NAME} is a drive; this chassis has no drive bays"]):
        messages = [i.message for i in validate(controller.plan) if "Server" in i.message]
    assert messages
    for message in messages:
        _assert_short(message, 400)


def test_a_typed_network_is_quoted_short_in_the_subnets_refusal():
    from netplanner.gui.subnets_dialog import _cidr_problem

    for cidr in (NAME, NAME + "/24"):
        _assert_short(_cidr_problem(cidr), 300)
    assert _cidr_problem("10.0.2.0") == "'10.0.2.0' needs a prefix length, such as 10.0.2.0/24"


# -------------------------------------------------------------- exporters
@pytest.mark.parametrize(("module", "impl", "suffix"), [
    ("netplanner.export.pdf_exporter", "_export_pdf_impl", "pdf"),
    ("netplanner.export.png_exporter", "_export_png_impl", "png"),
])
def test_a_rendering_failure_is_logged_and_reported_short(tmp_path, module, impl, suffix):
    import importlib

    exporter = importlib.import_module(module)
    export = getattr(exporter, f"export_{suffix}")
    plan = NetworkPlan(NAME)
    plan.add_device(Device(name=NAME, device_type=DeviceType.SWITCH))
    with (
        _netplanner_log() as records,
        patch(f"{module}.{impl}", side_effect=ValueError(f"cannot draw {NAME}")),
        pytest.raises(ExportError) as excinfo,
    ):
        export(plan, tmp_path / f"out.{suffix}")
    error = excinfo.value
    _assert_short(str(error), 400)
    assert "rendering failed" in str(error) and "ValueError" in str(error)
    # Raised outside the handler: no original to print in full later.
    assert error.__cause__ is None and error.__context__ is None
    _assert_log_short([r for r in records if r.levelno >= logging.ERROR])
    _assert_log_short(records)


# ------------------------------------------------------- device dialogs
@pytest.fixture()
def dialog(app):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    device = Device(name="sw1", device_type=DeviceType.SWITCH)
    device.configs.append(ConfigFile(filename=NAME, content="hostname sw1\n"))
    dialog = DevicePropertiesDialog(device)
    yield dialog
    dialog.deleteLater()


def test_a_sync_that_fails_logs_and_says_so_short(dialog):
    config = dialog._configs._configs[0]
    with (
        _netplanner_log() as records,
        patch("netplanner.gui.dialogs.parse_interfaces",
              side_effect=ValueError(f"bad line: {NAME}")),
        patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning,
    ):
        dialog._sync_interfaces_from_config(config)
    _assert_short(warning.call_args.args[2], 200)
    assert "couldn't be read" in warning.call_args.args[2]
    _assert_log_short(records)
    assert "ValueError" in records[0].getMessage()


@pytest.mark.parametrize("parsed", [[], None])
def test_a_sync_names_the_file_short(dialog, parsed):
    config = dialog._configs._configs[0]
    found = parsed if parsed is not None else [MagicMock()]
    with (
        patch("netplanner.gui.dialogs.parse_interfaces", return_value=found),
        patch.object(dialog._interfaces, "apply_parsed_interfaces", return_value=1),
        patch("netplanner.gui.dialogs.PlainMessageBox.information") as told,
    ):
        dialog._sync_interfaces_from_config(config)
    _assert_short(told.call_args.args[2], 200)


def test_a_short_config_name_reads_as_before(app):
    from netplanner.gui.dialogs import DevicePropertiesDialog

    device = Device(name="sw1", device_type=DeviceType.SWITCH)
    device.configs.append(ConfigFile(filename="run.cfg", content="hostname sw1\n"))
    dialog = DevicePropertiesDialog(device)
    with (
        patch("netplanner.gui.dialogs.parse_interfaces", return_value=[]),
        patch("netplanner.gui.dialogs.PlainMessageBox.information") as told,
    ):
        dialog._sync_interfaces_from_config(dialog._configs._configs[0])
    assert told.call_args.args[2] == "No interface configuration was recognized in 'run.cfg'."
    dialog.deleteLater()


def test_the_configs_tab_names_a_file_short(dialog, tmp_path):
    tab = dialog._configs
    tab.table.selectRow(0)
    with patch("netplanner.gui.dialogs.QInputDialog.getItem",
               return_value=("", False)) as ask:
        tab._change_format_of_selected()
    _assert_short(ask.call_args.args[2], 120)
    with patch("netplanner.gui.dialogs.PlainMessageBox.question",
               return_value=QMessageBox.StandardButton.No) as asked:
        tab._remove_selected()
    _assert_short(asked.call_args.args[2].split("\n")[0], 120)
    assert "\x1b" not in asked.call_args.args[2]
    # Saving a copy offers the stored filename, so a failed write can
    # name it: here the name is too long for the file system.
    with (
        _netplanner_log() as records,
        patch("netplanner.gui.dialogs.QFileDialog.getSaveFileName",
              return_value=(str(tmp_path / NAME), "")),
        patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning,
    ):
        tab._export_selected()
    text = warning.call_args.args[2]
    assert text.startswith("Could not write ") and "Error: " in text
    for line in text.split("\n"):
        _assert_short(line, 300)
    _assert_log_short(records, 500)


def test_cabled_port_names_are_listed_bare_and_short():
    from netplanner.gui.dialogs import _cabled_ports_warning

    _assert_short(_cabled_ports_warning([NAME, NAME]), 300)
    assert _cabled_ports_warning(["Gi0/1"]).startswith("Gi0/1 has a cable plugged in.")


def test_a_module_refusal_quotes_the_model_short(dialog):
    dialog._general.model_edit.setText(NAME)
    with patch("netplanner.gui.dialogs.PlainMessageBox.information") as told:
        dialog._choose_module()
    _assert_short(told.call_args.args[2], 200)


# ----------------------------------------------------------------- canvas
@pytest.fixture()
def canvas(app, controller):
    from netplanner.gui.canvas import NetworkCanvas

    view = NetworkCanvas(controller)
    yield view
    view.close()
    view.deleteLater()


def test_a_full_enclosure_is_named_short(app):
    from netplanner.gui.canvas import NetworkCanvas

    controller = AppController(repository=MagicMock())
    enclosure = controller.add_device_from_template(find_template(SUPERBLADE), 0, 0)
    node_t = nodes_for(find_template(SUPERBLADE))[0]
    for bay in find_template(SUPERBLADE).node_bays:
        controller.add_node(enclosure.id, node_t, bay)
    enclosure.name = NAME
    view = NetworkCanvas(controller)
    view.refresh()
    with patch(f"{CANVAS_NS}.PlainMessageBox.information") as told:
        view._scene._device_items[enclosure.id].add_node()
    _assert_short(told.call_args.args[2], 200)
    view.deleteLater()


@pytest.mark.parametrize("picture", ["too large", "unreadable"])
def test_an_underlay_not_drawn_is_logged_short(controller, canvas, picture):
    if picture == "too large":
        out = io.BytesIO()
        Image.new("1", (UNDERLAY_MAX_SIDE_PX + 1, 10)).save(out, "PNG")
        data = base64.b64encode(out.getvalue()).decode()
    else:
        data = base64.b64encode(b"not a picture").decode()
    controller.plan.add_underlay(Underlay(name=NAME, image_png_b64=data))
    with _netplanner_log() as records:
        canvas._scene.rebuild()
    _assert_log_short([r for r in records if r.name == CANVAS_NS])


def test_a_device_with_no_free_port_is_named_short(controller, canvas):
    from netplanner.gui.canvas import _CANCELLED

    device = controller.add_device(NAME, DeviceType.SWITCH, 0, 0)
    canvas.refresh()
    with patch.object(controller, "free_interfaces", return_value=[]), \
            patch(f"{CANVAS_NS}.PlainMessageBox.warning") as warn:
        assert canvas._scene._pick_interface(canvas._scene._device_items[device.id]) \
            is _CANCELLED
    _assert_short(warn.call_args.args[2].split("\n")[0], 200)
    assert "\x1b" not in warn.call_args.args[2]


def test_a_name_in_use_is_quoted_short(controller, canvas):
    other = controller.add_device(NAME, DeviceType.SWITCH, 0, 0)
    device = controller.add_device("sw2", DeviceType.SWITCH, 100, 0)
    canvas.refresh()
    with patch(f"{CANVAS_NS}.QInputDialog.getText",
               side_effect=[(other.name, True), ("", False)]), \
            patch(f"{CANVAS_NS}.PlainMessageBox.warning") as warn:
        canvas._scene._device_items[device.id]._rename()
    _assert_short(warn.call_args.args[2], 300)


def test_the_delete_question_names_a_few_devices_short(controller, canvas):
    devices = [controller.add_device(f"{NAME}{n}", DeviceType.SWITCH, n * 300, 0)
               for n in range(7)]
    controller.add_link(devices[0].id, devices[1].id, LinkType.ETHERNET)
    canvas.refresh()
    scene = canvas._scene
    items = [*scene._device_items.values(), *scene._link_items]
    with patch(f"{CANVAS_NS}.PlainMessageBox.question",
               return_value=QMessageBox.StandardButton.No) as asked:
        scene.delete_items(items)
    first = asked.call_args.args[2].split("\n")[0]
    _assert_short(first, 600)
    assert "7 device(s): " in first and ", and 2 more" in first
    assert "↔" in first


def test_the_delete_question_lists_short_names_as_before(controller, canvas):
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    controller.add_device("rtr1", DeviceType.ROUTER, 300, 0)
    canvas.refresh()
    scene = canvas._scene
    with patch(f"{CANVAS_NS}.PlainMessageBox.question",
               return_value=QMessageBox.StandardButton.No) as asked:
        scene.delete_items(list(scene._device_items.values()))
    assert asked.call_args.args[2] == "Delete 2 device(s): sw1, rtr1?"


# ------------------------------------------------------------ main window
def test_the_main_window_questions_name_things_short(app, controller):
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)
    controller.plan.name = NAME
    controller.add_device(NAME, DeviceType.SWITCH, 0, 0)
    with patch.object(PlainMessageBox, "question",
                      return_value=QMessageBox.StandardButton.Cancel) as asked:
        assert not window._confirm_discard()
    _assert_short(asked.call_args.args[2].split("\n")[0], 200)
    with patch.object(PlainMessageBox, "warning",
                      return_value=QMessageBox.StandardButton.Cancel) as warned:
        window._confirm_config_disclosure([NAME, NAME])
    _assert_short(warned.call_args.args[2].split("\n")[0], 200)
    controller.commands.mark_clean()
    window.deleteLater()
