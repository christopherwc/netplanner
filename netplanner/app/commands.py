"""Undo/redo command stack (Command pattern).

Every mutation of the plan should go through a Command so it can be
undone. Concrete commands live here; the controller pushes them onto
the stack.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from netplanner.domain.entities import (
    Component,
    ConfigFile,
    Device,
    DeviceStatus,
    Interface,
    Link,
    LinkType,
    Site,
    Subnet,
    TextBox,
    Underlay,
)
from netplanner.domain.model import NetworkPlan, insert_at
from netplanner.persistence.checks import shown

logger = logging.getLogger(__name__)


class Command(ABC):
    # Logged by the stack. A name quoted in it goes through shown(), so
    # it stays on one line and short: names have no length limit.
    description: str = ""
    # Set by the stack when the command is pushed: 1, 2, 3… in push order.
    serial: int = 0

    @abstractmethod
    def execute(self) -> None: ...

    @abstractmethod
    def undo(self) -> None: ...

    def changes_nothing(self) -> bool:
        """Whether running it would leave the plan as it is. The stack
        doesn't push such a command, so OK on a dialog with nothing
        changed adds no undo step and no unsaved change (#161)."""
        return False


class _ValueEdit(Command):
    """A command that sets values it read beforehand: `old` and `new`
    are what it puts back and what it puts, so equal ones change nothing."""

    old: Any
    new: Any

    def changes_nothing(self) -> bool:
        return self.old == self.new


class CommandStack:
    """Classic undo/redo stack: executing a new command clears the redo side."""

    def __init__(self) -> None:
        self._undo: list[Command] = []
        self._redo: list[Command] = []
        # The serial of the command on top when the plan was last saved
        # (0: nothing done yet). The plan has unsaved changes whenever the
        # top's serial differs, so undoing back to the saved state counts
        # as saved again (#139). A number rather than the command itself,
        # so a command dropped from both stacks isn't kept alive (#161).
        self._clean = 0
        self._serials = 0
        # Called after every push, undo and redo, so a window can keep its
        # Undo and Redo actions in step with what there is to undo (#202).
        self.on_change: Callable[[], None] | None = None

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def push(self, command: Command) -> None:
        # getattr: a stand-in command in a test may not derive from Command.
        changes_nothing = getattr(command, "changes_nothing", None)
        if changes_nothing is not None and changes_nothing():
            logger.debug("Command: %s (changes nothing, not pushed)", command.description)
            return
        logger.debug("Command: %s", command.description)
        self._serials += 1
        command.serial = self._serials
        command.execute()
        self._undo.append(command)
        self._redo.clear()
        self._changed()

    def undo(self) -> None:
        if self._undo:
            logger.debug("Undo: %s", self._undo[-1].description)
            cmd = self._undo.pop()
            cmd.undo()
            self._redo.append(cmd)
            self._changed()

    def redo(self) -> None:
        if self._redo:
            logger.debug("Redo: %s", self._redo[-1].description)
            cmd = self._redo.pop()
            cmd.execute()
            self._undo.append(cmd)
            self._changed()

    def mark_clean(self) -> None:
        """Record that the plan as it stands now is saved."""
        self._clean = self._top()

    @property
    def state(self) -> int:
        """A token for the plan's state as the stack stands: it is the
        same again only when the same command is back on top, so a caller
        can tell whether anything changed since it last looked (#159)."""
        return self._top()

    def _top(self) -> int:
        return self._undo[-1].serial if self._undo else 0

    @property
    def is_dirty(self) -> bool:
        """Whether the plan differs from the state last marked clean."""
        return self._top() != self._clean

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)


# ---------------------------------------------------------------- concrete
class AddDeviceCommand(Command):
    """Add a device; undo removes it (and any links made to it since)."""

    def __init__(self, plan: NetworkPlan, device: Device):
        self.plan, self.device = plan, device
        self.description = f"Add device {shown(device.name)}"

    def execute(self) -> None:
        self.plan.add_device(self.device)

    def undo(self) -> None:
        self.plan.remove_device(self.device.id)


class AddLinkCommand(Command):
    """Add a link; undo detaches it and frees its interfaces."""

    def __init__(self, plan: NetworkPlan, link: Link):
        self.plan, self.link = plan, link
        self.description = "Add link"

    def execute(self) -> None:
        self.plan.add_link(self.link)

    def undo(self) -> None:
        self.plan.remove_link(self.link)


