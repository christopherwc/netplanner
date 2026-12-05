"""Application controller.

The single entry point the GUI talks to. Owns the current plan, the
command stack, and access to persistence and export subsystems. Keeps
Qt out of the core layers.
"""

from __future__ import annotations

import base64
import codecs
import ipaddress
import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from pathlib import Path as _Path
from typing import NamedTuple

from netplanner.app.commands import (
    AddDeviceCommand,
    AddLinkCommand,
    AddSiteCommand,
    AddTextBoxCommand,
    AddUnderlayCommand,
    AutoLayoutCommand,
    CommandStack,
    DeleteDeviceCommand,
    DeleteLinkCommand,
    DeleteSiteCommand,
    DeleteTextBoxCommand,
    DeleteUnderlayCommand,
    EditConfigsCommand,
    EditDevicePropertiesCommand,
    EditInterfacesCommand,
    EditLinkCommand,
    EditSiteCommand,
    EditTextBoxCommand,
    EditUnderlayCommand,
    MoveDeviceCommand,
    MoveTextBoxCommand,
    RenameDeviceCommand,
    RenamePlanCommand,
    SetSiteGeometryCommand,
    SetSubnetsCommand,
    SetUnderlayGeometryCommand,
    SetUnderlaysLockedCommand,
)
from netplanner.app.validation import Issue, validate
from netplanner.domain.catalog import DeviceTemplate, find_template
from netplanner.domain.entities import (
    Component,
    ConfigFile,
    Device,
    DeviceStatus,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Site,
    Subnet,
    TextBox,
    Underlay,
    detect_config_format,
    device_name_key,
    negotiated_speed_mbps,
)
from netplanner.domain.interfaces import default_interfaces
from netplanner.domain.layout import auto_layout, seat_offsets
from netplanner.domain.model import NetworkPlan
from netplanner.errors import ConfigImportError, IdConflictError, PlanExistsError
from netplanner.export.nodecard import build_card
from netplanner.export.pdf_exporter import export_pdf
from netplanner.export.png_exporter import export_png
from netplanner.persistence.checks import os_reason, path_text, shown
from netplanner.persistence.project_file import load_project, save_project
from netplanner.persistence.repository import PlanRepository, StoredPlan

logger = logging.getLogger(__name__)

# What import_project and adopt_plan do when the plan is already stored:
# refuse so the caller can ask, save over it, or import a copy beside it.
IMPORT_MODES = ("new", "replace", "copy")

# A device running-config is kilobytes; the largest realistic export —
# a chassis switch with full ACLs — is low single-digit megabytes. The
# content is held in memory and copied into every undo snapshot, so the
# ceiling is deliberately close to reality rather than generous.
MAX_CONFIG_BYTES = 16 * 1024 * 1024
# A config is text, and a file picked by mistake (an image, an archive, a
# firmware blob) would otherwise be stored as a plain-text config and travel
# in every saved and exported plan. Files that open with a known binary
# signature are refused outright; any other file is refused when more than
# this share of its characters are control characters or bytes that don't
# decode as UTF-8, which compressed data and erased flash far exceed and
# configs (telnet captures with CR NUL, descriptions in GBK or cp1251) stay
# under. Text written entirely in a legacy code page can cross it; the
# message then says to save it as UTF-8, which it needs anyway to be
# readable. Trailing padding (NUL, 0xFF or ^Z, to fill a flash block or an
# XMODEM packet) is left out of the count, not out of the content.
MAX_NON_TEXT_SHARE = 0.40
# Control characters a config or terminal capture may hold: whitespace,
# ESC (colour codes), backspace (an erased --More-- prompt), BEL, and ETX
# (the ^C that delimits a Cisco banner).
_TEXT_CONTROLS = frozenset("\t\n\r\f\v\x1b\x08\x07\x03")
_BINARY_SIGNATURES = (
    b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"%PDF-", b"PK\x03\x04", b"\x1f\x8b",
    b"BZh", b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c", b"\x7fELF",
    b"SQLite format 3\x00",
)
_PADDING = b"\x00\xff\x1a"
_PADDING_CHARS = "\x00\ufffd\x1a"  # how that padding decodes
_PADDING_BYTES_FF = b"\xff"  # the one padding byte UTF-8 can't decode
_BOMS = (
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
)


class _Replaced(threading.local):
    """How many invalid sequences the current decode replaced."""

    count = 0


