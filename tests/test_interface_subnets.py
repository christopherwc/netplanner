"""A port's subnet assignment through a device edit (#188).

The properties dialog doesn't carry subnet_id, so the controller keeps
each port's subnet while its IP still fits it and drops it otherwise.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceStatus, DeviceType, Subnet


@pytest.fixture(scope="module")
def app():
    from PyQt6.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


@pytest.fixture()
def controller():
    c = AppController(repository=MagicMock())
    c.new_plan("Subnets")
    return c


def _edit(controller, device, interfaces):
    controller.edit_device_properties(
        device.id, device.device_model or "", device.loopback_ip, device.notes,
        device.native_vlan, DeviceStatus.ACTIVE, interfaces,
    )


def test_a_port_keeps_its_subnet_while_its_ip_fits_and_loses_it_otherwise(controller):
    lan = Subnet(cidr="10.0.1.0/24", name="lan")
    controller.set_subnets([lan])
    device = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    ports = device.interfaces[:4]
    for port, ip in zip(ports, ["10.0.1.1/24", "10.0.1.2/24", None, "10.0.1.4/24"],
                        strict=True):
        port.ip_address = ip
        port.subnet_id = lan.id
    # What the dialog hands back: the same ports, edited, with no subnet_id.
    edited = [replace(i, subnet_id=None) for i in device.interfaces]
    edited[1] = replace(edited[1], ip_address="192.0.2.9/24")  # moved out of the subnet
    edited[3] = replace(edited[3], ip_address="10.0.1.40")  # bare, still inside
    _edit(controller, device, edited)
    after = {i.id: i.subnet_id for i in controller.plan.get_device(device.id).interfaces}
    assert after[ports[0].id] == lan.id  # unchanged IP keeps it
    assert after[ports[1].id] is None  # IP left the subnet
    assert after[ports[2].id] == lan.id  # no IP contradicts nothing
    assert after[ports[3].id] == lan.id

    controller.undo()
    restored = {i.id: i.subnet_id for i in controller.plan.get_device(device.id).interfaces}
    assert restored[ports[1].id] == lan.id


def test_no_subnet_is_invented_and_a_bad_or_vanished_one_is_dropped(controller):
    lan = Subnet(cidr="10.0.1.0/24", name="lan")
    controller.set_subnets([lan])
    device = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    a, b, c = device.interfaces[:3]
    a.ip_address = "10.0.1.1/24"  # inside, but never assigned
    b.ip_address, b.subnet_id = "not-an-ip", lan.id
    c.ip_address, c.subnet_id = "10.0.1.3/24", "gone"
    _edit(controller, device, [replace(i, subnet_id=None) for i in device.interfaces])
    after = {i.id: i.subnet_id for i in controller.plan.get_device(device.id).interfaces}
    assert (after[a.id], after[b.id], after[c.id]) == (None, None, None)


def test_terminals_unparsable_cidrs_and_incoming_assignments(controller):
    """A terminal takes no subnet; a subnet whose CIDR doesn't parse
    can't be checked, so its ports keep it; an assignment the edit brings
    with it is checked like a carried one; a new port gets none."""
    from netplanner.domain.entities import Interface

    lan = Subnet(cidr="10.0.1.0/24", name="lan")
    odd = Subnet(cidr="10.0.2.1/24 typo", name="odd")
    controller.set_subnets([lan, odd])
    device = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    a, b, c = device.interfaces[:3]
    a.ip_address, a.subnet_id = "10.0.1.1/24", lan.id
    b.ip_address, b.subnet_id = "10.0.2.5/24", odd.id
    edited = [replace(i, subnet_id=None) for i in device.interfaces]
    edited[0] = replace(edited[0], terminal=True, ip_address=None)  # now a terminal
    edited[2] = replace(edited[2], ip_address="192.0.2.1/24", subnet_id=lan.id)  # outside
    edited.append(Interface(name="New0/1", ip_address="10.0.1.9/24"))
    controller.edit_interfaces(device.id, edited)
    after = {i.name: i.subnet_id for i in controller.plan.get_device(device.id).interfaces}
    assert after[a.name] is None
    assert after[b.name] == odd.id
    assert after[c.name] is None
    assert after["New0/1"] is None


def test_a_plain_ok_through_the_dialog_keeps_subnets(app, controller):
    """The real round trip: the dialog hands back ports without subnet_id,
    and OK with nothing changed keeps every assignment."""
    from netplanner.gui.dialogs import DevicePropertiesDialog

    lan = Subnet(cidr="10.0.1.0/24", name="lan")
    controller.set_subnets([lan])
    device = controller.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    device.interfaces[0].ip_address = "10.0.1.1/24"
    device.interfaces[0].subnet_id = lan.id
    dialog = DevicePropertiesDialog(device)
    _edit(controller, device, dialog.result_interfaces())
    dialog.deleteLater()
    assert controller.plan.get_device(device.id).interfaces[0].subnet_id == lan.id