class MoveDeviceCommand(_ValueEdit):
    """Record a device move so drags are undoable."""

    def __init__(self, plan: NetworkPlan, device_id: str, x: float, y: float):
        self.plan, self.device_id = plan, device_id
        self.new = (x, y)
        device = plan.get_device(device_id)
        self.old = (device.x, device.y) if device else (0.0, 0.0)
        self.description = "Move device"

    def changes_nothing(self) -> bool:
        return self.plan.get_device(self.device_id) is None or self.old == self.new

    def execute(self) -> None:
        d = self.plan.get_device(self.device_id)
        if d:
            d.x, d.y = self.new

    def undo(self) -> None:
        d = self.plan.get_device(self.device_id)
        if d:
            d.x, d.y = self.old


class AutoLayoutCommand(Command):
    """Run an auto layout as one undoable step.

    A layout moves every device and every site, and resizes sites too, so
    it records both before and after. Without this, a site move undone
    after a layout put the site back while its devices stayed where the
    layout left them, and the site, whose membership is positional, lost
    them. Redo restores the recorded result rather than laying out again.
    """

    def __init__(self, plan: NetworkPlan, run: Callable[[], None]):
        self.plan, self._run = plan, run
        self.before = self._snapshot()
        self.after: tuple[dict, dict] | None = None
        self.description = "Auto layout"

    def _snapshot(self) -> tuple[dict, dict]:
        return (
            {d.id: (d.x, d.y) for d in self.plan.devices},
            {s.id: (s.x, s.y, s.width, s.height) for s in self.plan.sites.values()},
        )

    def _restore(self, state: tuple[dict, dict]) -> None:
        # The stack is linear, so everything recorded here exists again by
        # the time this step is undone or redone.
        devices, sites = state
        for device_id, (x, y) in devices.items():
            device = self.plan.graph.nodes[device_id]["device"]
            device.x, device.y = x, y
        for site_id, (x, y, w, h) in sites.items():
            site = self.plan.sites[site_id]
            site.x, site.y, site.width, site.height = x, y, w, h

    def execute(self) -> None:
        if self.after is None:
            self._run()
            self.after = self._snapshot()
        else:
            self._restore(self.after)

    def undo(self) -> None:
        self._restore(self.before)


class RenameDeviceCommand(Command):
    """Rename a device, remembering the old name for undo."""

    def __init__(self, plan: NetworkPlan, device_id: str, new_name: str):
        self.plan, self.device_id, self.new_name = plan, device_id, new_name
        device = plan.get_device(device_id)
        self.old_name = device.name if device else ""
        self.description = f"Rename device to {shown(new_name)}"

    def changes_nothing(self) -> bool:
        device = self.plan.get_device(self.device_id)
        return device is None or device.name == self.new_name

    def execute(self) -> None:
        d = self.plan.get_device(self.device_id)
        if d:
            d.name = self.new_name

    def undo(self) -> None:
        d = self.plan.get_device(self.device_id)
        if d:
            d.name = self.old_name


def _follow_port_speeds(plan: NetworkPlan) -> dict[str, float | None]:
    """Recompute every auto-tracking link's speed after a port edit.

    Returns the figure each changed link had before, by link id, for
    undo (_restore_link_speeds): re-deriving them from the old ports
    would not give them back when a stored speed didn't match its ports
    before the edit (an imported plan, say).
    """
    before = {link.id: link.bandwidth_mbps for link in plan.links}
    return {link_id: before[link_id] for link_id in plan.recompute_auto_link_speeds()}


def _restore_link_speeds(plan: NetworkPlan, speeds: dict[str, float | None]) -> None:
    """Put back the figures _follow_port_speeds recorded."""
    for link in plan.links:
        if link.id in speeds:
            link.bandwidth_mbps = speeds[link.id]


class EditInterfacesCommand(Command):
    """Swap a device's whole interface list; undo restores the old list.

    Links referencing removed interfaces keep their (now dangling) ids;
    they simply lose their port label rather than breaking. Every
    auto-tracking link in the plan follows the ports' rates, as after a
    properties edit, and undo gives back the exact figures (#183). So an
    auto link whose port was removed takes the far end's rate alone, as
    a derived speed does when one end is unknown.
    """

    def __init__(self, plan: NetworkPlan, device_id: str, new_interfaces: list[Interface]):
        self.plan, self.device_id = plan, device_id
        self.new_interfaces = list(new_interfaces)
        device = plan.get_device(device_id)
        self.old_interfaces = list(device.interfaces) if device else []
        self.description = "Edit interfaces"
        self.speeds_before: dict[str, float | None] = {}

    def execute(self) -> None:
        d = self.plan.get_device(self.device_id)
        self.speeds_before = {}
        if d:
            d.interfaces = list(self.new_interfaces)
            self.speeds_before = _follow_port_speeds(self.plan)

    def undo(self) -> None:
        d = self.plan.get_device(self.device_id)
        if d:
            d.interfaces = list(self.old_interfaces)
        _restore_link_speeds(self.plan, self.speeds_before)


