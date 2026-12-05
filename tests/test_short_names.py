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
from netplanner.domain.config_interfaces import SyncOutcome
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
from netplanner.persistence.checks import (
    escaped,
    failure_frames,
    path_text,
    reason,
    shown,
)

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
    # Cut in the middle, between whole characters, never inside an escape.
    assert escaped("x" * 50 + "y" * 50, 11) == "x" * 5 + "…" + "y" * 5
    assert escaped("x" * 4 + "\x1b" + "y" * 20, 11) == "xxxx…" + "y" * 5


@pytest.mark.parametrize("text", [
    "Screenshot 2026-12-05 at 9.41.00\u202fAM.png",  # macOS: narrow no-break space
    "core\u00a0switch",  # no-break space
    "family \U0001F468\u200d\U0001F469\u200d\U0001F467",  # emoji joined by ZWJ
    "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",  # Persian, with a ZWNJ
    "\u3000wide\u2003spaces",
])
def test_ordinary_text_is_left_as_it_is(text):
    assert escaped(text, 200) == text
    assert shown(text, 200) == f"'{text}'"


@pytest.mark.parametrize(("char", "shown_as"), [
    ("\x1b", "\\x1b"),  # a control character
    ("\x85", "\\x85"),  # NEL, also a control
    ("\u2028", "\\u2028"),  # line separator
    ("\u2029", "\\u2029"),  # paragraph separator
    ("\ue000", "\\ue000"),  # private use
    ("\U000e0080", "\\U000e0080"),  # unassigned
    ("\ud800", "\\ud800"),  # a lone surrogate
    ("\u200e", "\\u200e"), ("\u200f", "\\u200f"),  # bidi marks
    ("\u202a", "\\u202a"), ("\u202e", "\\u202e"),  # bidi embeddings and overrides
    ("\u2066", "\\u2066"), ("\u2069", "\\u2069"),  # bidi isolates
])
def test_characters_that_move_or_hide_text_are_escaped(char, shown_as):
    assert escaped(f"a{char}b") == f"a{shown_as}b"
    assert shown(f"a{char}b") == f"'a{shown_as}b'"


# Format characters (category Cf) other than the two joiners: invisible,
# and able to reorder, hide or join the text around them. Given as code
# points, so no such character sits in this file.
@pytest.mark.parametrize("code", [
    0x061C,  # Arabic letter mark
    0x200B,  # zero-width space
    0x2060,  # word joiner
    0xFEFF,  # byte order mark
    0x00AD,  # soft hyphen
    0xE0001, 0xE0041, 0xE007F,  # tag characters
    0x202E,  # right-to-left override
])
def test_format_characters_are_escaped(code):
    char = chr(code)
    as_escape = repr(char)[1:-1]
    assert as_escape.startswith("\\")
    assert escaped(f"a{char}b") == f"a{as_escape}b"
    assert shown(f"a{char}b") == f"'a{as_escape}b'"


@pytest.mark.parametrize("code", [0x200C, 0x200D])  # ZWNJ, ZWJ
def test_the_joiners_are_left_as_they_are(code):
    assert escaped(f"a{chr(code)}b") == f"a{chr(code)}b"


def test_shown_escapes_a_quote_and_a_backslash_inside_its_quotes():
    assert shown("core-sw1") == "'core-sw1'"
    assert shown("C:\\configs\\sw1.cfg") == "'C:\\\\configs\\\\sw1.cfg'"
    assert shown("O'Brien's switch") == "'O\\'Brien\\'s switch'"
    # A name can't close its own quotes and pass the rest off as text.
    assert shown("a' (also on 'core") == "'a\\' (also on \\'core'"
    # A backslash and an n read differently from an escaped line break.
    assert shown("a\\nb") == "'a\\\\nb'" and shown("a\nb") == "'a\\nb'"
    # Bare text, as in a list, is escaped without the quoting rules.
    assert escaped("O'Brien\\x") == "O'Brien\\x"
    assert shown(5000) == "5000" and shown([1, "a"]) == "[1, 'a']"


