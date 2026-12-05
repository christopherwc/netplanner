"""Default interface sets per device type (Packet Tracer style).

New devices are created with a realistic set of ports, each stating the
rate it runs at. Users can change the count and the rates afterwards via
the interface editor (right-click a device -> "Edit interfaces...").
"""

from __future__ import annotations

from .entities import DeviceType, Interface

# (name, max_speed_mbps, terminal) templates per device type. Switches get 10G
# uplinks in addition to their 1G access ports; radios get a port with
# no rate, because a link's throughput there depends on modulation,
# distance and channel width. Inventing a figure for one would be worse
# than leaving it for whoever ran the site survey to fill in. The same
# goes for security field wiring: an OSDP bus runs at whatever baud the
# installer set, and a dry contact or alarm loop has no data rate at all.
_FAST, _GIG, _TEN_GIG, _UNMEASURED = 100, 1_000, 10_000, None

# A port as the templates describe it, before an Interface exists. The
# flag marks a field-wiring terminal (see Interface.terminal).
_PortTemplate = tuple[str, float | None, bool]


def _port(name: str, rate: float | None) -> _PortTemplate:
    """A network port."""
    return (name, rate, False)


def _terminal(name: str) -> _PortTemplate:
    """A field-wiring terminal: no rate, and no IP, MAC or VLAN."""
    return (name, _UNMEASURED, True)


def _numbered(
    prefix: str, rate: int | None, count: int, start: int = 0, *, terminal: bool = False
) -> list[_PortTemplate]:
    """A run of like-named ports at the same rate: Gig0/1 … Gig0/8.

    Written as a function rather than inline comprehensions so the
    element type is declared once. A bare comprehension infers
    list[tuple[str, int, bool]] — lists are invariant, so that is not a
    list[_PortTemplate] and the table below would not typecheck.
    """
    return [(f"{prefix}{n}", rate, terminal) for n in range(start, start + count)]


_TEMPLATES: dict[DeviceType, list[_PortTemplate]] = {
    DeviceType.ROUTER: _numbered("Gig0/", _GIG, 4),
    DeviceType.SWITCH: [
        *_numbered("Gig0/", _GIG, 8, start=1),
        _port("Ten0/1", _TEN_GIG),
        _port("Ten0/2", _TEN_GIG),
    ],
    DeviceType.FIREWALL: [
        _port("wan0", _GIG),
        _port("lan0", _GIG),
        _port("lan1", _GIG),
        _port("dmz0", _GIG),
    ],
    DeviceType.SERVER: [
        _port("eth0", _TEN_GIG),
        _port("eth1", _TEN_GIG),
    ],
    # Ports come from the enclosure's template: management modules and
    # interconnects differ too much between frames for a generic default.
    DeviceType.ENCLOSURE: [],
    DeviceType.ACCESS_POINT: [
        _port("eth0", _GIG),
        _port("wlan0", _UNMEASURED),
    ],
    DeviceType.DISH_RADIO: [
        _port("eth0", _GIG),
        _port("wlan0 (PtP)", _UNMEASURED),
    ],
    DeviceType.AP_RADIO: [
        _port("eth0", _GIG),
        _port("wlan0 (sector)", _UNMEASURED),
    ],
    DeviceType.WORKSTATION: [
        _port("eth0", _GIG),
        _port("wlan0", _UNMEASURED),
    ],
    DeviceType.OTHER: [_port("eth0", _GIG)],
    # Two-door controller: network uplink, a reader port per door, and
    # supervised inputs for each door's REX and door position switch.
    DeviceType.ACCESS_CONTROL_PANEL: [
        _port("eth0", _GIG),
        *_numbered("rdr", _UNMEASURED, 2, start=1, terminal=True),
        *_numbered("in", _UNMEASURED, 4, start=1, terminal=True),
    ],
    # Most IP cameras negotiate 10/100 on their PoE port.
    DeviceType.SECURITY_CAMERA: [_port("eth0 (PoE)", _FAST)],
    DeviceType.CARD_READER: [_terminal("rdr0 (OSDP/Wiegand)")],
    DeviceType.KEYPAD: [_terminal("rdr0 (OSDP/Wiegand)")],
    DeviceType.REX_SENSOR: [_terminal("in0 (dry contact)")],
    DeviceType.DOOR_CONTACT: [_terminal("in0 (dry contact)")],
    # Network communicator, the addressable signaling line circuit, and
    # notification appliance circuits for horns and strobes.
    DeviceType.FIRE_ALARM_PANEL: [
        _port("eth0", _GIG),
        _terminal("slc1"),
        *_numbered("nac", _UNMEASURED, 2, start=1, terminal=True),
    ],
    DeviceType.INTRUSION_ALARM_PANEL: [
        _port("eth0", _GIG),
        _terminal("kp-bus"),
        *_numbered("zone", _UNMEASURED, 4, start=1, terminal=True),
    ],
}


def default_interfaces(device_type: DeviceType) -> list[Interface]:
    """Build the fresh interface list for a newly-placed device."""
    template = _TEMPLATES.get(device_type, _TEMPLATES[DeviceType.OTHER])
    return [
        Interface(name=name, max_speed_mbps=mbps, terminal=terminal)
        for name, mbps, terminal in template
    ]