class EditDevicePropertiesCommand(_ValueEdit):
    """Update model/loopback/notes/interfaces together as one undo step.

    Bundling these avoids a separate undo entry for each field when the
    user edits several tabs of the properties dialog and clicks OK once.
    """

    def __init__(
        self,
        plan: NetworkPlan,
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
    ):
        self.plan, self.device_id = plan, device_id
        device = plan.get_device(device_id)
        self.old = (
            (
                device.device_model,
                device.loopback_ip,
                device.notes,
                device.native_vlan,
                device.status,
                list(device.interfaces),
                device.manufacturer,
                list(device.components),
            )
            if device
            else ("", None, "", 1, DeviceStatus.ACTIVE, [], "", [])
        )
        # None keeps whatever manufacturer/components the device already has.
        new_manufacturer = self.old[6] if manufacturer is None else manufacturer
        new_components = self.old[7] if components is None else list(components)
        self.new = (
            device_model, loopback_ip, notes, native_vlan, status, list(new_interfaces),
            new_manufacturer, new_components,
        )
        self.description = "Edit device properties"

    def changes_nothing(self) -> bool:
        if self.plan.get_device(self.device_id) is None:
            return True
        # Equal values still change the plan when a tracking link's stored
        # speed is out of step with its ports: execute brings it into step.
        return self.old == self.new and all(
            self.plan.derived_link_speed(link) == link.bandwidth_mbps
            for link in self.plan.links if link.bandwidth_auto
        )

    def _apply(self, values) -> None:
        (model, loopback_ip, notes, native_vlan, status, interfaces,
         manufacturer, components) = values
        d = self.plan.get_device(self.device_id)
        if d:
            d.device_model = model
            d.manufacturer = manufacturer
            d.components = list(components)
            d.loopback_ip = loopback_ip
            d.notes = notes
            d.native_vlan = native_vlan
            d.status = status
            d.interfaces = list(interfaces)

    def execute(self) -> None:
        # Port types may have changed, so auto-tracking links follow, and
        # the speeds they had are kept for undo (see _follow_port_speeds).
        self.speeds_before: dict[str, float | None] = {}
        d = self.plan.get_device(self.device_id)
        if d is None:
            return  # nothing to edit, so no speed moves either
        self._apply(self.new)
        self.speeds_before = _follow_port_speeds(self.plan)
        if self.speeds_before:
            logger.debug(
                "Interface edit on %s updated %d auto link speed(s)",
                shown(d.name), len(self.speeds_before),
            )

    def undo(self) -> None:
        self._apply(self.old)
        _restore_link_speeds(self.plan, self.speeds_before)


class DeleteDeviceCommand(Command):
    """Delete a device and every link attached to it, as one undo step.

    networkx drops incident edges when a node is removed. The removal is
    recorded, so undo puts the device, its cabling and their places in the
    stacking and drawing order back exactly as they were.
    """

    def __init__(self, plan: NetworkPlan, device_id: str):
        self.plan = plan
        self.device = plan.get_device(device_id)
        name = shown(self.device.name) if self.device else "'device'"
        self.description = f"Delete device {name}"
        # Deleting an enclosure leaves its compute nodes on the diagram,
        # unseated; undo puts each back in its bay.
        self.seated: list[tuple[Device, str]] = [
            (d, d.enclosure_bay) for d in plan.nodes_in(device_id)
        ]

    def execute(self) -> None:
        if self.device:
            # Recorded, so undo puts the device and its cables back where
            # they were in the order rather than on top (#135). Undo runs
            # only on the state this leaves: every structural change to
            # the graph goes through a command on this stack.
            self.removal = self.plan.remove_device_recorded(self.device.id)
            for node, _bay in self.seated:
                node.enclosure_id, node.enclosure_bay = None, ""

    def undo(self) -> None:
        if not self.device:
            return
        self.plan.restore(self.removal)
        for node, bay in self.seated:
            node.enclosure_id, node.enclosure_bay = self.device.id, bay