def test_a_non_string_is_never_cut_inside_an_escape():
    for value in (["\x1b" * 50], {"k": "\x1b" * 50}, [("x" * 7 + "\x1b") * 9]):
        text = shown(value, 40)
        assert len(text) <= 40
        # Every backslash in what is left starts a whole \x1b escape.
        assert text.count("\\") == text.count("\\x1b")


def test_shown_keeps_its_closing_quote_and_never_cuts_an_escape():
    for name in ("x" * 200, "\x1b" * 200, "x" * 37 + "\x1b" * 50):
        text = shown(name, 40)
        assert text.startswith("'") and text.endswith("'") and len(text) <= 40
        # Every backslash starts a whole \x1b escape.
        assert text.count("\\") == text.count("\\x1b")


def test_a_value_whose_repr_holds_raw_controls_is_escaped():
    class Odd:
        def __repr__(self):
            return "a\nb\x1bc"

    text = shown(Odd())
    assert text == "a\\nb\\x1bc"
    assert "\n" not in text and "\x1b" not in text


def test_two_long_names_that_differ_at_the_end_still_differ():
    a = "datacenter-row-" + "9" * 100 + "-leaf-switch-A"
    b = a[:-1] + "B"
    assert shown(a).endswith("leaf-switch-A'") and shown(b).endswith("leaf-switch-B'")
    assert escaped(a) != escaped(b)
    assert path_text("/plans/" + a) != path_text("/plans/" + b)
    assert path_text("/plans/" + a).endswith("leaf-switch-A")
    # In the messages that quote names short: link ends, duplicates and bays.
    plan = _plan_with_problems(a)
    plan.devices[1].name = b
    messages = [i.message for i in validate(plan)]
    assert any("Duplicate IP 10.0.0.1 on" in m and "leaf-switch-B'" in m
               and "(also on " in m and "leaf-switch-A')" in m for m in messages)
    assert any("Duplicate MAC" in m and "leaf-switch-B'" in m for m in messages)
    ends = _pair(a, Interface(name=a, transceiver=_module("/10GBASE-LR")),
                 Interface(name=b, transceiver=_module("/10GBASE-ER")))
    ends.devices[1].name = b
    (message,) = [i.message for i in validate(ends) if "interoperate" in i.message]
    assert "leaf-switch-A' on" in message and "leaf-switch-B' on" in message


def test_a_bay_name_keeps_its_end():
    controller = AppController(repository=MagicMock())
    enclosure = controller.add_device_from_template(find_template(SUPERBLADE), 0, 0)
    node_t = nodes_for(find_template(SUPERBLADE))[0]
    node = controller.add_node(enclosure.id, node_t, "Bay 1")
    node.enclosure_bay = "rear-chassis-slot-" + "0" * 60 + "-bay-7"
    messages = [i.message for i in validate(controller.plan) if "no such bay" in i.message]
    assert messages and all("-bay-7 of" in m for m in messages)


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
    commands = _commands(plan, NAME)
    # A rename to the name it has changes nothing and isn't pushed (#161),
    # so the device starts under another name and the rename is real.
    plan.devices[0].name = "before"
    with _netplanner_log() as records:
        for command in commands:
            _assert_short(command.description, 120)
            stack.push(command)
            stack.undo()
            stack.redo()
    _assert_log_short(records, 200)
    assert {r.getMessage().split(":")[0] for r in records} == {"Command", "Undo", "Redo"}
    assert any("Rename device" in r.getMessage() for r in records)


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
    # The example only when the text shows whole: never cut, never escaped.
    for cidr in (NAME, "10.0.2.0" + "0" * 40, "10.0.2.0\x1b"):
        problem = _cidr_problem(cidr)
        assert problem.endswith("' needs a prefix length")
        assert "such as" not in problem and "/24" not in problem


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
        patch.object(dialog._interfaces, "apply_parsed_interfaces",
                     return_value=SyncOutcome(1, (), ())),
        patch("netplanner.gui.dialogs.PlainMessageBox.information") as told,
    ):
        dialog._sync_interfaces_from_config(config)
    _assert_short(told.call_args.args[2], 200)


