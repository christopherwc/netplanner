"""Validation rules for network plans.

Each rule returns a list of Issue objects; the controller surfaces them
in the GUI (e.g. a problems panel).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from ipaddress import ip_interface

from netplanner.domain.catalog import (
    find_template,
    free_slots,
    optics,
    renumbered,
    stale_module_ports,
)
from netplanner.domain.catalog.hardware import compatibility_warnings
from netplanner.domain.entities import (
    Device,
    Interface,
    Link,
    LinkType,
    Transceiver,
    VlanMode,
    device_name_key,
)
from netplanner.domain.model import NetworkPlan
from netplanner.persistence.checks import escaped, shown

# Names in a message are quoted through shown(), on one line and cut
# short: the panel and the Validate dialog list one issue per line, and a
# name loaded from a file can hold anything. Other stored text (an IP
# typed in a cell, a bay, a module's label) is cut to _VALUE_MAX, and
# text a rule's helper wrote around such values to _MESSAGE_MAX.
_VALUE_MAX = 40
_MESSAGE_MAX = 160


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass
class Issue:
    severity: Severity
    message: str
    device_id: str | None = None


def validate(plan: NetworkPlan) -> list[Issue]:
    issues: list[Issue] = []
    issues += _check_duplicate_device_names(plan)
    issues += _check_duplicate_ips(plan)
    issues += _check_loopback_ips(plan)
    issues += _check_duplicate_macs(plan)
    issues += _check_isolated_devices(plan)
    issues += _check_overlapping_subnets(plan)
    issues += _check_empty_trunks(plan)
    issues += _check_module_fit(plan)
    issues += _check_module_slots(plan)
    issues += _check_link_ports(plan)
    issues += _check_link_media(plan)
    issues += _check_server_hardware(plan)
    issues += _check_enclosure_bays(plan)
    return issues


def _check_duplicate_device_names(plan: NetworkPlan) -> list[Issue]:
    """Flag every device whose name another device shares, as
    device_name_key compares them.

    Renaming refuses a taken name, but plans saved before it did, or
    imported, can still hold two; labels and exports would be ambiguous.
    Blank names aren't compared: those devices have no name to clash.
    """
    groups: dict[str, list] = {}
    for device in plan.devices:
        key = device_name_key(device.name)
        if key:
            groups.setdefault(key, []).append(device)
    issues = []
    for devices in groups.values():
        if len(devices) < 2:
            continue
        for device in devices:
            issues.append(
                Issue(
                    Severity.WARNING,
                    f"Device name {shown(device.name)} is shared by {len(devices)} devices",
                    device_id=device.id,
                )
            )
    return issues


def _check_duplicate_ips(plan: NetworkPlan) -> list[Issue]:
    """Flag repeated addresses, and addresses that are not addresses.

    The IP field is free text, so a typo like 10.0.0.256/24 reaches here
    intact. Parsing it raised ValueError out of the whole validation
    run, which meant the one tool built to report bad data instead
    failed on it. A malformed address is now simply an issue.
    Surrounding spaces are ignored, as they are for the loopback.

    A device's loopback counts too (#285): a loopback that is also a
    port's address on another device is a clash. Two loopbacks that
    share an address are only a warning, since an anycast address is
    sometimes shared on purpose. A loopback that repeats a port on its
    own device is the same address described twice (a Loopback0 port
    synced from a config, say), not a clash. One that can't be read is
    left to _check_loopback_ips.
    """
    seen: dict[str, tuple[Device, bool]] = {}  # ip -> (first device, a loopback?)
    issues = []

    def where(device: Device, loopback: bool) -> str:
        return f"the loopback of {shown(device.name)}" if loopback else shown(device.name)

    def note(ip: str, device: Device, loopback: bool) -> None:
        if ip not in seen:
            seen[ip] = (device, loopback)
            return
        first, first_loopback = seen[ip]
        if first is device and loopback != first_loopback:
            return  # the loopback and a port of one device describe one address
        both_loopbacks = loopback and first_loopback
        issues.append(
            Issue(
                Severity.WARNING if both_loopbacks else Severity.ERROR,
                f"Duplicate IP {ip} on {where(device, loopback)} "
                f"(also on {where(first, first_loopback)})"
                + ("; fine if it is an anycast address shared on purpose"
                   if both_loopbacks else ""),
                device_id=device.id,
            )
        )

    for device in plan.devices:
        for iface in device.interfaces:
            text = (iface.ip_address or "").strip()
            if not text:
                continue
            try:
                ip = str(ip_interface(text).ip)
            except ValueError:
                issues.append(
                    Issue(
                        Severity.ERROR,
                        f"Interface {shown(iface.name)} on {shown(device.name)} has an "
                        f"unreadable IP address: {shown(iface.ip_address, _VALUE_MAX)}",
                        device_id=device.id,
                    )
                )
                continue
            note(ip, device, loopback=False)
        loopback_ip = _readable_loopback(device)
        if loopback_ip is not None:
            note(loopback_ip, device, loopback=True)
    return issues


def _readable_loopback(device: Device) -> str | None:
    """The device's loopback address, or None when it has none or it
    can't be read (_check_loopback_ips reports that)."""
    text = (device.loopback_ip or "").strip()
    try:
        return str(ip_interface(text).ip) if text else None
    except ValueError:
        return None