class DeleteLinkCommand(Command):
    """Delete a single link, keeping both devices intact."""

    def __init__(self, plan: NetworkPlan, link: Link):
        self.plan, self.link = plan, link
        self.description = "Delete link"

    def execute(self) -> None:
        # As for a device (#135): recorded, so undo puts the link back in
        # its place in the drawing order rather than at the end.
        self.removal = self.plan.remove_link_recorded(self.link)

    def undo(self) -> None:
        self.plan.restore(self.removal)


class EditConfigsCommand(Command):
    """Replace a device's attached config files (undoable).

    Configs are swapped wholesale like interfaces are, so importing,
    renaming and removing several files in one dialog session collapses
    into a single undo step.
    """

    def __init__(self, plan: NetworkPlan, device_id: str, new_configs: list[ConfigFile]):
        self.plan, self.device_id = plan, device_id
        self.new_configs = list(new_configs)
        device = plan.get_device(device_id)
        self.old_configs = list(device.configs) if device else []
        self.description = "Edit device configs"

    def execute(self) -> None:
        d = self.plan.get_device(self.device_id)
        if d:
            d.configs = list(self.new_configs)

    def undo(self) -> None:
        d = self.plan.get_device(self.device_id)
        if d:
            d.configs = list(self.old_configs)


class AddTextBoxCommand(Command):
    """Place a new text annotation on the canvas."""

    def __init__(self, plan: NetworkPlan, textbox: TextBox):
        self.plan, self.textbox = plan, textbox
        preview = textbox.text.splitlines()[0][:24] if textbox.text else "empty"
        self.description = f"Add text box {shown(preview)}"

    def execute(self) -> None:
        self.plan.add_textbox(self.textbox)

    def undo(self) -> None:
        self.plan.remove_textbox(self.textbox.id)


class MoveTextBoxCommand(_ValueEdit):
    """Reposition a text annotation (captures the old spot for undo)."""

    def __init__(self, plan: NetworkPlan, textbox_id: str, x: float, y: float):
        self.plan, self.textbox_id = plan, textbox_id
        self.new = (x, y)
        box = plan.get_textbox(textbox_id)
        self.old = (box.x, box.y) if box else (x, y)
        self.description = "Move text box"

    def _apply(self, pos: tuple[float, float]) -> None:
        box = self.plan.get_textbox(self.textbox_id)
        if box:
            box.x, box.y = pos

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class EditTextBoxCommand(_ValueEdit):
    """Change a text annotation's content and formatting as one step.

    Text, size, weight and color are bundled because they are all edited
    in a single dialog; separate commands would make one OK click take
    four undos to reverse.
    """

    def __init__(
        self,
        plan: NetworkPlan,
        textbox_id: str,
        text: str,
        font_size: float,
        bold: bool,
        color: str,
        width: float,
    ):
        self.plan, self.textbox_id = plan, textbox_id
        self.new = (text, font_size, bold, color, width)
        box = plan.get_textbox(textbox_id)
        self.old = (
            (box.text, box.font_size, box.bold, box.color, box.width)
            if box
            else self.new
        )
        self.description = "Edit text box"

    def _apply(self, values) -> None:
        box = self.plan.get_textbox(self.textbox_id)
        if box:
            box.text, box.font_size, box.bold, box.color, box.width = values

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class DeleteTextBoxCommand(Command):
    """Remove a text annotation, keeping it for undo."""

    def __init__(self, plan: NetworkPlan, textbox_id: str):
        self.plan = plan
        self.textbox = plan.get_textbox(textbox_id)
        self.description = "Delete text box"

    def execute(self) -> None:
        if self.textbox:
            # Where it sat, so undo puts it back there in the drawing
            # order rather than on top (the undo invariant, Phase 1).
            self.index = list(self.plan.textboxes).index(self.textbox.id)
            self.plan.remove_textbox(self.textbox.id)

    def undo(self) -> None:
        if self.textbox:
            insert_at(self.plan.textboxes, self.index, self.textbox.id, self.textbox)


