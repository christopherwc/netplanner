"""An edit that changes nothing is no change (#161).

OK on a dialog with every value as it was, or a resize grip pressed and
released in place, used to push a command anyway: one more undo step,
and the unsaved-changes question for a plan that hadn't changed.
"""

from __future__ import annotations

import base64
import gc
import weakref
from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from netplanner.app.commands import Command, CommandStack
from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType, LinkType
from tests.test_round_trip import _tiny_png


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture
def ctl():
    c = AppController(repository=MagicMock())
    c.png = base64.b64decode(_tiny_png((1, 2, 3)))
    return c


def _saved_then(ctl, edit) -> tuple[bool, int]:
    """Mark the plan saved, make `edit`, and say whether that left unsaved
    changes and how many undo steps it added."""
    ctl.commands.mark_clean()
    depth = len(ctl.commands._undo)
    edit()
    return ctl.has_unsaved_changes, len(ctl.commands._undo) - depth


def test_every_unchanged_edit_adds_no_step_and_no_change(ctl):
    dev = ctl.add_device("sw1", DeviceType.SWITCH, 10, 20)
    other = ctl.add_device("rtr1", DeviceType.ROUTER, 300, 0)
    link = ctl.add_link(dev.id, other.id)
    site = ctl.add_site("IDF 1", 0, 0)
    under = ctl.add_underlay("floor", ctl.png, 0, 0, 100, 50)
    box = ctl.add_textbox("note", 5, 5)
    unchanged = [
        lambda: ctl.edit_device_properties(
            dev.id, dev.device_model, dev.loopback_ip, dev.notes, dev.native_vlan,
            dev.status, [replace(i) for i in dev.interfaces]),
        lambda: ctl.rename_plan(ctl.plan.name),
        lambda: ctl.rename_device(dev.id, dev.name),
        lambda: ctl.move_device(dev.id, dev.x, dev.y),
        lambda: ctl.edit_site(site.id, site.name, site.notes, site.color),
        lambda: ctl.set_site_geometry(site.id, site.x, site.y, site.width, site.height),
        lambda: ctl.edit_underlay(under.id, under.opacity, under.locked),
        lambda: ctl.set_underlay_geometry(under.id, under.x, under.y, under.width, under.height),
        lambda: ctl.set_underlays_locked(under.locked),
        lambda: ctl.move_textbox(box.id, box.x, box.y),
        lambda: ctl.edit_textbox(box.id, box.text, box.font_size, box.bold, box.color, box.width),
        lambda: ctl.edit_link(link.id, link.label, link.link_type, link.bandwidth_mbps,
                              link.bandwidth_auto, cable=link.cable, length_m=link.length_m),
    ]
    for i, edit in enumerate(unchanged):
        assert _saved_then(ctl, edit) == (False, 0), f"edit {i}"


def test_locking_underlays_with_none_is_no_change(ctl):
    assert _saved_then(ctl, lambda: ctl.set_underlays_locked(True)) == (False, 0)


def test_a_real_change_still_counts(ctl):
    dev = ctl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    assert _saved_then(ctl, lambda: ctl.move_device(dev.id, 1, 0)) == (True, 1)
    assert _saved_then(ctl, lambda: ctl.rename_plan("Other")) == (True, 1)


def test_unchanged_properties_still_bring_a_stale_link_speed_into_step(ctl):
    """Equal values aren't no change when a tracking link's stored speed
    is out of step with its ports: the edit puts it right, as before."""
    a = ctl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    b = ctl.add_device("sw2", DeviceType.SWITCH, 300, 0)
    link = ctl.add_link(a.id, b.id, LinkType.ETHERNET,
                        a_interface_id=a.interfaces[0].id, b_interface_id=b.interfaces[0].id)
    derived = link.bandwidth_mbps
    link.bandwidth_mbps = 1  # stale, as an imported plan may hold
    edit = lambda: ctl.edit_device_properties(  # noqa: E731
        a.id, a.device_model, a.loopback_ip, a.notes, a.native_vlan, a.status,
        [replace(i) for i in a.interfaces])
    assert _saved_then(ctl, edit) == (True, 1)
    assert link.bandwidth_mbps == derived


class _Edit(Command):
    def __init__(self, payload: bytes = b""):
        self.payload = payload

    def execute(self) -> None:
        pass

    def undo(self) -> None:
        pass


def test_the_saved_command_is_not_kept_once_both_stacks_drop_it():
    """Undo below the save point, then a new edit: the saved command
    leaves both stacks, and nothing holds it any more (it can carry large
    config snapshots). The plan still counts as changed."""
    stack = CommandStack()
    saved = _Edit(b"x" * 1000)
    stack.push(saved)
    stack.mark_clean()
    stack.undo()
    stack.push(_Edit())
    gone = weakref.ref(saved)
    del saved
    gc.collect()
    assert gone() is None
    assert stack.is_dirty


def test_undo_and_redo_back_to_the_save_point_is_saved_again():
    stack = CommandStack()
    stack.push(_Edit())
    stack.mark_clean()
    stack.push(_Edit())
    assert stack.is_dirty
    stack.undo()
    assert not stack.is_dirty
    stack.undo()
    assert stack.is_dirty
    stack.redo()
    assert not stack.is_dirty


def test_an_empty_stack_saved_is_clean_until_an_edit():
    stack = CommandStack()
    stack.mark_clean()
    assert not stack.is_dirty
    stack.push(_Edit())
    assert stack.is_dirty
    stack.undo()
    assert not stack.is_dirty


def test_ok_in_device_properties_keeps_a_ports_unused_vlan_field(ctl, qapp):
    """The table shows only the VLAN field a port's mode uses. A trunk
    port that still holds an access VLAN (config sync can leave one) kept
    it through OK, so OK with nothing changed is still no change."""
    from netplanner.domain.entities import VlanMode
    from netplanner.gui.dialogs import DevicePropertiesDialog

    dev = ctl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    trunk, access = dev.interfaces[0], dev.interfaces[1]
    trunk.vlan_mode, trunk.access_vlan, trunk.trunk_vlans = VlanMode.TRUNK, 10, [10, 20]
    access.vlan_mode, access.access_vlan, access.trunk_vlans = VlanMode.ACCESS, 30, [5]
    dialog = DevicePropertiesDialog(dev, ctl.plan.peer_speeds_for(dev))
    ports = {p.id: p for p in dialog.result_interfaces()}
    assert (ports[trunk.id].access_vlan, ports[trunk.id].trunk_vlans) == (10, [10, 20])
    assert (ports[access.id].access_vlan, ports[access.id].trunk_vlans) == (30, [5])
    edit = lambda: ctl.edit_device_properties(  # noqa: E731
        dev.id, dialog.result_device_model(), dialog.result_loopback_ip(),
        dialog.result_notes(), dialog.result_native_vlan(), dialog.result_status(),
        dialog.result_interfaces(), manufacturer=dialog.result_manufacturer(),
        components=dialog.result_components())
    assert _saved_then(ctl, edit) == (False, 0)
    dialog.deleteLater()