_REPLACED = _Replaced()
_COUNTED_REPLACE = "netplanner.counted-replace"


def _counted_replace(exc: UnicodeError) -> tuple[str, int]:
    """The "replace" error handler, counting as it goes: one U+FFFD per
    invalid sequence, resuming where "replace" resumes."""
    if not isinstance(exc, UnicodeDecodeError):  # registered for decoding only
        raise exc
    _REPLACED.count += 1
    return "\ufffd", exc.end


codecs.register_error(_COUNTED_REPLACE, _counted_replace)


class _Decoded(NamedTuple):
    text: str
    encoding: str  # as a user knows it: "UTF-8", "UTF-16"
    replaced: int  # invalid sequences replaced with U+FFFD


def _decode_config(raw: bytes) -> _Decoded:
    """Decode a config's bytes, never raising: by its byte-order mark if it
    has one (Windows tools write UTF-16 with one), else as UTF-8 with a
    stray invalid byte replaced rather than fatal, and counted, so the
    import can say the text was changed (#202)."""
    encoding = next((enc for bom, enc in _BOMS if raw.startswith(bom)), "utf-8")
    _REPLACED.count = 0
    text = raw.decode(encoding, errors=_COUNTED_REPLACE)
    replaced = _REPLACED.count
    if encoding == "utf-8" and raw.endswith(_PADDING_BYTES_FF):
        # Trailing 0xFF flash padding isn't text that was changed: it
        # decodes to U+FFFD, but _looks_binary already lets it through as
        # padding, so it isn't counted either (review, #202).
        _REPLACED.count = 0
        raw.rstrip(_PADDING).decode(encoding, errors=_COUNTED_REPLACE)
        replaced = _REPLACED.count
    label = encoding.removesuffix("-sig").upper()
    return _Decoded(text, label, replaced)


class ConfigRead(NamedTuple):
    """A config read from disk, and what the user should hear about it."""

    config: ConfigFile
    note: str | None  # e.g. that invalid bytes were replaced; None if nothing


def _looks_binary(raw: bytes, text: str) -> bool:
    """True when a file can't be a config, whatever its vendor."""
    if raw.startswith(_BINARY_SIGNATURES):
        return True
    if raw and not raw.rstrip(_PADDING):
        return True  # nothing but padding
    text = text.rstrip(_PADDING_CHARS)
    non_text = sum(
        1 for ch in text
        if ch == "\ufffd" or (ch < " " and ch not in _TEXT_CONTROLS) or ch == "\x7f"
    )
    return non_text > len(text) * MAX_NON_TEXT_SHARE



def _carry_subnets(
    old: list[Interface], new: list[Interface], subnets: dict[str, Subnet]
) -> list[Interface]:
    """`new`, each port keeping its subnet while its IP still fits (#188).

    The properties dialog doesn't carry subnet_id, and config sync or a
    hand edit can move a port's IP out of its subnet. So a port's
    assignment, the one it comes with or else the one it had in `old`
    (matched by interface id), is kept when the port has no IP or its
    address lies in the subnet, and dropped when the address lies
    elsewhere, the subnet is gone, or the port is a terminal, which takes
    no IP. A subnet whose stored CIDR doesn't parse can't be checked, so
    the assignment stands. Only the address is compared, not the prefix
    length. A port that had no subnet isn't given one: subnets may
    overlap, so choosing is the user's call.
    """
    old_by_id = {iface.id: iface for iface in old}
    result: list[Interface] = []
    for iface in new:
        previous = old_by_id.get(iface.id)
        subnet_id = iface.subnet_id or (previous.subnet_id if previous else None)
        subnet = subnets.get(subnet_id) if subnet_id else None
        keep = subnet is not None and not iface.terminal and _in_subnet(iface.ip_address, subnet)
        wanted = subnet.id if keep and subnet is not None else None
        if iface.subnet_id != wanted:
            iface = replace(iface, subnet_id=wanted)
        result.append(iface)
    return result


def _in_subnet(ip_address: str | None, subnet: Subnet) -> bool:
    """Whether a port's IP (CIDR or bare, or none) fits `subnet`: no IP
    contradicts nothing; one that doesn't parse or lies elsewhere does. A
    subnet whose CIDR doesn't parse can't contradict it either."""
    if not ip_address:
        return True
    try:
        network = ipaddress.ip_network(subnet.cidr, strict=False)
    except ValueError:
        return True
    try:
        return ipaddress.ip_interface(ip_address).ip in network
    except ValueError:
        return False