def test_a_sync_names_the_terminals_it_left_short(dialog):
    config = dialog._configs._configs[0]
    terminals = [f"{NAME}-{n}" for n in range(8)]
    with (
        patch("netplanner.gui.dialogs.parse_interfaces", return_value=[MagicMock()]),
        patch.object(dialog._interfaces, "apply_parsed_interfaces",
                     return_value=SyncOutcome(0, tuple(terminals), ())),
        patch("netplanner.gui.dialogs.PlainMessageBox.information") as told,
    ):
        dialog._sync_interfaces_from_config(config)
    text = told.call_args.args[2]
    first, _, last = text.partition("\n\n")
    _assert_short(first, 200)
    # Five names, each one line and cut short, then how many more.
    _assert_short(last, 5 * 40 + 100)
    assert last.startswith("Left 8 terminals unchanged: ")
    assert last.endswith(", and 3 more.")


def test_a_sync_names_the_ambiguous_matches_short(dialog):
    config = dialog._configs._configs[0]
    ambiguous = tuple(
        (f"{NAME}-{n}", tuple(f"{NAME}-port-{n}-{m}" for m in range(8)))
        for n in range(7)
    )
    with (
        patch("netplanner.gui.dialogs.parse_interfaces", return_value=[MagicMock()]),
        patch.object(dialog._interfaces, "apply_parsed_interfaces",
                     return_value=SyncOutcome(0, (), ambiguous)),
        patch("netplanner.gui.dialogs.PlainMessageBox.information") as told,
    ):
        dialog._sync_interfaces_from_config(config)
    text = told.call_args.args[2]
    assert NAME not in text
    assert "\r" not in text and "\x1b" not in text
    sets = [line for line in text.splitlines() if line.startswith("  ")]
    # Five sets, each on one line with five ports, then how many more.
    assert len(sets) == 6
    assert sets[-1] == "  and 2 more"
    for line in sets[:-1]:
        assert line.endswith(", and 3 more")
        assert len(line) < 7 * 40 + 60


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


def test_cabled_port_names_name_five_then_count():
    """A card can carry dozens of ports: the first five are named, the
    rest counted, as the delete question does for devices."""
    from netplanner.gui.dialogs import _cabled_ports_warning

    ports = [f"Gi0/{n}" for n in range(8)]
    text = _cabled_ports_warning(ports)
    assert text.startswith("Gi0/0, Gi0/1, Gi0/2, Gi0/3, Gi0/4, and 3 more have cables")
    assert "Gi0/5" not in text
    _assert_short(_cabled_ports_warning([NAME] * 40), 400)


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


# -------------------------------------------------------------------- ids
def test_ids_from_a_file_are_logged_short(controller):
    """An imported id can be any text: each one logged is quoted short."""
    a = controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    b = controller.add_device("rtr1", DeviceType.ROUTER, 200, 0)
    link = controller.add_link(a.id, b.id, LinkType.ETHERNET)
    with _netplanner_log() as records:
        controller.edit_link(NAME, "", LinkType.ETHERNET, None)
        controller.delete_site(NAME)
        controller.delete_underlay(NAME)
        controller.delete_textbox(NAME)
        controller.delete_device(NAME)
        link.id = link.a_device_id = link.b_device_id = NAME
        controller.delete_link(link)
    _assert_log_short(records)
    with pytest.raises(ValueError) as excinfo:
        controller.add_node(NAME, nodes_for(find_template(SUPERBLADE))[0], "Bay 1")
    _assert_short(str(excinfo.value), 200)


