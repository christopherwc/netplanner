"""Default interface sets per device type (Packet Tracer style).

New devices are created with a realistic set of ports, each stating the
rate it runs at. Users can change the count and the rates afterwards via
the interface editor (right-click a device -> "Edit interfaces...").
"""

from __future__ import annotations

from .entities import DeviceType, Interface

# (name, max_speed_mbps) templates per device type. Switches get 10G
# uplinks in addition to their 1G access ports; radios get a port with
# no rate, because a link's throughput there depends on modulation,
# distance and channel width. Inventing a figure for one would be worse
# than leaving it for whoever ran the site survey to fill in. The same
# goes for security field wiring: an OSDP bus runs at whatever baud the
# installer set, and a dry contact or alarm loop has no data rate at all.
_FAST, _GIG, _TEN_GIG, _UNMEASURED = 100, 1_000, 10_000, None

# A port as the templates describe it, before an Interface exists.
_PortTemplate = tuple[str, int | None]


def _numbered(prefix: str, rate: int | None, count: int, start: int = 0) -> list[_PortTemplate]:
    """A run of like-named ports at the same rate: Gig0/1 … Gig0/8.

    Written as a function rather than inline comprehensions so the
    element type is declared once. A bare comprehension infers
    list[tuple[str, int]] — lists are invariant, so that is not a
    list[_PortTemplate] and the table below would not typecheck.
    """
    return [(f"{prefix}{n}", rate) for n in range(start, start + count)]


_TEMPLATES: dict[DeviceType, list[_PortTemplate]] = {
    DeviceType.ROUTER: _numbered("Gig0/", _GIG, 4),
    DeviceType.SWITCH: [
        *_numbered("Gig0/", _GIG, 8, start=1),
        ("Ten0/1", _TEN_GIG),
        ("Ten0/2", _TEN_GIG),
    ],
    DeviceType.FIREWALL: [
        ("wan0", _GIG),
        ("lan0", _GIG),
        ("lan1", _GIG),
        ("dmz0", _GIG),
    ],
    DeviceType.SERVER: [
        ("eth0", _TEN_GIG),
        ("eth1", _TEN_GIG),
    ],
    DeviceType.ACCESS_POINT: [
        ("eth0", _GIG),
        ("wlan0", _UNMEASURED),
    ],
    DeviceType.DISH_RADIO: [
        ("eth0", _GIG),
        ("wlan0 (PtP)", _UNMEASURED),
    ],
    DeviceType.AP_RADIO: [
        ("eth0", _GIG),
        ("wlan0 (sector)", _UNMEASURED),
    ],
    DeviceType.WORKSTATION: [
        ("eth0", _GIG),
        ("wlan0", _UNMEASURED),
    ],
    DeviceType.OTHER: [("eth0", _GIG)],
    # Two-door controller: network uplink, a reader port per door, and
    # supervised inputs for each door's REX and door position switch.
    DeviceType.ACCESS_CONTROL_PANEL: [
        ("eth0", _GIG),
        *_numbered("rdr", _UNMEASURED, 2, start=1),
        *_numbered("in", _UNMEASURED, 4, start=1),
    ],
    # Most IP cameras negotiate 10/100 on their PoE port.
    DeviceType.SECURITY_CAMERA: [("eth0 (PoE)", _FAST)],
    DeviceType.CARD_READER: [("rdr0 (OSDP/Wiegand)", _UNMEASURED)],
    DeviceType.KEYPAD: [("rdr0 (OSDP/Wiegand)", _UNMEASURED)],
    DeviceType.REX_SENSOR: [("in0 (dry contact)", _UNMEASURED)],
    DeviceType.DOOR_CONTACT: [("in0 (dry contact)", _UNMEASURED)],
    # Network communicator, the addressable signaling line circuit, and
    # notification appliance circuits for horns and strobes.
    DeviceType.FIRE_ALARM_PANEL: [
        ("eth0", _GIG),
        ("slc1", _UNMEASURED),
        *_numbered("nac", _UNMEASURED, 2, start=1),
    ],
    DeviceType.INTRUSION_ALARM_PANEL: [
        ("eth0", _GIG),
        ("kp-bus", _UNMEASURED),
        *_numbered("zone", _UNMEASURED, 4, start=1),
    ],
}


def default_interfaces(device_type: DeviceType) -> list[Interface]:
    """Build the fresh interface list for a newly-placed device."""
    template = _TEMPLATES.get(device_type, _TEMPLATES[DeviceType.OTHER])
    return [Interface(name=name, max_speed_mbps=mbps) for name, mbps in template]