def _check_loopback_ips(plan: NetworkPlan) -> list[Issue]:
    """Flag a loopback IP that isn't an address.

    Like an interface's IP, the loopback is free text, and it reaches a
    plan from a .netplan file or an older save as well as from Device
    properties (which now refuses one it can't read). An address with
    or without a prefix length passes (a bare 10.255.0.1 is a /32), and
    surrounding spaces are ignored, as the dialog ignores them.
    """
    issues = []
    for device in plan.devices:
        text = (device.loopback_ip or "").strip()
        if not text:
            continue
        try:
            ip_interface(text)
        except ValueError:
            issues.append(
                Issue(
                    Severity.ERROR,
                    f"Loopback IP on {shown(device.name)} is unreadable: "
                    f"{shown(device.loopback_ip, _VALUE_MAX)}",
                    device_id=device.id,
                )
            )
    return issues


def _check_isolated_devices(plan: NetworkPlan) -> list[Issue]:
    return [
        Issue(Severity.WARNING, f"Device {shown(d.name)} has no links", device_id=d.id)
        for d in plan.isolated_devices()
    ]


def _check_overlapping_subnets(plan: NetworkPlan) -> list[Issue]:
    """Flag overlapping subnets, and CIDRs that will not parse.

    Same reasoning as the IP rule: a subnet is stored as typed, so the
    parse has to happen inside the check and a failure has to become an
    issue rather than an exception.

    Two CIDR blocks either nest or don't touch, so a sweep in address
    order finds every overlapping pair without comparing each subnet
    with every other: the subnets still open at a block's start are a
    chain of blocks holding it, and each one overlaps it. Pairs are
    reported in plan order, earlier subnet first, as a pairwise scan
    would list them.
    """
    issues = []
    parsed = []
    for subnet in plan.subnets.values():
        try:
            parsed.append((subnet, subnet.network))
        except ValueError as exc:
            issues.append(
                Issue(Severity.ERROR,
                      f"Subnet {shown(subnet.cidr, _VALUE_MAX)} is not a valid network: "
                      f"{escaped(str(exc), _MESSAGE_MAX)}")
            )
    spans = sorted(
        (int(net.network_address), -int(net.broadcast_address), index)
        for index, (_, net) in enumerate(parsed)
    )
    open_spans: list[tuple[int, int]] = []  # (last address, index), outermost first
    pairs = []
    for start, neg_end, index in spans:
        while open_spans and open_spans[-1][0] < start:
            open_spans.pop()
        pairs += [(min(index, other), max(index, other)) for _, other in open_spans]
        open_spans.append((-neg_end, index))
    for i, j in sorted(pairs):
        issues.append(
            Issue(Severity.ERROR, f"Subnets {parsed[i][0].cidr} and {parsed[j][0].cidr} overlap")
        )
    return issues