def test_a_generated_id_still_reads_naturally(controller):
    site = controller.add_site("HQ", 0, 0)
    with _netplanner_log() as records:
        controller.delete_site(site.id)
    assert records[0].getMessage() == f"Deleting site id='{site.id}'"


def test_plan_ids_are_quoted_short_by_the_repository(tmp_path):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.repository import PlanRepository

    repo = PlanRepository(db_path=tmp_path / "plans.db")
    plan = NetworkPlan("ids", plan_id=NAME)
    try:
        with _netplanner_log() as records:
            repo.save(plan)
            repo.load(NAME)
            repo.delete(NAME)
            with pytest.raises(PersistenceError) as excinfo:
                repo.load(NAME)
        _assert_log_short(records)
        _assert_short(str(excinfo.value).replace(str(tmp_path), ""), 300)
        assert "No plan with id '" in str(excinfo.value)
    finally:
        repo.close()


def test_a_plan_id_is_logged_short_when_written_to_a_file(tmp_path):
    from netplanner.persistence.project_file import save_project

    with _netplanner_log() as records:
        save_project(NetworkPlan("ids", plan_id=NAME), tmp_path / "ids.netplan")
    _assert_log_short(records)


# ------------------------------------------------------------------ paths
# A file name a real file can have: a line break, a terminal escape and
# what would read as a log line of its own.
FILE_NAME = "cfg\r\n\x1b[31mINFO netplanner fake line.txt"


def _assert_paths_escaped(records, limit: int = 400) -> None:
    """No record's message is split or restyled by a path, and each stays
    bounded. A wrapped OSError's own line in a traceback repr-quotes its
    path, so it is escaped too."""
    assert records
    for record in records:
        message = record.getMessage().split("\n")[0]
        assert "\r" not in message and "\x1b" not in message
        assert len(message) <= limit, len(message)
        for line in _FORMATTER.format(record).split("\n"):
            assert "\r" not in line and "\x1b" not in line
            assert not line.startswith(("INFO netplanner fake", "\x1b[31mINFO"))


def test_a_picked_config_path_is_escaped(tmp_path):
    from netplanner.errors import ConfigImportError

    text = tmp_path / FILE_NAME
    text.write_text("hostname sw1\n")
    binary = tmp_path / (FILE_NAME + ".bin")
    binary.write_bytes(b"\x00\x01\x02" * 100)
    with _netplanner_log() as records:
        AppController.read_config_file(text)
        with pytest.raises(ConfigImportError) as refused:
            AppController.read_config_file(binary)
        with pytest.raises(ConfigImportError) as unreadable:
            AppController.read_config_file(tmp_path / NAME)
    _assert_paths_escaped(records)
    for error in (refused.value, unreadable.value):
        _assert_short(str(error).replace(str(tmp_path), ""), 400)
    assert "OSError: File name too long" in str(unreadable.value)


@pytest.mark.parametrize("failure", ["os", "import"])
def test_the_import_failed_dialog_escapes_the_path(dialog, tmp_path, failure):
    from netplanner.errors import ConfigImportError

    error = (OSError(36, "File name too long", NAME) if failure == "os"
             else ConfigImportError(f"Could not read config file {escaped(NAME, 200)}"))
    with (
        _netplanner_log() as records,
        patch("netplanner.gui.dialogs.QFileDialog.getOpenFileNames",
              return_value=([str(tmp_path / FILE_NAME)], "")),
        patch("netplanner.app.controller.AppController.read_config_file",
              side_effect=error),
        patch("netplanner.gui.dialogs.PlainMessageBox.warning") as warning,
    ):
        dialog._configs._import_configs()
    for line in warning.call_args.args[2].split("\n"):
        _assert_short(line, 300)
    if failure == "os":
        assert warning.call_args.args[2].endswith("OSError: File name too long")
    _assert_paths_escaped(records)