class AppController:
    def __init__(self, repository: PlanRepository | None = None):
        self.repository = repository or PlanRepository()
        self.plan = NetworkPlan()
        # Called whenever what can be undone or redone may have changed:
        # after each push, undo and redo, and when a new plan, an opened
        # one or an import replaces the history.
        self.on_commands_changed: Callable[[], None] | None = None
        self.commands = CommandStack()
        # Active VLAN highlight; exports mirror what the canvas shows.
        self.vlan_filter: set[int] = set()

    @property
    def commands(self) -> CommandStack:
        """The plan's undo history."""
        return self._commands

    @commands.setter
    def commands(self, stack: CommandStack) -> None:
        stack.on_change = self._commands_changed
        self._commands = stack
        self._commands_changed()

    def _commands_changed(self) -> None:
        if self.on_commands_changed is not None:
            self.on_commands_changed()

    def close(self) -> None:
        """Release the repository's database handles on shutdown."""
        self.repository.close()

    # ------------------------------------------------------------ plan edits
    def add_device(self, name: str, device_type: DeviceType, x: float, y: float) -> Device:
        """Create a device at (x, y) with its type's default interfaces (undoable)."""
        logger.info("Adding device %s (%s) at (%.0f, %.0f)",
                    shown(name), device_type.value, x, y)
        device = Device(
            name=name,
            device_type=device_type,
            x=x,
            y=y,
            interfaces=default_interfaces(device_type),
        )
        self.commands.push(AddDeviceCommand(self.plan, device))
        return device

    def add_device_from_template(self, template: DeviceTemplate, x: float, y: float) -> Device:
        """Place a vendor model with its real ports, auto-named by its type (undoable).

        The template's one-line spec goes into the notes, so the card
        says what the box is without opening it.
        """
        name = self.next_device_name(template.device_type)
        logger.info("Adding device %s from template %s at (%.0f, %.0f)",
                    shown(name), template.key, x, y)
        device = Device(
            name=name,
            device_type=template.device_type,
            x=x,
            y=y,
            manufacturer=template.manufacturer,
            device_model=template.model,
            notes=template.summary,
            interfaces=template.build_interfaces(),
        )
        self.commands.push(AddDeviceCommand(self.plan, device))
        return device

    def add_node(self, enclosure_id: str, template: DeviceTemplate, bay: str) -> Device:
        """Seat a compute node from `template` in an enclosure's `bay` (undoable).

        The node is a device of its own, placed in a row under its
        enclosure in bay order so a full frame reads left to right.
        """
        enclosure = self.plan.get_device(enclosure_id)
        if enclosure is None:
            raise ValueError(f"no enclosure with id {shown(enclosure_id)}")
        device = Device(
            name=self.next_device_name(template.device_type),
            device_type=template.device_type,
            manufacturer=template.manufacturer,
            device_model=template.model,
            notes=template.summary,
            interfaces=template.build_interfaces(),
            enclosure_id=enclosure_id,
            enclosure_bay=bay,
        )
        # The seat auto layout would give it: its bay's, or the first free
        # one for a bay the template doesn't list, with rows spaced for the
        # tallest node in the frame.
        cards = {d.id: build_card(d, plan=self.plan)
                 for d in (enclosure, *self.plan.nodes_in(enclosure_id))}
        cards[device.id] = build_card(device)
        dx, dy = seat_offsets(
            enclosure, [*self.plan.nodes_in(enclosure_id), device],
            lambda device_id: (cards[device_id].width, cards[device_id].height),
        )[device.id]
        device.x, device.y = enclosure.x + dx, enclosure.y + dy
        logger.info("Seating %s (%s) in %s of %s",
                    shown(device.name), template.key, shown(bay), shown(enclosure.name))
        self.commands.push(AddDeviceCommand(self.plan, device))
        return device

    def free_bays(self, enclosure_id: str) -> list[str]:
        """An enclosure's bays that no node occupies, in order."""
        enclosure = self.plan.get_device(enclosure_id)
        host = (
            find_template(f"{enclosure.manufacturer}/{enclosure.device_model}")
            if enclosure else None
        )
        if host is None:
            return []
        used = {d.enclosure_bay for d in self.plan.nodes_in(enclosure_id)}
        return [b for b in host.node_bays if b not in used]

    def next_device_name(self, device_type: DeviceType) -> str:
        """Generate the next free auto-name for a type (rtr1, sw2, fw1, ...)."""
        from netplanner.export.styles import style_for

        prefix = style_for(device_type).name_prefix
        taken = {device_name_key(d.name) for d in self.plan.devices}
        n = 1
        while device_name_key(f"{prefix}{n}") in taken:
            n += 1
        return f"{prefix}{n}"

    def add_link(
        self,
        a_device_id: str,
        b_device_id: str,
        link_type: LinkType = LinkType.ETHERNET,
        label: str = "",
        a_interface_id: str | None = None,
        b_interface_id: str | None = None,
    ) -> Link:
        """Create a link between two devices (undoable).

        Interface ids are optional: links can exist without port
        assignments, e.g. quick sketches or imported plans.

        Bandwidth is derived from the two ports' rates: the slower end
        wins when both are known, since that is what the link actually
        carries, and one known end is enough on its own. The link tracks
        its ports (bandwidth_auto), so a later edit to either port's
        rate recomputes it; the link dialog can set a figure by hand,
        which stops the tracking.
        """
        link = Link(
            a_device_id=a_device_id,
            b_device_id=b_device_id,
            link_type=link_type,
            label=label,
            a_interface_id=a_interface_id,
            b_interface_id=b_interface_id,
            bandwidth_mbps=self.derived_link_speed(
                a_device_id, a_interface_id, b_device_id, b_interface_id
            ),
        )
        self.commands.push(AddLinkCommand(self.plan, link))
        return link

    # -------------------------------------------------------------- interfaces
    def used_interface_ids(self) -> set[str]:
        """Ids of every interface currently occupied by a link endpoint."""
        used: set[str] = set()
        for link in self.plan.links:
            if link.a_interface_id:
                used.add(link.a_interface_id)
            if link.b_interface_id:
                used.add(link.b_interface_id)
        return used

    def free_interfaces(self, device_id: str) -> list[Interface]:
        """Interfaces on a device not yet used by any link (for the port picker)."""
        device = self.plan.get_device(device_id)
        if device is None:
            return []
        used = self.used_interface_ids()
        return [i for i in device.interfaces if i.id not in used]

    def edit_interfaces(self, device_id: str, new_interfaces: list[Interface]) -> None:
        """Replace a device's interface list wholesale (undoable).

        Every auto-tracking link in the plan then follows its ports'
        rates, as after a properties edit; undo restores the figures.
        Each port keeps its subnet while its IP fits, as there (#188).
        """
        device = self.plan.get_device(device_id)
        old = device.interfaces if device is not None else []
        new_interfaces = _carry_subnets(old, new_interfaces, self.plan.subnets)
        self.commands.push(EditInterfacesCommand(self.plan, device_id, new_interfaces))

    def edit_device_properties(
        self,
        device_id: str,
        device_model: str,
        loopback_ip: str | None,
        notes: str,
        native_vlan: int,
        status: DeviceStatus,
        new_interfaces: list[Interface],
        *,
        manufacturer: str | None = None,
        components: list[Component] | None = None,
    ) -> None:
        """Update model, loopback IP, notes, native VLAN, status, and
        interfaces as one undo step. `manufacturer` is left unchanged
        when not given."""
        device = self.plan.get_device(device_id)
        if device is not None:
            new_interfaces = _carry_subnets(device.interfaces, new_interfaces, self.plan.subnets)
        self.commands.push(
            EditDevicePropertiesCommand(
                self.plan, device_id, device_model, loopback_ip, notes,
                native_vlan, status, new_interfaces, manufacturer=manufacturer,
                components=components,
            )
        )

    def interface_name(self, device_id: str, interface_id: str | None) -> str:
        """Resolve an interface id to its display name; "" when unset/missing."""
        if not interface_id:
            return ""
        device = self.plan.get_device(device_id)
        if device is None:
            return ""
        iface = next((i for i in device.interfaces if i.id == interface_id), None)
        return iface.name if iface else ""

    def device_name_taken(self, name: str, except_id: str | None = None) -> bool:
        """True if a device other than `except_id` already has `name`, as
        device_name_key compares names."""
        key = device_name_key(name)
        return any(
            d.id != except_id and device_name_key(d.name) == key for d in self.plan.devices
        )

    def rename_device(self, device_id: str, new_name: str) -> None:
        """Rename a device (undoable)."""
        self.commands.push(RenameDeviceCommand(self.plan, device_id, new_name))

    def set_vlan_filter(self, vlan_ids: set[int]) -> None:
        """Set the VLAN highlight used by the canvas and by exports."""
        self.vlan_filter = set(vlan_ids)

    def vlan_usage(self):
        """Every VLAN in use across the plan, for the legend."""
        from netplanner.export.vlans import plan_vlan_usage

        return plan_vlan_usage(self.plan)

    def rename_plan(self, new_name: str) -> None:
        """Rename the plan (undoable). Empty names fall back to the default."""
        name = new_name.strip() or "Untitled plan"
        command = RenamePlanCommand(self.plan, name)
        if not command.changes_nothing():  # the stack drops it otherwise (#161)
            logger.info("Renaming plan %s -> %s", shown(self.plan.name), shown(name))
        self.commands.push(command)

    # ----------------------------------------------------------------- sites
    def add_site(self, name: str, x: float, y: float, **kwargs) -> Site:
        """Place a site box at the given canvas position (undoable)."""
        site = Site(name=name, x=x, y=y, **kwargs)
        logger.info("Adding site %s at (%.0f, %.0f)", shown(name), x, y)
        self.commands.push(AddSiteCommand(self.plan, site))
        return site

    def set_site_geometry(
        self, site_id: str, x: float, y: float, width: float, height: float
    ) -> None:
        """Move or resize a site box (undoable)."""
        self.commands.push(
            SetSiteGeometryCommand(self.plan, site_id, x, y, width, height)
        )

    def edit_site(self, site_id: str, name: str, notes: str, color: str) -> None:
        """Update a site's name, notes and color (one undo step)."""
        self.commands.push(EditSiteCommand(self.plan, site_id, name, notes, color))

    def delete_site(self, site_id: str) -> None:
        """Remove a site box, leaving the devices inside it in place."""
        logger.info("Deleting site id=%s", shown(site_id))
        self.commands.push(DeleteSiteCommand(self.plan, site_id))

    def devices_in_site(self, site_id: str) -> list[Device]:
        """Devices positioned inside a site's box."""
        return self.plan.devices_in_site(site_id)

    # ------------------------------------------------------------ underlays
    def add_underlay(
        self, name: str, image_png: bytes, x: float, y: float, width: float, height: float
    ) -> Underlay:
        """Place an imported drawing behind the diagram (undoable).

        `image_png` is already-normalized PNG data: rasterizing a PDF
        and capping an image's size need Qt, so that happens in the GUI
        layer (gui/underlay_import.py) and this layer stays Qt-free.
        """
        underlay = Underlay(
            image_png_b64=base64.b64encode(image_png).decode("ascii"),
            name=name, x=x, y=y, width=width, height=height,
        )
        logger.info(
            "Adding underlay %s (%d bytes) at (%.0f, %.0f) size %.0fx%.0f",
            shown(name), len(image_png), x, y, width, height,
        )
        self.commands.push(AddUnderlayCommand(self.plan, underlay))
        return underlay

    def set_underlay_geometry(
        self, underlay_id: str, x: float, y: float, width: float, height: float
    ) -> None:
        """Move or resize an underlay (undoable)."""
        self.commands.push(
            SetUnderlayGeometryCommand(self.plan, underlay_id, x, y, width, height)
        )

    def edit_underlay(self, underlay_id: str, opacity: float, locked: bool) -> None:
        """Change an underlay's opacity and lock state (one undo step)."""
        opacity = min(1.0, max(0.05, opacity))  # fully transparent would be lost
        self.commands.push(EditUnderlayCommand(self.plan, underlay_id, opacity, locked))

    def set_underlays_locked(self, locked: bool) -> None:
        """Lock or unlock every underlay (one undo step)."""
        self.commands.push(SetUnderlaysLockedCommand(self.plan, locked))

    def delete_underlay(self, underlay_id: str) -> None:
        """Remove an underlay; nothing drawn over it moves."""
        logger.info("Deleting underlay id=%s", shown(underlay_id))
        self.commands.push(DeleteUnderlayCommand(self.plan, underlay_id))

    # ------------------------------------------------------------- textboxes
    def add_textbox(self, text: str, x: float, y: float, **kwargs) -> TextBox:
        """Place a text annotation at the given canvas position (undoable)."""
        box = TextBox(text=text, x=x, y=y, **kwargs)
        logger.info("Adding text box at (%.0f, %.0f): %s", x, y, shown(text, 40))
        self.commands.push(AddTextBoxCommand(self.plan, box))
        return box

    def move_textbox(self, textbox_id: str, x: float, y: float) -> None:
        """Reposition a text annotation (undoable)."""
        self.commands.push(MoveTextBoxCommand(self.plan, textbox_id, x, y))

    def edit_textbox(
        self,
        textbox_id: str,
        text: str,
        font_size: float,
        bold: bool,
        color: str,
        width: float,
    ) -> None:
        """Update a text annotation's content and formatting (one undo step)."""
        self.commands.push(
            EditTextBoxCommand(self.plan, textbox_id, text, font_size, bold, color, width)
        )

    def delete_textbox(self, textbox_id: str) -> None:
        """Remove a text annotation (undoable)."""
        logger.info("Deleting text box id=%s", shown(textbox_id))
        self.commands.push(DeleteTextBoxCommand(self.plan, textbox_id))

    # ----------------------------------------------------------- config files
    def edit_configs(self, device_id: str, new_configs: list[ConfigFile]) -> None:
        """Replace a device's attached config files (undoable)."""
        self.commands.push(EditConfigsCommand(self.plan, device_id, new_configs))

    @staticmethod
    def read_config_file(path: _Path) -> ConfigFile:
        """Load a config from disk into an unattached ConfigFile, as
        read_config does, without its note: a caller that shows the user
        an import should use read_config, or replaced bytes go unsaid."""
        return AppController.read_config(path).config

    @staticmethod
    def read_config(path: _Path) -> ConfigRead:
        """Load a config from disk into an unattached ConfigFile.

        The note says when invalid bytes were replaced, naming the file
        and the count: the stored text then differs from the file, which
        matters for a config that will be read back or compared.

        Decoded by its byte-order mark, else as UTF-8 with replacement so
        a stray non-UTF-8 byte in a vendor export can't raise (see
        _decode_config); the format is guessed from the contents and can
        be overridden in the dialog. A file that isn't text at all (see
        _looks_binary) is refused.

        Size is checked before the read, because the content is held in
        memory, copied into every undo snapshot, and written into the
        plan. A running-config is kilobytes; anything at the limit is a
        file picked by mistake, and saying so beats an OOM.
        """
        try:
            size = path.stat().st_size
            if size > MAX_CONFIG_BYTES:
                # Logged here, where the refusal is decided, as each
                # refusal is; the dialog records only that it skipped it.
                logger.warning("Config import refused %s: %d bytes, over the %d-byte limit",
                               path_text(path), size, MAX_CONFIG_BYTES)
                raise ConfigImportError(
                    f"Config file {path_text(path)} is {size} bytes, over the "
                    f"{MAX_CONFIG_BYTES}-byte limit for an attached config"
                )
            raw = path.read_bytes()
        except OSError as exc:
            # One line, as the other refusals are: the reason is the
            # whole story, so no traceback (review, #202).
            logger.warning("Config import failed reading %s: %s", path_text(path),
                           os_reason(exc))
            raise ConfigImportError(
                f"Could not read config file {path_text(path)}: {os_reason(exc)}"
            ) from exc
        text, encoding, replaced = _decode_config(raw)
        if _looks_binary(raw, text):
            # The one record of the refusal; the dialog notes only that it
            # skipped the file (#202: each failure is logged once).
            logger.warning("Config import refused %s: not a text file", path_text(path))
            raise ConfigImportError(
                f"{path_text(path.name)} doesn't look like a text file, so it can't be a "
                "device config. If it is one, save it as UTF-8 text and import "
                "it again."
            )
        detected = detect_config_format(text, path.name.lower())
        logger.info(
            "Imported config %s (%d bytes, detected format: %s)",
            path_text(path), len(raw), detected.value,
        )
        note = None
        if replaced:
            logger.warning("Config %s: replaced %d invalid %s sequence(s)",
                           path_text(path), replaced, encoding)
            what, verb = (("sequence that isn't", "was") if replaced == 1
                          else ("sequences that aren't", "were"))
            # Only a file read as UTF-8 for want of a byte-order mark can
            # be in another encoding; one with a mark is cut short or
            # damaged instead.
            why = ("The file may be in another encoding (Latin-1, say)"
                   if encoding == "UTF-8" else "The file may be cut short or damaged")
            note = (
                f"{path_text(path.name)}: {replaced} byte {what} valid "
                f"{encoding} {verb} replaced with \ufffd. {why}; if the exact text "
                "matters, save it as UTF-8 and import it again."
            )
        config = ConfigFile(
            filename=path.name,
            content=text,
            config_format=detected,
            source_path=str(path),
        )
        return ConfigRead(config, note)

    def delete_device(self, device_id: str) -> None:
        """Delete a device and its attached links (undoable as one step)."""
        device = self.plan.get_device(device_id)
        logger.info(
            "Deleting device %s (id=%s) with %d attached link(s)",
            shown(device.name) if device else "?", shown(device_id),
            len(self.links_for_device(device_id)),
        )
        self.commands.push(DeleteDeviceCommand(self.plan, device_id))

    def derived_link_speed(
        self,
        a_device_id: str,
        a_interface_id: str | None,
        b_device_id: str,
        b_interface_id: str | None,
    ) -> float | None:
        """Speed a link would run at, from its two interfaces' line rates."""
        return negotiated_speed_mbps(
            self.plan.interface_for(a_device_id, a_interface_id),
            self.plan.interface_for(b_device_id, b_interface_id),
        )

    def link_derived_speed(self, link: Link) -> float | None:
        """Speed an existing link would run at, given its current ports."""
        return self.derived_link_speed(
            link.a_device_id, link.a_interface_id,
            link.b_device_id, link.b_interface_id,
        )

    def edit_link(
        self,
        link_id: str,
        label: str,
        link_type: LinkType,
        bandwidth_mbps: float | None,
        bandwidth_auto: bool = False,
        *,
        cable: str | None = None,
        length_m: float | None = None,
    ) -> None:
        """Update a link's label, media type, bandwidth and cable run (one undo step).

        `bandwidth_auto` records whether the speed should keep tracking
        the interfaces. The link dialog clears it when the user unticks
        tracking, so a later port change can't overwrite a real measured
        rate.
        """
        command = EditLinkCommand(
            self.plan, link_id, label, link_type, bandwidth_mbps, bandwidth_auto,
            cable=cable, length_m=length_m,
        )
        if not command.changes_nothing():  # the stack drops it otherwise (#161)
            logger.info(
                "Editing link id=%s (label=%s, type=%s, auto_speed=%s, cable=%s, length=%s)",
                shown(link_id), shown(label), link_type.value, bandwidth_auto,
                shown(cable, 40), length_m,
            )
        self.commands.push(command)

    def delete_link(self, link: Link) -> None:
        """Delete a single link, leaving both devices in place (undoable)."""
        logger.info(
            "Deleting link id=%s (%s <-> %s)",
            shown(link.id), shown(link.a_device_id), shown(link.b_device_id),
        )
        self.commands.push(DeleteLinkCommand(self.plan, link))

    def links_for_device(self, device_id: str) -> list[Link]:
        """Every link with this device at either end (used for delete prompts)."""
        return [
            link
            for link in self.plan.links
            if device_id in (link.a_device_id, link.b_device_id)
        ]

    def move_device(self, device_id: str, x: float, y: float) -> None:
        self.commands.push(MoveDeviceCommand(self.plan, device_id, x, y))

    def undo(self) -> None:
        """Undo the most recent plan mutation."""
        self.commands.undo()

    def redo(self) -> None:
        """Re-apply the most recently undone mutation."""
        self.commands.redo()

    def run_auto_layout(self, algorithm: str = "spring") -> None:
        """Recompute all device positions with the chosen layout algorithm,
        so that no two cards overlap and each site keeps its devices (undoable,
        as one step: devices and sites together)."""
        sizes = {}
        seated = self.plan.seated_counts()
        for device in self.plan.devices:
            card = build_card(device, plan=self.plan, seated=seated)
            sizes[device.id] = (card.width, card.height)
        self.commands.push(
            AutoLayoutCommand(self.plan, lambda: auto_layout(self.plan, algorithm, sizes))
        )

    def set_subnets(self, subnets: list[Subnet]) -> None:
        """Replace the plan's subnets (Plan → Subnets…), as one undo step."""
        self.commands.push(SetSubnetsCommand(self.plan, subnets))

    def validate_plan(self) -> list[Issue]:
        """Run all validation rules; returns found issues (possibly empty)."""
        return validate(self.plan)

    # ----------------------------------------------------------- persistence
    def new_plan(self, name: str = "Untitled plan") -> None:
        """Start a fresh plan, discarding the current one and its history."""
        self.plan = NetworkPlan(name=name)
        self.commands = CommandStack()
        self.vlan_filter = set()  # a fresh plan carries no highlight

    def save(self) -> None:
        """Persist the current plan to the SQLite database."""
        self.repository.save(self.plan)
        self.commands.mark_clean()

    @property
    def has_unsaved_changes(self) -> bool:
        """Whether the plan has edits since it was last saved, loaded or
        started (#139). Every edit goes through the command stack."""
        return self.commands.is_dirty

    def saved_plans(self) -> list[StoredPlan]:
        """Id, name and last-saved time of every stored plan, in no order."""
        return self.repository.list_plans()

    def load(self, plan_id: str) -> None:
        """Load a stored plan by id; resets undo history."""
        self.plan = self.repository.load(plan_id)
        self.commands = CommandStack()
        self.vlan_filter = set()  # the loaded plan starts unfiltered

    def export_project(self, path: Path) -> None:
        """Write the plan to a portable .netplan file.

        Configs travel with it. See NetworkPlan.devices_carrying_configs
        for what that means and where the user is warned about it.
        """
        logger.info("Exporting project to %s", path_text(path))
        save_project(self.plan, path)

    def import_project(self, path: Path, mode: str = "new") -> bool:
        """Replace the current plan with one read from a .netplan file.

        Destructive, like load(): the plan and its undo history are
        replaced, not merged. The imported plan is written to the
        database straight away, so it survives the next start rather
        than existing only until the window closes.

        `mode` decides what happens when a plan with the file's id is
        already stored: "new" (the default) refuses with PlanExistsError
        so the caller can ask; "replace" saves over it; "copy" imports it
        as a new plan, with new plan, device and link ids.

        Returns True when the plan was stored as a copy with new device
        and link ids because another stored plan already uses some of
        them (see adopt_plan), so the caller can say so.
        """
        logger.info("Importing project from %s", path_text(path))
        return self.adopt_plan(load_project(path), mode)

    def adopt_plan(self, plan: NetworkPlan, mode: str = "new") -> bool:
        """Store an imported `plan` and make it the current one; `mode` as
        for import_project. After a PlanExistsError the caller passes the
        plan the error carries back here, rather than reading the file
        again: the file could have changed while the user was asked (#142).

        Returns True when its devices and links were given new ids, as
        import_project says.
        """
        if mode not in IMPORT_MODES:
            raise ValueError(f"unknown import mode {mode!r}; one of {IMPORT_MODES}")
        if mode == "copy":
            plan = plan.with_fresh_ids(new_plan_id=True)
        elif mode == "new":
            stored = self.repository.stored_name(plan.id)
            # A real repository answers str or None; a test double may not.
            if isinstance(stored, str):
                raise PlanExistsError(plan, stored)
        renumbered = False
        try:
            self.repository.save(plan)
        except IdConflictError:
            # The file's devices or links reuse ids another stored plan
            # owns (a copy of one, or a crafted file). Give them new ids
            # rather than take that plan's rows over.
            logger.warning("Imported plan reuses ids of another stored plan; renumbering")
            plan = plan.with_fresh_ids()
            self.repository.save(plan)
            renumbered = True
        # Only once it is stored: a plan whose save failed would otherwise
        # sit in memory, unsaveable, in place of the one the user had.
        self.plan = plan
        self.commands = CommandStack()
        self.vlan_filter = set()  # the imported plan starts unfiltered
        return renumbered

    # ---------------------------------------------------------------- export
    def export_to_pdf(self, path: Path) -> None:
        """Render the plan to a single-page PDF, honoring the VLAN filter."""
        export_pdf(self.plan, path, self.vlan_filter)

    def export_to_png(self, path: Path) -> None:
        """Render the plan to an antialiased PNG, honoring the VLAN filter."""
        export_png(self.plan, path, self.vlan_filter)