def _check_duplicate_macs(plan: NetworkPlan) -> list[Issue]:
    """Flag MAC addresses appearing on more than one interface, and ones
    that aren't MAC addresses.

    Auto-generated MACs are effectively unique; duplicates typically mean
    a user typo while editing, so they are worth surfacing. The default
    placeholder MAC (all zeros, see domain.entities.blank_mac) is
    excluded: it means "not yet assigned," not a real collision, and
    every freshly created interface starts with it.

    The MAC field is free text, and Device properties refuses one it
    can't read only since #305; one from a plan file or an older save is
    reported here. It is still compared, by its text: the same text twice
    is still a copy-paste slip worth naming. A readable MAC is compared by
    its digits, so one address written two ways is still a duplicate, and
    the placeholder is skipped in any of its forms.
    """
    from netplanner.domain.entities import blank_mac, mac_digits

    placeholder = mac_digits(blank_mac())
    seen: dict[str, str] = {}  # normalized mac -> device name
    issues = []
    for device in plan.devices:
        for iface in device.interfaces:
            mac = iface.mac_address.strip().upper()
            digits = mac_digits(mac)
            if not mac or digits == placeholder:
                continue
            if digits is None:
                issues.append(
                    Issue(
                        Severity.WARNING,
                        f"Interface {shown(iface.name)} on {shown(device.name)} has an "
                        f"unreadable MAC address: {shown(iface.mac_address, _VALUE_MAX)}",
                        device_id=device.id,
                    )
                )
            key = digits or mac
            if key in seen:
                issues.append(
                    Issue(
                        Severity.WARNING,
                        f"Duplicate MAC {escaped(mac, _VALUE_MAX)} on {shown(device.name)} "
                        f"(also on {shown(seen[key])})",
                        device_id=device.id,
                    )
                )
            else:
                seen[key] = device.name
    return issues


def _check_empty_trunks(plan: NetworkPlan) -> list[Issue]:
    """Flag trunk interfaces carrying no VLANs at all.

    A trunk with zero allowed VLANs passes no traffic and almost
    always means the trunk was configured but never assigned VLANs.
    """
    issues = []
    for device in plan.devices:
        for iface in device.interfaces:
            if iface.vlan_mode is VlanMode.TRUNK and not iface.trunk_vlans:
                issues.append(
                    Issue(
                        Severity.WARNING,
                        f"Interface {shown(iface.name)} on {shown(device.name)} is a trunk "
                        "with no VLANs assigned",
                        device_id=device.id,
                    )
                )
    return issues


def _check_module_fit(plan: NetworkPlan) -> list[Issue]:
    """Flag a module fitted in a cage that does not take it.

    A warning, not an error: some platforms take a module the cage was
    not built for (1G in an SFP28), and the catalog cannot know which.
    An unstated cage takes anything and is never flagged.
    """
    issues = []
    for device in plan.devices:
        for iface in device.interfaces:
            module = iface.transceiver
            if module is not None and not optics.fits(iface.cage, module.form):
                issues.append(
                    Issue(
                        Severity.WARNING,
                        f"Interface {shown(iface.name)} on {shown(device.name)} is a "
                        f"{escaped(iface.cage or '', _VALUE_MAX)} port, but has a "
                        f"{escaped(module.form, _VALUE_MAX)} module fitted "
                        f"({escaped(module.label, _VALUE_MAX)})",
                        device_id=device.id,
                    )
                )
    return issues


def _module_kind(kind: str) -> str:
    """A slot kind as a message names it: NIM, PIM, SM and ICM in capitals."""
    return {"linecard": "line card"}.get(kind, kind.upper() if len(kind) <= 3 else kind)


def _check_module_slots(plan: NetworkPlan) -> list[Issue]:
    """Flag a module's ports left in a slot the catalog has given another
    kind since the plan was saved (#319).

    The C8300 2RU models' subslot 0/2 was their PIM slot and is now their
    second NIM slot (#109). A device saved with a PIM there keeps its
    port, and Add module reads 0/2 as holding a NIM and the new PIM slot
    as free. One warning per slot, as the ports go together: removing
    them and fitting the module again puts it where the catalog says.
    """
    issues = []
    for device in plan.devices:
        if not device.device_model:
            continue
        host = find_template(f"{device.manufacturer}/{device.device_model}")
        if host is None:
            continue
        for former, ports in stale_module_ports(host, device.interfaces):
            issues.append(Issue(
                Severity.WARNING, _stale_slot_message(device, host, former, ports),
                device_id=device.id,
            ))
    return issues