def test_a_project_file_path_is_escaped(tmp_path):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project, save_project

    broken = tmp_path / FILE_NAME
    broken.write_text("{not json")
    with _netplanner_log() as records:
        for path in (broken, tmp_path / NAME):
            with pytest.raises(PersistenceError) as excinfo:
                load_project(path)
            _assert_short(str(excinfo.value).replace(str(tmp_path), ""), 400)
        with pytest.raises(PersistenceError) as excinfo:
            save_project(NetworkPlan("p"), tmp_path / "missing" / FILE_NAME)
        _assert_short(str(excinfo.value).replace(str(tmp_path), ""), 400)
        assert "FileNotFoundError: No such file or directory" in str(excinfo.value)
    _assert_paths_escaped(records)


@pytest.mark.parametrize("suffix", ["pdf", "png"])
def test_an_export_path_is_escaped(tmp_path, suffix):
    import importlib

    export = getattr(importlib.import_module(f"netplanner.export.{suffix}_exporter"),
                     f"export_{suffix}")
    plan = NetworkPlan("p")
    with _netplanner_log() as records:
        export(plan, tmp_path / f"{FILE_NAME}.{suffix}")
        with pytest.raises(ExportError) as excinfo:
            export(plan, tmp_path / "missing" / f"{FILE_NAME}.{suffix}")
    _assert_short(str(excinfo.value).replace(str(tmp_path), ""), 400)
    assert "FileNotFoundError: No such file or directory" in str(excinfo.value)
    _assert_paths_escaped(records)


def test_an_underlay_path_is_escaped(app, tmp_path):
    from netplanner.errors import UnderlayImportError
    from netplanner.gui.underlay_import import load_underlay

    picture = tmp_path / (FILE_NAME + ".png")
    picture.write_bytes(_png())
    junk = tmp_path / (FILE_NAME + ".dat")
    junk.write_bytes(b"not a picture")
    with _netplanner_log() as records:
        assert load_underlay(picture, lambda count: 0) is not None
        for path in (junk, tmp_path / NAME):
            with pytest.raises(UnderlayImportError) as excinfo:
                load_underlay(path, lambda count: 0)
            _assert_short(str(excinfo.value).replace(str(tmp_path), ""), 400)
    _assert_paths_escaped(records)


def test_the_main_window_escapes_paths_it_names(app, controller, tmp_path):
    from netplanner.errors import ProjectFileError
    from netplanner.gui.main_window import MainWindow
    from netplanner.gui.underlay_import import UnderlayPicture

    window = MainWindow(controller)
    path = str(tmp_path / FILE_NAME)
    status = window.statusBar()
    with (
        patch("netplanner.gui.main_window.QFileDialog.getSaveFileName",
              return_value=(path, "")),
        patch.object(controller, "export_to_pdf"),
        patch.object(controller, "export_to_png"),
    ):
        for export in (window._export_pdf, window._export_png):
            export()
            _assert_short(status.currentMessage(), 200)
    with (
        patch("netplanner.gui.main_window.QFileDialog.getOpenFileName",
              return_value=(path, "")),
        patch("netplanner.gui.main_window.load_underlay",
              return_value=UnderlayPicture(name=NAME, png=_png(), width=40, height=20)),
    ):
        window._import_underlay()
    _assert_short(status.currentMessage(), 300)
    with (
        _netplanner_log() as records,
        patch.object(PlainMessageBox, "question",
                     return_value=QMessageBox.StandardButton.No),
    ):
        window._offer_to_forget(tmp_path / FILE_NAME, ProjectFileError("unreadable"))
    _assert_paths_escaped(records)
    controller.commands.mark_clean()
    window.deleteLater()


# -------------------------------------------------- underlays in exports
def _plan_with_picture(data: str) -> NetworkPlan:
    plan = NetworkPlan("pictures")
    plan.add_underlay(Underlay(name="floor.png", image_png_b64=data))
    return plan