class EditLinkCommand(_ValueEdit):
    """Edit a link's label, media type, bandwidth and cable as one undo step.

    Bundled like device properties: they are edited in a single dialog,
    so one OK should be one Ctrl+Z.
    """

    def __init__(
        self,
        plan: NetworkPlan,
        link_id: str,
        label: str,
        link_type: LinkType,
        bandwidth_mbps: float | None,
        bandwidth_auto: bool = False,
        *,
        cable: str | None = None,
        length_m: float | None = None,
    ):
        self.plan, self.link_id = plan, link_id
        self.new = (label, link_type, bandwidth_mbps, bandwidth_auto, cable, length_m)
        link = plan.get_link(link_id)
        self.old = (
            (
                link.label, link.link_type, link.bandwidth_mbps, link.bandwidth_auto,
                link.cable, link.length_m,
            )
            if link
            else self.new
        )
        self.description = "Edit link"

    def _apply(self, values) -> None:
        link = self.plan.get_link(self.link_id)
        if link:
            (
                link.label, link.link_type, link.bandwidth_mbps, link.bandwidth_auto,
                link.cable, link.length_m,
            ) = values

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class AddSiteCommand(Command):
    """Place a new site box on the canvas."""

    def __init__(self, plan: NetworkPlan, site: Site):
        self.plan, self.site = plan, site
        self.description = f"Add site {shown(site.name or 'untitled')}"

    def execute(self) -> None:
        self.plan.add_site(self.site)

    def undo(self) -> None:
        self.plan.remove_site(self.site.id)


class SetSiteGeometryCommand(_ValueEdit):
    """Move or resize a site box.

    Moving and resizing share one command because both are committed on
    mouse release and both are described the same way in the undo stack;
    splitting them would only matter if the two could happen at once.
    """

    def __init__(
        self, plan: NetworkPlan, site_id: str, x: float, y: float, width: float, height: float
    ):
        self.plan, self.site_id = plan, site_id
        self.new = (x, y, width, height)
        site = plan.get_site(site_id)
        self.old = (site.x, site.y, site.width, site.height) if site else self.new
        self.description = "Resize site" if site and (
            (width, height) != (site.width, site.height)
        ) else "Move site"

    def _apply(self, values) -> None:
        site = self.plan.get_site(self.site_id)
        if site:
            site.x, site.y, site.width, site.height = values

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class EditSiteCommand(_ValueEdit):
    """Change a site's name, notes and color as one undo step."""

    def __init__(self, plan: NetworkPlan, site_id: str, name: str, notes: str, color: str):
        self.plan, self.site_id = plan, site_id
        self.new = (name, notes, color)
        site = plan.get_site(site_id)
        self.old = (site.name, site.notes, site.color) if site else self.new
        self.description = "Edit site"

    def _apply(self, values) -> None:
        site = self.plan.get_site(self.site_id)
        if site:
            site.name, site.notes, site.color = values

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class DeleteSiteCommand(Command):
    """Remove a site box. Devices inside it are left exactly where they are."""

    def __init__(self, plan: NetworkPlan, site_id: str):
        self.plan = plan
        self.site = plan.get_site(site_id)
        self.description = f"Delete site {shown(self.site.name)}" if self.site else "Delete site"

    def execute(self) -> None:
        if self.site:
            self.index = list(self.plan.sites).index(self.site.id)  # as for a text box
            self.plan.remove_site(self.site.id)

    def undo(self) -> None:
        if self.site:
            insert_at(self.plan.sites, self.index, self.site.id, self.site)


class AddUnderlayCommand(Command):
    """Place an imported floor plan or drawing behind the diagram.

    Holds the entity itself rather than a copy, as every command here
    does: an underlay's picture runs to megabytes, and the undo stack
    should not be holding several of them.
    """

    def __init__(self, plan: NetworkPlan, underlay: Underlay):
        self.plan, self.underlay = plan, underlay
        self.description = f"Add underlay {shown(underlay.name or 'untitled')}"

    def execute(self) -> None:
        self.plan.add_underlay(self.underlay)

    def undo(self) -> None:
        self.plan.remove_underlay(self.underlay.id)