def _stale_slot_message(device: Device, host, former, ports: list) -> str:
    """What _check_module_slots says about one slot, and what to do.

    Renaming the ports into the kind's free slot keeps any cable and
    their settings, so that is offered first; with that slot taken (a
    module fitted there since), only removing them is left.
    """
    kind = _module_kind(former.kind)
    now = next(s for s in host.module_slots if s.id == former.id)
    stale = {id(p) for p in ports}
    left = [p for p in device.interfaces if id(p) not in stale]
    free = free_slots(host, left, former.kind)
    names = ", ".join(shown(p.name) for p in ports[:3])
    if len(ports) > 3:
        names += f" and {len(ports) - 3} more"
    port, them = ("port", "it") if len(ports) == 1 else ("ports", "them")
    said = (f"{shown(device.name)} still has {kind} {port} {names} in slot "
            f"{escaped(former.id, _VALUE_MAX)}, which now takes "
            f"{_module_kind(now.kind)} modules on the {host.label}")
    if len(free) == 1:
        new = renumbered(ports[0].name, former.id, free[0])
        to = shown(new) if len(ports) == 1 else f"slot {free[0]}"
        return (f"{said}: rename {them} to {to}, which keeps any cable, or remove "
                f"{them} and fit the {kind} again with Add module")
    if free:
        return (f"{said}: remove {them} and fit the {kind} again with Add module, "
                "moving any cable to the new port")
    return (f"{said}, and no {kind} slot is free: remove {them}, moving any cable "
            "to a port that stays")


def _check_link_ports(plan: NetworkPlan) -> list[Issue]:
    """Flag a link plugged into a port its device no longer has.

    Removing a port, or applying a template without it, leaves any cable
    on it naming an interface id that resolves to nothing. The link
    still draws, device to device, so nothing else would show it.
    """
    issues = []
    # As in _check_link_media, a link's devices are always on the plan.
    devices = {d.id: d for d in plan.devices}
    for link in plan.links:
        a, b = devices[link.a_device_id], devices[link.b_device_id]
        for device, iface_id in ((a, link.a_interface_id), (b, link.b_interface_id)):
            if iface_id and plan.interface_for(device.id, iface_id) is None:
                issues.append(
                    Issue(
                        Severity.ERROR,
                        f"The link between {shown(a.name)} and {shown(b.name)} is plugged into a "
                        f"port {shown(device.name)} no longer has; delete the link and draw "
                        "it again to a port",
                        device_id=device.id,
                    )
                )
    return issues


def _check_link_media(plan: NetworkPlan) -> list[Issue]:
    """Flag cables and modules that cannot work together on a link.

    Checks what is known and skips the rest: a link whose ports state
    no cage, carry no module and name no cable produces nothing.
    """
    issues = []
    # A link only exists between two devices on the plan (add_link
    # refuses otherwise), so its ends always resolve to a device. Its
    # ports may not: a link drawn device-to-device names none.
    devices = {d.id: d for d in plan.devices}
    for link in plan.links:
        known: list[tuple[Device, Interface, Transceiver]] = []
        for device_id, iface_id in (
            (link.a_device_id, link.a_interface_id),
            (link.b_device_id, link.b_interface_id),
        ):
            iface = plan.interface_for(device_id, iface_id)
            phy = optics.port_phy(iface) if iface is not None else None
            if iface is not None and phy is not None:
                known.append((devices[device_id], iface, phy))
        for device, iface, phy in known:
            issues += [
                Issue(
                    Severity.WARNING,
                    f"Interface {shown(iface.name)} on {shown(device.name)} "
                    f"{escaped(problem, _MESSAGE_MAX)}",
                    device_id=device.id,
                )
                for problem in optics.cable_problems(phy, link)
            ]
        if len(known) == 2:
            issues += _check_ends_match(link, known[0], known[1])
        issues += _check_drawn_media(devices[link.a_device_id], link)
    return issues