@pytest.mark.parametrize("suffix", ["pdf", "png"])
def test_an_oversized_underlay_names_the_limit_whole(tmp_path, suffix):
    """NetPlanner's own message is quoted whole, not cut at 60 characters."""
    import importlib

    export = getattr(importlib.import_module(f"netplanner.export.{suffix}_exporter"),
                     f"export_{suffix}")
    out = io.BytesIO()
    Image.new("1", (UNDERLAY_MAX_SIDE_PX + 1, 10)).save(out, "PNG")
    plan = _plan_with_picture(base64.b64encode(out.getvalue()).decode())
    with pytest.raises(ExportError) as excinfo:
        export(plan, tmp_path / f"out.{suffix}")
    limit = f"{UNDERLAY_MAX_SIDE_PX}x{UNDERLAY_MAX_SIDE_PX} limit"
    assert (f"the underlay 'floor.png' could not be drawn: it is {UNDERLAY_MAX_SIDE_PX + 1}x10 "
            f"pixels, over the {limit}. Delete it from the canvas (and import the picture "
            "again if you still need it), then export") in str(excinfo.value)


def _png_with_a_damaged_chunk() -> bytes:
    """A PNG whose image data is scrambled, with a checksum to match, so
    it opens and then fails as its pixels are decoded."""
    import zlib

    data = _png()
    at = data.index(b"IDAT")
    length = int.from_bytes(data[at - 4:at], "big")
    body = bytes(b ^ 0x55 for b in data[at + 4:at + 4 + length])
    crc = zlib.crc32(b"IDAT" + body).to_bytes(4, "big")
    return data[:at + 4] + body + crc + data[at + 8 + length:]


@pytest.mark.parametrize("suffix", ["pdf", "png"])
@pytest.mark.parametrize("data", [
    base64.b64encode(b"not a picture at all").decode(),  # UnidentifiedImageError
    base64.b64encode(_png()[:60]).decode(),  # a PNG cut short
    base64.b64encode(_png_with_a_damaged_chunk()).decode(),
    "not base64!",
])
def test_a_damaged_underlay_is_reported_as_the_picture_not_the_path(tmp_path, suffix, data):
    import importlib

    export = getattr(importlib.import_module(f"netplanner.export.{suffix}_exporter"),
                     f"export_{suffix}")
    path = tmp_path / f"out.{suffix}"
    with _netplanner_log() as records, pytest.raises(ExportError) as excinfo:
        export(_plan_with_picture(data), path)
    error = excinfo.value
    text = str(error)
    assert "the underlay 'floor.png' could not be drawn: it could not be decoded" in text
    assert str(path) not in text and "Could not write" not in text
    assert error.__cause__ is None and error.__context__ is None
    errors = [r for r in records if r.levelno >= logging.ERROR]
    assert errors and all(r.exc_info is None for r in errors)
    assert "stopped" in errors[0].getMessage()
    assert str(path) not in errors[0].getMessage().split("\n")[0]


# --------------------------------------------------------- chained frames
# Error texts held apart from the lines that raise them: the frames quote
# those lines of code, never the texts.
_FIRST_ERROR = "MARKER-first " + NAME
_SECOND_ERROR = "MARKER-second " + NAME


def test_failure_frames_list_the_frames_of_a_chained_error():
    def inner():
        raise KeyError(_FIRST_ERROR)

    def outer():
        try:
            inner()
        except KeyError as exc:
            raise ValueError(_SECOND_ERROR) from exc

    with pytest.raises(ValueError) as excinfo:
        outer()
    frames = failure_frames(excinfo.value)
    first, second = frames.split("\n-- the error above led to this one --\n")
    assert "in inner" in first and "in outer" in second
    assert first.startswith("Traceback (most recent call last; error text left out):")
    assert second.startswith("Traceback (most recent call last; error text left out):")
    assert "MARKER-first" not in frames and "MARKER-second" not in frames