class SetUnderlayGeometryCommand(_ValueEdit):
    """Move or resize an underlay; committed on mouse release, like sites."""

    def __init__(
        self, plan: NetworkPlan, underlay_id: str, x: float, y: float, width: float, height: float
    ):
        self.plan, self.underlay_id = plan, underlay_id
        self.new = (x, y, width, height)
        underlay = plan.get_underlay(underlay_id)
        self.old = (
            (underlay.x, underlay.y, underlay.width, underlay.height) if underlay else self.new
        )
        self.description = "Resize underlay" if underlay and (
            (width, height) != (underlay.width, underlay.height)
        ) else "Move underlay"

    def _apply(self, values) -> None:
        underlay = self.plan.get_underlay(self.underlay_id)
        if underlay:
            underlay.x, underlay.y, underlay.width, underlay.height = values

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class EditUnderlayCommand(_ValueEdit):
    """Change an underlay's opacity and lock state as one undo step."""

    def __init__(self, plan: NetworkPlan, underlay_id: str, opacity: float, locked: bool):
        self.plan, self.underlay_id = plan, underlay_id
        self.new = (opacity, locked)
        underlay = plan.get_underlay(underlay_id)
        self.old = (underlay.opacity, underlay.locked) if underlay else self.new
        self.description = "Edit underlay"

    def _apply(self, values) -> None:
        underlay = self.plan.get_underlay(self.underlay_id)
        if underlay:
            underlay.opacity, underlay.locked = values

    def execute(self) -> None:
        self._apply(self.new)

    def undo(self) -> None:
        self._apply(self.old)


class SetUnderlaysLockedCommand(Command):
    """Lock or unlock every underlay at once, as one undo step.

    The menu route to the lock state. A locked underlay takes no clicks,
    so one hidden under a site box cannot be right-clicked; this reaches
    it without hit-testing.
    """

    def __init__(self, plan: NetworkPlan, locked: bool):
        self.plan, self.locked = plan, locked
        self.old = {u.id: u.locked for u in plan.underlays.values()}
        self.description = "Lock underlays" if locked else "Unlock underlays"

    def changes_nothing(self) -> bool:
        # No underlays, or every one already in that state.
        return all(was == self.locked for was in self.old.values())

    def execute(self) -> None:
        for underlay in self.plan.underlays.values():
            underlay.locked = self.locked

    def undo(self) -> None:
        for underlay_id, locked in self.old.items():
            underlay = self.plan.get_underlay(underlay_id)
            if underlay:
                underlay.locked = locked


class DeleteUnderlayCommand(Command):
    """Remove an underlay. Everything drawn over it stays where it is."""

    def __init__(self, plan: NetworkPlan, underlay_id: str):
        self.plan = plan
        self.underlay = plan.get_underlay(underlay_id)
        self.description = (
            f"Delete underlay {shown(self.underlay.name)}" if self.underlay else "Delete underlay"
        )

    def execute(self) -> None:
        if self.underlay:
            self.index = list(self.plan.underlays).index(self.underlay.id)  # as above
            self.plan.remove_underlay(self.underlay.id)

    def undo(self) -> None:
        if self.underlay:
            insert_at(self.plan.underlays, self.index, self.underlay.id, self.underlay)


class RenamePlanCommand(Command):
    """Rename the whole plan.

    The plan name is the diagram's title: it heads every PDF and PNG
    export and identifies the plan in saved-plan listings, so renaming
    goes through the undo stack like any other edit rather than being a
    silent side effect of a dialog.
    """

    def __init__(self, plan: NetworkPlan, new_name: str):
        self.plan = plan
        self.new_name = new_name
        self.old_name = plan.name
        self.description = f"Rename plan to {shown(new_name)}"

    def changes_nothing(self) -> bool:
        return self.new_name == self.old_name

    def execute(self) -> None:
        self.plan.name = self.new_name

    def undo(self) -> None:
        self.plan.name = self.old_name


class SetSubnetsCommand(Command):
    """Replace the plan's subnets with an edited list, as one undo step.

    Plan → Subnets… edits the whole table in a dialog, so adding one
    subnet, renaming another and removing a third is a single edit, as
    with every other dialog's OK.
    """

    def __init__(self, plan: NetworkPlan, subnets: list[Subnet]):
        self.plan = plan
        self.new = {s.id: s for s in subnets}
        self.old = dict(plan.subnets)
        # Interfaces still pointing at a subnet this edit removes (an
        # imported plan can set them): cleared, and restored on undo.
        self.orphaned = [
            i for d in plan.devices for i in d.interfaces
            if i.subnet_id is not None and i.subnet_id in self.old
            and i.subnet_id not in self.new
        ]
        self.orphaned_ids = [i.subnet_id for i in self.orphaned]
        self.description = "Edit subnets"

    def execute(self) -> None:
        self.plan.subnets = dict(self.new)
        for iface in self.orphaned:
            iface.subnet_id = None

    def undo(self) -> None:
        self.plan.subnets = dict(self.old)
        for iface, subnet_id in zip(self.orphaned, self.orphaned_ids, strict=True):
            iface.subnet_id = subnet_id