def _check_ends_match(
    link: Link,
    a: tuple[Device, Interface, Transceiver],
    b: tuple[Device, Interface, Transceiver],
) -> list[Issue]:
    """The two ends of a run must speak the same optical standard.

    10GBASE-SR at one end and 10GBASE-LR at the other never light up,
    nor does a DAC plugged in at one end only. Copper BASE-T ends of
    different rates are fine: they negotiate down.
    """
    (a_dev, a_if, a_phy), (b_dev, b_if, b_phy) = a, b
    # Four names in one message: each cut shorter than usual.
    where = (f"{shown(a_if.name, _VALUE_MAX)} on {shown(a_dev.name, _VALUE_MAX)} and "
             f"{shown(b_if.name, _VALUE_MAX)} on {shown(b_dev.name, _VALUE_MAX)}")
    # A module's label and standard come from the plan file, as the
    # other module text does: escaped and cut too.
    a_label, b_label = escaped(a_phy.label, _VALUE_MAX), escaped(b_phy.label, _VALUE_MAX)
    a_std, b_std = escaped(a_phy.standard, _VALUE_MAX), escaped(b_phy.standard, _VALUE_MAX)
    if a_phy.media != b_phy.media:
        return [
            Issue(
                Severity.WARNING,
                f"The link between {where} joins a {a_label} end to a "
                f"{b_label} end, which drive different media",
                device_id=a_dev.id,
            )
        ]
    if a_phy.media != "copper" and a_phy.standard != b_phy.standard:
        return [
            Issue(
                Severity.WARNING,
                f"The link between {where} has {a_std} at one end and "
                f"{b_std} at the other, which may not interoperate",
                device_id=a_dev.id,
            )
        ]
    return []


def _check_drawn_media(device: Device, link: Link) -> list[Issue]:
    """A link drawn as Ethernet but run in fiber (or the reverse) misleads.

    Only the two wired line styles are compared: a WAN or serial link
    says what the circuit is, not what it is cabled in.
    """
    media = optics.find_media(link.cable)
    if media is None or link.link_type not in (LinkType.ETHERNET, LinkType.FIBER):
        return []
    if media.link_type is link.link_type:
        return []
    return [
        Issue(
            Severity.INFO,
            f"A link from {shown(device.name)} is drawn as {link.link_type.value} but its cable is "
            f"{media.label}",
            device_id=device.id,
        )
    ]


def _check_server_hardware(plan: NetworkPlan) -> list[Issue]:
    """Advice on servers' fitted parts: CPU TDP against cooling, DIMM
    population, matching CPUs and PSUs (see hardware.compatibility_warnings).

    Only devices placed from a server template are checked; without one
    there are no chassis limits to check against.
    """
    issues = []
    for device in plan.devices:
        if not device.components:
            continue
        template = find_template(f"{device.manufacturer}/{device.device_model}")
        if template is None or template.hardware is None:
            continue
        for message in compatibility_warnings(
            template.hardware, template.options, device.components
        ):
            issues.append(
                Issue(Severity.WARNING,
                      f"Server {shown(device.name)}: {escaped(message, _MESSAGE_MAX)}",
                      device_id=device.id)
            )
    return issues


def _check_enclosure_bays(plan: NetworkPlan) -> list[Issue]:
    """A compute node must sit in a real bay of an enclosure it fits,
    alone. Enclosures placed without a template have no bays to check.

    The nodes are grouped by enclosure in one pass, in plan order, as
    plan.nodes_in lists them: asking nodes_in for each device would scan
    the whole plan once per device.
    """
    issues = []
    seated: dict[str, list[Device]] = {}
    for device in plan.devices:
        if device.enclosure_id is not None:
            seated.setdefault(device.enclosure_id, []).append(device)
    for enclosure in plan.devices:
        nodes = seated.get(enclosure.id)
        if not nodes:
            continue
        host = find_template(f"{enclosure.manufacturer}/{enclosure.device_model}")
        seen: dict[str, str] = {}
        for node in nodes:
            bay = escaped(node.enclosure_bay, _VALUE_MAX) if node.enclosure_bay else "no bay"
            where = f"{shown(node.name)} in {bay} of {shown(enclosure.name)}"
            if node.enclosure_bay in seen:
                issues.append(Issue(
                    Severity.ERROR,
                    f"{where} shares the bay with {shown(seen[node.enclosure_bay])}",
                    device_id=node.id,
                ))
            seen.setdefault(node.enclosure_bay, node.name)
            if host is None:
                continue
            if node.enclosure_bay not in host.node_bays:
                issues.append(Issue(
                    Severity.ERROR, f"{where}: the {host.label} has no such bay",
                    device_id=node.id,
                ))
            template = find_template(f"{node.manufacturer}/{node.device_model}")
            if template is not None and host.model not in template.fits:
                issues.append(Issue(
                    Severity.WARNING,
                    f"{where}: the {template.label} isn't listed for this enclosure",
                    device_id=node.id,
                ))
    return issues