def test_failure_frames_follow_an_error_raised_while_handling_another():
    try:
        try:
            raise OSError(_FIRST_ERROR)
        except OSError:
            raise RuntimeError(_SECOND_ERROR)  # noqa: B904
    except RuntimeError as exc:
        frames = failure_frames(exc)
    assert frames.count("Traceback (most recent call last") == 2
    assert "MARKER-first" not in frames and "MARKER-second" not in frames


def test_failure_frames_of_a_lone_error_have_no_separator():
    try:
        raise ValueError(NAME)
    except ValueError as exc:
        frames = failure_frames(exc)
    assert "led to this one" not in frames and frames.count("Traceback") == 1


def test_reason_keeps_the_start_of_a_foreign_error():
    text = reason(TypeError("got an unexpected keyword argument " + repr(NAME)))
    # The error's text holds repr(NAME), so its backslashes show doubled.
    assert text.startswith("TypeError: 'got an unexpected keyword argument \\'\\\\r\\\\n")
    assert text.endswith("…'") and "\n" not in text


def test_reason_quotes_a_foreign_error_as_shown_does():
    # A quote and a backslash inside are escaped, so the text can't
    # close its own quotes early or pass itself off as an escape.
    assert reason(KeyError("a' (also 'b")) == "KeyError: '\"a\\' (also \\'b\"'"
    assert reason(ValueError("C:\\n")) == "ValueError: 'C:\\\\n'"
    # Cut at the end, within REASON_LIMIT, between whole escapes.
    for text in ("\\" * 100, "'" * 100, "x" + "\x1b" * 100):
        quoted = reason(ValueError(text))
        assert len(quoted) <= len("ValueError: ") + 60
        assert quoted.endswith("…'")
        body = quoted[len("ValueError: '"):-len("…'")]
        assert body.replace("\\\\", "").replace("\\'", "").replace("\\x1b", "").count("\\") == 0


# ------------------------------------------------- module text, titles
def test_module_text_in_a_link_ends_message_is_escaped():
    lr, er = _module("/10GBASE-LR"), _module("/10GBASE-ER")
    lr.standard, er.standard = "LR\x1b[31m" + "x" * 200, "ER\u202e" + "y" * 200
    plan = _pair("sw", Interface(name="a", transceiver=lr), Interface(name="b", transceiver=er))
    (message,) = [i.message for i in validate(plan) if "interoperate" in i.message]
    _assert_short(message, 400)
    assert "LR\\x1b[31m" in message and "ER\\u202e" in message
    lr.media = "copper"  # different media: the labels instead
    (message,) = [i.message for i in validate(plan) if "different media" in i.message]
    _assert_short(message, 400)
    assert "\u202e" not in message


def test_window_titles_name_things_short(app, controller):
    from netplanner.gui.config_viewer import ConfigViewerDialog
    from netplanner.gui.dialogs import DevicePropertiesDialog
    from netplanner.gui.main_window import MainWindow

    device = Device(name=NAME, device_type=DeviceType.SWITCH)
    config = ConfigFile(filename=NAME, content="hostname sw1\n")
    device.configs.append(config)
    dialog = DevicePropertiesDialog(device)
    viewer = ConfigViewerDialog(config, NAME)
    controller.plan.name = NAME
    window = MainWindow(controller)
    window._update_title()
    try:
        for title in (dialog.windowTitle(), viewer.windowTitle(), window.windowTitle()):
            _assert_short(title, 200)
        assert DevicePropertiesDialog(
            Device(name="core-sw1", device_type=DeviceType.SWITCH)
        ).windowTitle() == "Properties — core-sw1"
    finally:
        for widget in (dialog, viewer, window):
            widget.deleteLater()


# ------------------------------------------------------ catch-all dialogs
def test_the_menu_guard_quotes_an_error_short(app, controller):
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)

    def failing():
        raise RuntimeError("cannot do it: " + NAME)

    with patch.object(PlainMessageBox, "critical") as critical:
        window._guarded(failing)()
    text = critical.call_args.args[2]
    # The first line only: the \r shows escaped, and nothing after the \n.
    assert text.startswith("That action failed:\n\nRuntimeError: cannot do it: \\r\n\n")
    _assert_short(text.split("\n\n")[1], 200)
    window.deleteLater()


def test_the_unhandled_error_dialog_quotes_an_error_short(app):
    import netplanner.main as main_mod

    try:
        raise RuntimeError("canvas failed: " + NAME)
    except RuntimeError as exc:
        exc_info = (type(exc), exc, exc.__traceback__)
    with patch("netplanner.gui.qtutil.PlainMessageBox.critical") as critical:
        main_mod._report_unhandled(*exc_info)
    _assert_short(critical.call_args.args[2].split("\n\n")[1], 200)


def test_netplanner_messages_get_room_for_their_reason():
    from netplanner.errors import PersistenceError, error_text

    own = PersistenceError("Could not load plan id='x' from " + "/d" * 150 + ": the reason")
    assert error_text(own).endswith(": the reason")
    assert len(error_text(RuntimeError("y" * 1000))) == 160


def test_an_exported_path_reads_in_full_as_everywhere_else(app, controller):
    from netplanner.gui.main_window import MainWindow

    window = MainWindow(controller)
    path = "/srv/plans/" + "/".join(f"level-{n:02d}" for n in range(16)) + "/out.pdf"
    assert 150 < len(path) <= 200
    with (
        patch("netplanner.gui.main_window.QFileDialog.getSaveFileName",
              return_value=(path, "")),
        patch.object(controller, "export_to_pdf"),
    ):
        window._export_pdf()
    assert window.statusBar().currentMessage() == f"Exported {path}"
    window.deleteLater()


@pytest.mark.parametrize("error", [SyntaxError("broken PNG file"), EOFError()])
def test_pillows_other_decode_errors_are_reported_as_the_picture(tmp_path, error):
    """Pillow's decoders raise SyntaxError for some corrupt files and
    EOFError for some that end early, outside its OSError family."""
    from netplanner.export.png_exporter import export_png

    plan = _plan_with_picture(base64.b64encode(_png()).decode())
    with (
        patch("netplanner.export.underlays.Image.open", side_effect=error),
        pytest.raises(ExportError) as excinfo,
    ):
        export_png(plan, tmp_path / "out.png")
    assert (f"the underlay 'floor.png' could not be drawn: it could not be decoded "
            f"({type(error).__name__}). Delete it") in str(excinfo.value)
    assert excinfo.value.__context__ is None


# ------------------------------------------------------------ database
_DB_DIR = "/".join(["db\r\n\x1b[31mINFO netplanner fake line", *["d" * 100] * 3])


def test_a_database_that_cant_be_opened_is_named_short(tmp_path):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.db import make_engine

    path = tmp_path / _DB_DIR / "plans.db"  # the folder doesn't exist
    with _netplanner_log() as records, pytest.raises(PersistenceError) as excinfo:
        make_engine(path)
    message = str(excinfo.value)
    assert message.startswith("Could not open the database ")
    assert "\r" not in message and "\x1b" not in message
    assert "/".join(["d" * 100] * 3) not in message
    _assert_paths_escaped(records)


def test_a_database_that_cant_be_updated_is_named_short(tmp_path):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.db import make_engine

    folder = tmp_path / _DB_DIR
    folder.mkdir(parents=True)
    with (
        _netplanner_log() as records,
        patch("netplanner.persistence.db._add_missing_columns",
              side_effect=PersistenceError("needs a new column")),
        pytest.raises(PersistenceError),
    ):
        make_engine(folder / "plans.db")
    assert any("Could not update the database at" in r.getMessage() for r in records)
    _assert_paths_escaped(records)
