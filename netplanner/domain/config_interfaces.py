"""Extracting interface configuration from an attached device config,
and mirroring it onto the device's actual interfaces.

Four things this deliberately does not do:

- Rename or remove existing interfaces the config doesn't mention —
  only interfaces the config actually describes are touched.
- Touch MAC address or maximum speed on a matched interface. Those
  describe the physical port, not what a config says about it, and a
  config rarely states either in a form worth trusting over what's
  already on the diagram.
- Guess at VLAN semantics for Ubiquiti. VyOS/EdgeOS's vif
  sub-interfaces don't map onto a single access/trunk choice per
  port the way Cisco's switchport model or RouterOS's bridge VLAN
  filtering do, so Ubiquiti syncs IP addressing only. Cisco IOS and
  MikroTik both sync VLAN membership; all three vendors sync IP
  addressing, which is unambiguous everywhere.
- Write an IP or VLAN onto a terminal (field wiring, not a network
  port), as the properties dialog doesn't allow one either (#193).

Nothing here raises on malformed input: a line that doesn't match a
known pattern is skipped, not fatal, so a config that parses
imperfectly still contributes whatever it can.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from .entities import (
    UBIQUITI_INTERFACE_TYPES,
    VLAN_ID_MAX,
    VLAN_ID_MIN,
    ConfigFormat,
    Interface,
    VlanMode,
)


@dataclass(frozen=True)
class ParsedInterface:
    """What a config says about one interface.

    A subset of Interface's fields: a config rarely states an id, MAC
    address or rate in a form worth trusting, so none of those are
    represented here. `None` means "the config didn't say" and leaves
    the matching field on a synced Interface untouched; `vlan_mode`
    being set is what decides whether access_vlan/trunk_vlans apply.
    `trunk_vlans_stated` is False when a TRUNK port's config gives no
    finite list (Cisco's `switchport mode trunk` alone, `allowed vlan
    all` or `except`, `add`/`remove` with no list before them, or a list
    past the expansion budget): sync then leaves the port's trunk list as
    it is rather than clearing it (#189).
    """

    name: str
    ip_address: str | None = None
    vlan_mode: VlanMode | None = None
    access_vlan: int | None = None
    trunk_vlans: tuple[int, ...] = ()
    trunk_vlans_stated: bool = True


# The most interfaces one config yields. A device has at most a few
# hundred ports, so this loses nothing real and bounds what a config of
# any size can ask a sync to build.
MAX_INTERFACES = 1024
# The most trunk VLAN memberships one config yields, all interfaces
# together: 256 ports each carrying every VLAN, more than a real device.
MAX_TRUNK_MEMBERSHIPS = 256 * 4094
# The most VLAN IDs one config's lists may expand to, all lines together:
# about a thousand full 1-4094 ranges. Past it, further lists add none.
MAX_EXPANDED_VLANS = 1024 * 4094


_LINES_CHUNK = 1 << 20


_LINE_ENDS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"  # what splitlines() breaks at


def _lines(content: str) -> Iterator[str]:
    """content.splitlines(), a slice at a time, so a config of many short
    lines isn't held twice over as one list of them, whatever its line
    endings. A slice's last piece carries into the next when it has no
    line ending yet, or ends in "\\r" (which a "\\n" may follow), so the
    lines are exactly splitlines()'s."""
    start, size, carry = 0, len(content), ""
    while start < size:
        piece = carry + content[start:start + _LINES_CHUNK]
        start += _LINES_CHUNK
        carry = ""
        if start < size:
            parts = piece.splitlines(keepends=True)
            last = parts[-1] if parts else ""
            if last and (last[-1] not in _LINE_ENDS or last[-1] == "\r"):
                carry = last
        yield from piece[:len(piece) - len(carry)].splitlines()


class _Work:
    """What one parse may still spend expanding VLAN lists."""

    def __init__(self) -> None:
        self.vlans_left = MAX_EXPANDED_VLANS


def parse_interfaces(content: str, config_format: ConfigFormat) -> list[ParsedInterface]:
    """Extract interface configuration from `content`.

    Plain text has no interface syntax to parse and always returns [].
    """
    if config_format is ConfigFormat.CISCO_IOS:
        return _parse_cisco(content)
    if config_format is ConfigFormat.MIKROTIK:
        return _parse_mikrotik(content)
    if config_format is ConfigFormat.UBIQUITI:
        return _parse_ubiquiti(content)
    return []


def interface_match_key(name: str) -> str:
    """The key two interface names are compared by when syncing.

    Lowercased, and for Cisco-style names, reduced to IOS's short
    form: "GigabitEthernet0/1" (as a running-config states it) and
    "Gig0/1" (as interfaces.py names a new router's ports) both become
    "gi0/1", so a real config matches NetPlanner's abbreviated
    defaults without either side being renamed. Names outside the
    known Cisco prefixes — MikroTik's "ether1", Ubiquiti's "eth0" —
    fall through unchanged but lowercased, which is already how those
    vendors' own tooling treats interface names.

    A variant counts only where the name's type ends: the next
    character isn't a letter. So "TenGigE0/1" isn't read as "Ten" plus
    "GigE0/1", and "tenant1" isn't shortened at all. Spaces between the
    type and its number are dropped, so "Gi 0/1" is "gi0/1" (#186).
    """
    lowered = name.strip().lower()
    for variant, canonical in _CISCO_PREFIXES:
        rest = lowered[len(variant) :]
        if lowered.startswith(variant) and not rest[:1].isalpha():
            return canonical + rest.lstrip()
    return lowered


def mirror_interfaces(
    existing: list[Interface], parsed: list[ParsedInterface]
) -> list[Interface]:
    """Apply parsed config values onto a copy of `existing`.

    Matched by interface_match_key(). Where several ports share a key, the
    one named exactly as the config writes it (ignoring case) is the
    match. Otherwise only the exactly named ports count when two or more
    are, else all of them: the only one of those that isn't a terminal is
    the match; if all are terminals, it is a terminal match and nothing
    changes (#315); if several aren't, the match is ambiguous and the
    parsed interface is left out, as sync_outcome() reports (#187). A
    parsed interface matching no existing one becomes a new Interface,
    named exactly as the config wrote it (not abbreviated) since there's
    no existing row to defer to. Order is
    preserved: matched interfaces stay where they were, unmatched parsed
    interfaces are appended in the order they were parsed. A parsed
    interface matching a terminal leaves it as it is; sync_outcome() names
    those for the caller to report.
    """
    result = [replace(iface, trunk_vlans=list(iface.trunk_vlans)) for iface in existing]
    matcher = _Matcher(result)
    for p in parsed:
        found = matcher.find(p.name)
        if not found:
            new_iface = Interface(name=p.name)
            _apply_parsed(new_iface, p)
            result.append(new_iface)
            matcher.add(new_iface)
        elif len(found) == 1:
            _apply_parsed(found[0], p)
    return result


@dataclass(frozen=True)
class SyncOutcome:
    """What mirror_interfaces() does with a parse: how many parsed
    interfaces it applies (matched or added), the terminals it leaves as
    they are (#193), and the parsed names it leaves out, each with the
    ports it could mean: two or more network ports that share its match
    key, none of them the single port named exactly so (#187)."""

    applied: int
    terminals: tuple[str, ...]
    ambiguous: tuple[tuple[str, tuple[str, ...]], ...]


def sync_outcome(existing: list[Interface], parsed: list[ParsedInterface]) -> SyncOutcome:
    """The SyncOutcome of mirror_interfaces(existing, parsed), each name
    once in order."""
    matcher = _Matcher(existing)
    applied = 0
    terminals: list[str] = []
    ambiguous: dict[str, tuple[str, ...]] = {}
    for p in parsed:
        found = matcher.find(p.name)
        if len(found) > 1:
            ambiguous.setdefault(p.name, tuple(iface.name for iface in found))
        elif found and found[0].terminal:
            if found[0].name not in terminals:
                terminals.append(found[0].name)
        else:
            applied += 1
            if not found:  # added as a new port, as mirror_interfaces() does
                matcher.add(Interface(name=p.name))
    return SyncOutcome(applied, tuple(terminals), tuple(ambiguous.items()))


class _Matcher:
    """Finds the port a parsed name matches (#187)."""

    def __init__(self, interfaces: list[Interface]) -> None:
        self._by_key: dict[str, list[Interface]] = {}
        for iface in interfaces:
            self.add(iface)

    def add(self, iface: Interface) -> None:
        self._by_key.setdefault(interface_match_key(iface.name), []).append(iface)

    def find(self, name: str) -> list[Interface]:
        """The ports `name` could mean: none (no match), one (the match),
        or several (ambiguous). Of several sharing its match key, the one
        named exactly so (ignoring case) is the match, or else the one
        that isn't a terminal, a terminal taking no values; with every
        one a terminal, the first stands for them. When two or more are
        named exactly, only those count: a port the config doesn't name
        never takes its values (#315)."""
        candidates = self._by_key.get(interface_match_key(name), [])
        if len(candidates) <= 1:
            return candidates
        wanted = name.strip().lower()
        exact = [iface for iface in candidates if iface.name.strip().lower() == wanted]
        if len(exact) == 1:
            return exact
        named = exact or candidates
        ports = [iface for iface in named if not iface.terminal]
        if not ports:
            return named[:1]
        return ports if len(ports) > 1 else ports[:1]


def _apply_parsed(interface: Interface, parsed: ParsedInterface) -> None:
    # A terminal (field wiring, not a network port) carries no IP or VLAN,
    # as the properties dialog enforces; a config line that happens to
    # match one changes nothing on it (#193).
    if interface.terminal:
        return
    if parsed.ip_address is not None:
        interface.ip_address = parsed.ip_address
    if parsed.vlan_mode is not None:
        interface.vlan_mode = parsed.vlan_mode
        if parsed.vlan_mode is VlanMode.ACCESS and parsed.access_vlan is not None:
            interface.access_vlan = parsed.access_vlan
        elif parsed.vlan_mode is VlanMode.TRUNK and parsed.trunk_vlans_stated:
            interface.trunk_vlans = list(parsed.trunk_vlans)


# ------------------------------------------------------------------- Cisco IOS
# A running-config states the long form ("GigabitEthernet0/1");
# interfaces.py names a new router's default ports with IOS's own
# abbreviation ("Gig0/1"), which is shorter than the long form but
# longer than IOS's minimal short form ("Gi0/1") — so every variant a
# person or a device might actually write has to map to the same
# canonical code, not just the two extremes.
_CISCO_FAMILIES: dict[str, tuple[str, ...]] = {
    # IOS-XR and some IOS-XE releases spell the long forms "GigE",
    # "TenGigE", "FortyGigE" and so on (#186).
    "gi": ("gigabitethernet", "gige", "gig", "gi"),
    # IOS-XE multigigabit and high-speed names, as Catalyst switches state
    # them: TwoGigabitEthernet1/0/1, TwentyFiveGigE1/1/1, FiftyGigabitEthernet1/0/1,
    # HundredGigE1/1/1.
    "tw": ("twogigabitethernet", "twogige", "twogig", "tw"),
    "fi": ("fivegigabitethernet", "fivegige", "fivegig", "fi"),
    "fif": ("fiftygigabitethernet", "fiftygige", "fiftygig", "fif"),
    # IOS-XR abbreviates some types differently from IOS-XE, as its own
    # help text lists them ("short name is TF", "TH", "FH", "BE", "Mg"):
    # those short names are variants of the same families (#280). Its "Fi"
    # (FiftyGigE) can't join: on IOS-XE "Fi" is FiveGigabitEthernet.
    "twe": ("twentyfivegige", "twentyfivegigabitethernet", "twentyfivegig", "twe", "tf"),
    "te": ("tengigabitethernet", "tengige", "tengig", "ten", "te"),
    "fo": ("fortygigabitethernet", "fortygige", "fortygig", "forty", "fo"),
    "hu": ("hundredgigabitethernet", "hundredgige", "hundredgig", "hundred", "hu"),
    "th": ("twohundredgigabitethernet", "twohundredgige", "twohundredgig", "twohundred", "th"),
    "fou": ("fourhundredgigabitethernet", "fourhundredgige", "fourhundredgig", "fou", "fh"),
    "fa": ("fastethernet", "fast", "fa"),
    "eth": ("ethernet", "eth"),
    "se": ("serial", "se"),
    "lo": ("loopback", "lo"),
    "po": ("port-channel", "po"),
    "be": ("bundle-ether", "be"),
    "mg": ("mgmteth", "mg"),
    "tu": ("tunnel", "tu"),
    "vl": ("vlan", "vl"),
}

# Flattened and sorted longest-variant-first, so e.g. "gigabitethernet"
# is tried (and matches) before the shorter "gig" or "gi" entries would
# otherwise match a prefix of it.
_CISCO_PREFIXES: tuple[tuple[str, str], ...] = tuple(
    sorted(
        (
            (variant, canonical)
            for canonical, variants in _CISCO_FAMILIES.items()
            for variant in variants
        ),
        key=lambda pair: -len(pair[0]),
    )
)

# `interface`, or any abbreviation IOS accepts down to `int`, then the
# name, and a second token when the name is a bare type and the number
# follows after a space (`interface Vlan 10`). IOS-XR writes the config of
# a port it doesn't see yet as `interface preconfigure <name>`, the keyword
# abbreviated down to `pre` as the CLI takes it; that is the port's name
# (#282).
_CISCO_IFACE_RE = re.compile(
    r"^int(?:e(?:r(?:f(?:a(?:c(?:e)?)?)?)?)?)?\s+"
    r"(?:pre(?:c(?:o(?:n(?:f(?:i(?:g(?:u(?:r(?:e)?)?)?)?)?)?)?)?)?\s+(?=\S))?"
    r"(\S+)(?:\s+(\d\S*))?",
    re.IGNORECASE,
)
# A name that is no one port: a list (`Ethernet1/1,`) or a dash range
# (`Ethernet1/1-4`, `Gi1/0/1-4`) as NX-OS and hand-typed snippets write.
_CISCO_MULTI_PORT_RE = re.compile(r",|\d-\d")
# IOS-XR writes `ipv4 address`; IOS and IOS-XE `ip address`. The address
# takes a netmask, or on IOS-XR a /prefix as typed by hand (#282).
_CISCO_IP_RE = re.compile(
    r"^\s*ip(?:v4)? address\s+(\d{1,3}(?:\.\d{1,3}){3})"
    r"(?:\s+(\d{1,3}(?:\.\d{1,3}){3})|/(\d{1,2}))"
    r"(?=\s|$)(.*)$",
    re.IGNORECASE,
)
_CISCO_TRUNK_MODE_RE = re.compile(r"^\s*switchport mode trunk\b", re.IGNORECASE)
# IOS emits a bare `switchport trunk allowed vlan <list>` for the initial
# set, then `add`/`remove` continuation lines (when the list is too long
# for one line, or to describe an incremental change) that must merge
# into what came before rather than replace it -- `add`/`remove` are
# captured separately from the VLAN list itself so the handler below
# knows which of the three to do.
_CISCO_TRUNK_VLANS_RE = re.compile(
    r"^\s*switchport trunk allowed vlan\s+(?:(add|remove|except)\b\s*)?(.*)$",
    re.IGNORECASE,
)
_CISCO_ACCESS_VLAN_RE = re.compile(r"^\s*switchport access vlan\s+(\d+)", re.IGNORECASE)


def _parse_cisco(content: str) -> list[ParsedInterface]:
    """Cisco IOS blocks each interface between `interface X` and the
    next `interface` line or a bare `!`, so a bare `!` closes the
    current block early — trailing lines describe the next thing in
    the config, not this interface."""
    interfaces: list[ParsedInterface] = []
    name: str | None = None
    ip_address: str | None = None
    vlan_mode: VlanMode | None = None
    access_vlan: int | None = None
    # A written list keeps its order; after an add or remove it is a set,
    # sorted once when the interface is done.
    trunk_vlans: list[int] | set[int] = []
    # Whether the block states a finite trunk list. IOS's default,
    # `allowed vlan all` and `except`, and those plus or minus a few, mean
    # every VLAN (but some), which no list here represents; so does a list
    # past the expansion budget with nothing stated before it (#189).
    stated = False

    memberships = 0
    work = _Work()

    def flush() -> None:
        nonlocal memberships
        if name is not None:
            memberships += len(trunk_vlans)
            if memberships > MAX_TRUNK_MEMBERSHIPS:
                return
            interfaces.append(
                ParsedInterface(
                    name=name,
                    ip_address=ip_address,
                    vlan_mode=vlan_mode,
                    access_vlan=access_vlan,
                    trunk_vlans=tuple(sorted(trunk_vlans) if isinstance(trunk_vlans, set)
                                      else trunk_vlans),
                    trunk_vlans_stated=stated or vlan_mode is not VlanMode.TRUNK,
                )
            )

    for line in _lines(content):
        iface_match = _CISCO_IFACE_RE.match(line)
        if iface_match:
            flush()
            if len(interfaces) >= MAX_INTERFACES or memberships > MAX_TRUNK_MEMBERSHIPS:
                name = None
                break
            name = iface_match.group(1)
            # A bare type with its number after a space is one name.
            if iface_match.group(2) and name.replace("-", "").isalpha():
                name += iface_match.group(2)
            # `interface range Gi0/1 - 4` (or `int ran ...`), a list or a
            # dash range configures several ports at once; IOS expands it in
            # a saved config, so it only turns up in a hand-written snippet.
            # It names no one port, so its block is skipped rather than read
            # as a bogus port or onto the port above it (#190).
            lowered = name.lower()
            if (len(lowered) >= 2 and "range".startswith(lowered)) or _CISCO_MULTI_PORT_RE.search(
                name
            ):
                name = None
            ip_address, vlan_mode, access_vlan, trunk_vlans = None, None, None, []
            stated = False
            continue
        if name is None:
            continue
        # Only a `!` at column 0 closes the block: IOS-XR closes a sub-mode
        # inside an interface (`ethernet cfm`, `lldp`) with an indented one,
        # and the interface's own lines may follow it (#282).
        if line.rstrip() == "!":
            flush()
            name = None
            continue
        ip_match = _CISCO_IP_RE.match(line)
        if ip_match:
            # A secondary address is an extra one, not the port's own, and
            # a line ipaddress, the netmask check or the host-address rule
            # rejects is a typo: in either case the address read so far
            # stands (#191, #253). A later
            # primary replaces it, as re-entering one does on the device.
            if "secondary" not in ip_match.group(4).lower().split():
                if ip_match.group(2):
                    cidr = _cidr_from_netmask(ip_match.group(1), ip_match.group(2))
                else:
                    cidr = f"{ip_match.group(1)}/{ip_match.group(3)}"
                    cidr = cidr if _is_interface_address(cidr) else None
                ip_address = cidr or ip_address
            continue
        if _CISCO_TRUNK_MODE_RE.match(line):
            vlan_mode = VlanMode.TRUNK
            continue
        trunk_match = _CISCO_TRUNK_VLANS_RE.match(line)
        if trunk_match:
            vlan_mode = VlanMode.TRUNK
            keyword = (trunk_match.group(1) or "").lower()
            text = trunk_match.group(2).strip().lower()
            # IOS's own meanings (#189): "all" and "except" allow every VLAN
            # (but some), and every VLAN plus or minus a few is still no
            # finite list, so each leaves the list unstated and the port's
            # own list stands; "none" states an empty one.
            if not keyword and text in ("all", "none"):
                trunk_vlans, stated = [], text == "none"
                continue
            if keyword == "except":
                trunk_vlans, stated = [], False
                continue
            if keyword in ("add", "remove") and not stated:
                continue
            ids = _parse_vlan_ranges(trunk_match.group(2).rstrip(), work)
            if ids is None:
                continue  # past the work budget: whatever came before stands
            if keyword in ("add", "remove"):
                if not isinstance(trunk_vlans, set):
                    trunk_vlans = set(trunk_vlans)  # once: from here it stays a set
                if keyword == "add":
                    trunk_vlans.update(ids)
                else:
                    trunk_vlans.difference_update(ids)
            elif ids:
                trunk_vlans, stated = ids, True
            # A bare list naming no VLAN (a typo, or nothing at all) is a
            # line IOS rejects, so it changes nothing.
            continue
        access_match = _CISCO_ACCESS_VLAN_RE.match(line)
        if access_match:
            vlan_mode = VlanMode.ACCESS
            vlan = _vlan_number(access_match.group(1))
            if vlan is not None:
                access_vlan = vlan
            continue
    flush()
    return interfaces


def _is_vlan_id(n: int) -> bool:
    """A usable 802.1Q ID. A config can name 0 or 4095, or a typo can,
    but no port carries them, and a plan holding one wouldn't load."""
    return VLAN_ID_MIN <= n <= VLAN_ID_MAX


def _vlan_number(text: str) -> int | None:
    """`text` as a usable VLAN ID, or None when it isn't one. Text that
    looks numeric can still fail to convert (a digit-like character
    int() doesn't take, or more digits than it reads), so the conversion
    is checked here rather than trusted."""
    try:
        n = int(text)
    except ValueError:
        return None
    return n if _is_vlan_id(n) else None


def _parse_vlan_ranges(raw: str, work: _Work) -> list[int] | None:
    """"10,20,30" or "10-12,20" -> [10, 20, 30] / [10, 11, 12, 20].

    IDs outside 1-4094 are dropped, and a range is clipped to it, so
    "0-10" gives 1 to 10 and "1-999999999" stops at 4094. Each ID is
    listed once, in the order it first appears, so the result never
    holds more than 4094 IDs however the list repeats itself.
    """
    # next_unseen[i] leads, through the chain, to the smallest ID >= i not
    # listed yet (VLAN_ID_MAX + 1 when none is left): a range already
    # covered is skipped in one step, and each new ID is visited once.
    if work.vlans_left <= 0:
        return None  # spent: the line contributes nothing, as "except" does
    # An ID with no entry is unseen, so a short list costs little.
    next_unseen: dict[int, int] = {}

    def find(i: int) -> int:
        root = i
        while root in next_unseen:
            root = next_unseen[root]
        while i in next_unseen and next_unseen[i] != root:  # shorten the chain
            next_unseen[i], i = root, next_unseen[i]
        return root

    vlans: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_str, _, end_str = part.partition("-")
            try:
                start, end = int(start_str), int(end_str)
            except ValueError:
                continue
            start, end = max(start, VLAN_ID_MIN), min(end, VLAN_ID_MAX)
        else:
            try:
                start = end = int(part)
            except ValueError:
                continue
            if not _is_vlan_id(start):
                continue
        vlan = find(start) if start <= end else end + 1
        while vlan <= end:
            if work.vlans_left <= 0:
                return None  # a list cut short would be wrong, not shorter
            work.vlans_left -= 1
            vlans.append(vlan)
            next_unseen[vlan] = vlan + 1
            vlan = find(vlan + 1)
    return vlans


# A.B.C.D or A.B.C.D/N, N from 1 to 32 written plainly: VyOS, EdgeOS and
# RouterOS write interface addresses in CIDR form, never with a netmask,
# hostmask or zero-padded prefix after the slash, though ipaddress would
# read them. The Ubiquiti and MikroTik parsers use this rule, and Cisco
# applies the host-address part of it to the CIDR it builds (#253).
_INTERFACE_ADDRESS_RE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}(?:/(?:[1-9]|[12]\d|3[0-2]))?")


# 0.0.0.0/8, "this network": no interface carries an address in it.
_THIS_NETWORK = ipaddress.IPv4Network("0.0.0.0/8")


def _is_interface_address(value: str) -> bool:
    """Whether `value` is an IPv4 host address an interface can carry:
    A.B.C.D or A.B.C.D/N, not a network or broadcast address of its
    prefix (below /31), and not in 0.0.0.0/8 ("this network", which
    takes in the unspecified address), loopback, multicast, reserved or
    the limited broadcast address."""
    if not _INTERFACE_ADDRESS_RE.fullmatch(value):
        return False
    try:
        iface = ipaddress.IPv4Interface(value)
    except ValueError:
        return False
    ip, net = iface.ip, iface.network
    if ip in _THIS_NETWORK or ip.is_loopback or ip.is_multicast or ip.is_reserved:
        return False
    # Below /31 a prefix's first and last addresses are its network and
    # broadcast addresses; a /31 or /32 has neither.
    return not (net.prefixlen < 31 and ip in (net.network_address, net.broadcast_address))


def _cidr_from_netmask(address: str, netmask: str) -> str | None:
    """`address` with `netmask` as a /prefix, or None.

    Only a netmask counts: one or more leading 1 bits, then 0 bits
    (255.255.255.0, /1 to /32). ipaddress would also read a wildcard
    (host) mask such as 0.0.0.255 as /24, and 0.0.0.0 as /0, but IOS
    never writes either on `ip address`, so such a line is a typo, not a
    plausible address (#242). The result must also be a host address an
    interface can carry (#253), or this returns None.
    """
    try:
        mask = int(ipaddress.IPv4Address(netmask))
        network = ipaddress.IPv4Network(f"{address}/{netmask}", strict=False)
    except ValueError:
        return None
    inverted = ~mask & 0xFFFFFFFF
    if mask == 0 or inverted & (inverted + 1):
        return None  # not ones then zeros: a wildcard mask, or all zeros
    cidr = f"{address}/{network.prefixlen}"
    # A host address an interface can carry, by the rule the Ubiquiti and
    # MikroTik parsers use (#253): not a network or broadcast address,
    # loopback, multicast and so on.
    return cidr if _is_interface_address(cidr) else None


# -------------------------------------------------------------------- MikroTik
# RouterOS export scripts set a "current path" with a `/path` line and
# then list commands under it until the next `/path` line — so tracking
# the most recent `/...` line is enough context to know what a command
# is even talking about. `add` and `set` are read on every path, and
# `enable`, `disable` and `remove` on /interface bridge port (#322).
#
# VLAN membership comes from whichever of two independent, commonly
# used RouterOS features the config actually has:
#
# - Bridge VLAN filtering: `/interface bridge port` gives each port a
#   pvid (its untagged/access VLAN); `/interface bridge vlan` lists,
#   per VLAN, which ports carry it `tagged` (trunk membership) and
#   which carry it `untagged` (access membership, overriding pvid for
#   that VLAN specifically). A port tagged for any VLAN is treated as
#   TRUNK — VlanMode has no "trunk with a native VLAN" state distinct
#   from plain trunk, matching how Cisco sync already collapses that
#   same distinction.
# - VLAN sub-interfaces: `/interface vlan add vlan-id=N interface=P`
#   creates a new named interface for tagged traffic on VLAN N over
#   parent P — which also means P itself carries N tagged, i.e. P is
#   a TRUNK member for N, even though the RouterOS config never says
#   "trunk" anywhere.
#
# A port matching neither feature but seen only via a bare pvid is
# still worth recording as ACCESS — simple configs often skip bridge
# VLAN filtering entirely and rely on pvid alone.
_MIKROTIK_PATH_RE = re.compile(r"^/(\S.*)$")
# The command word that turns a path line into a one-line command (#255):
# a whole word right after the menu's own words, set off by a space, tab
# or v7's "/". Only the commands in _MIKROTIK_VERBS are read; the others
# leave the current menu as it was, as any one-line command does on the
# router.
_MIKROTIK_ONE_LINE_RE = re.compile(
    r"^((?:[\w-]+[ \t/]+)*?)"
    r"(add|set|remove|print|enable|disable|unset|move|export|edit|comment"
    r"|reset|get|find|monitor)(?=\s|$)"
)
# The commands read, by a plain prefix test; enable, disable and remove
# only on /interface bridge port, where an entry is named by one
# interface (#322).
_MIKROTIK_VERBS = ("add", "set", "enable", "disable", "remove")
# The words a selector may hold beside its key=value fields: anything
# else (an "or", "||", "!", a bare flag such as `disabled`) could choose
# entries this parser can't tell apart, so the line is left alone.
_MIKROTIK_SELECTOR_WORDS = frozenset({"find", "where", "and"})
# The filters a bridge port selector may hold, all of which are checked.
_MIKROTIK_BRIDGE_PORT_FILTERS = frozenset({"interface", "disabled", "bridge"})
# A positional set, `set 0 ...`: the entry is chosen by its number.
_MIKROTIK_POSITIONAL_RE = re.compile(r"set\s+\d+(?=\s|$)")
# A key starts only where a word does, so a long run of word characters
# with no "=" is scanned once rather than again from each of its letters.
# An unquoted value stops at "]", so `[find interface=ether1]` reads
# ether1, not "ether1]". A quoted value runs to its closing quote past
# any backslash escape, as /export writes `comment="say \"hi\""`, so
# text inside it is never read as a field (#316).
_MIKROTIK_KV_RE = re.compile(r'(?<![\w-])([\w-]+)=("(?:[^"\\]|\\.)*"|[^\s\]]+)')


# The longest command continuation lines are joined into (#256): far
# past any real export's, and it bounds what one logical line can hold.
_MIKROTIK_MAX_JOINED = 64 * 1024


def _mikrotik_lines(content: str) -> Iterator[tuple[str, bool]]:
    """The stripped lines of a RouterOS export, with continuations joined,
    each with whether it began at column 0 (a top-level line, not the
    indented text of a script body).

    /export breaks a long command with a trailing "\\" and goes on, indented,
    on the next line, after a "key=" or even inside a quoted string. As
    RouterOS does, the backslash and the next line's indent are dropped and
    nothing is put in their place (the export writes any space before the
    "\\"), so a field on the continuation isn't lost (#256). Only an odd run
    of trailing backslashes continues a line (an even run is escaped
    backslashes); a comment never continues; a blank line, a comment or a
    /path line ends a run; and a joined line stops growing at
    _MIKROTIK_MAX_JOINED, so one logical line can't hold the whole file.
    """
    pending: list[str] = []
    size = 0
    top = True
    for raw_line in _lines(content):
        stripped = raw_line.strip()
        at_top = raw_line[:1] not in (" ", "\t")
        if pending and (
            not stripped or stripped.startswith("#") or (at_top and stripped.startswith("/"))
        ):
            yield "".join(pending).strip(), top
            pending, size = [], 0
        if not pending:
            top = at_top
        body = (raw_line.lstrip() if pending else raw_line).rstrip()
        backslashes = len(body) - len(body.rstrip("\\"))
        if (
            backslashes % 2 and not stripped.startswith("#")
            and size + len(body) < _MIKROTIK_MAX_JOINED
        ):
            pending.append(body[:-1])
            size += len(body)
            continue
        if pending:
            pending.append(body)
            yield "".join(pending).strip(), top
            pending, size = [], 0
            continue
        yield stripped, top
    if pending:
        yield "".join(pending).strip(), top


class _BridgePort:
    """One /interface bridge port entry as the script leaves it (#322):
    whether it exists (an `add` made it and no `remove` or move took it
    away), whether it is enabled, its bridge and its pvid."""

    def __init__(self) -> None:
        self.exists = True
        self.enabled = True
        self.bridge: str | None = None
        self.pvid: int | None = None

    @property
    def in_bridge(self) -> bool:
        return self.exists and self.enabled


def _mikrotik_selector(line: str, verb: str) -> tuple[str, str] | None:
    """Split `verb [ find ... ] rest` (or `verb numbers=[ ... ] rest`)
    into the selector's text and the rest, or None when the line has no
    selector. A "]" inside a quoted value doesn't end the selector, and
    one that never closes selects nothing: ("", "")."""
    i = len(verb)
    while i < len(line) and line[i] in " \t":
        i += 1
    if line.startswith("numbers=", i):
        i += len("numbers=")
    if not line.startswith("[", i):
        return None
    j, quoted = i + 1, False
    while j < len(line):
        ch = line[j]
        if quoted and ch == "\\":
            j += 1  # the escaped character can't close the quote
        elif ch == '"':
            quoted = not quoted
        elif ch == "]" and not quoted:
            return line[i + 1:j], line[j + 1:]
        j += 1
    return "", ""


def _kv(text: str) -> dict[str, str]:
    """A MikroTik line's key=value fields, the last of a key counting."""
    return {k: v.strip('"') for k, v in _MIKROTIK_KV_RE.findall(text)}


def _top_level(text: str) -> tuple[str, bool]:
    """`text` without its `[ ... ]` groups, which are selectors of other
    entries (`place-before=[ find ... ]`) rather than its own fields, and
    whether a ";" outside quotes and brackets chains another command."""
    kept: list[str] = []
    depth, quoted, chained, i = 0, False, False, 0
    while i < len(text):
        ch = text[i]
        if quoted and ch == "\\":
            if depth == 0:
                kept.append(text[i:i + 2])
            i += 2  # the escaped character can't close the quote
            continue
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch == "[":
            depth += 1
        elif not quoted and ch == "]" and depth:
            depth -= 1
            i += 1
            continue
        elif not quoted and ch == ";" and depth == 0:
            chained = True
        if depth == 0:
            kept.append(ch)
        i += 1
    return "".join(kept), chained


def _bridge_port_target(
    line: str, verb: str, ports: dict[str, _BridgePort]
) -> tuple[str | None, dict[str, str], bool]:
    """The interface a bridge port line is about, the fields it changes,
    and whether the line puts an entry on that interface (making one if
    need be). The line is about nothing, (None, {}, False), unless:

    - it is an `add` for a port with no entry, or a positional set
      (`set 0 ...`), each putting one on its interface=;
    - or its `[ find ... ]` or `numbers=[ ... ]` selector, right after
      the command word, holds only key=value fields joined by `find`,
      `where` or `and`: exactly one interface=, naming a port whose
      entry exists, and at most a disabled= and a bridge= the entry
      matches.

    A line chained to another with ";" is about nothing too."""
    top, chained = _top_level(line)
    if chained:
        return None, {}, False
    if verb == "add" or (verb == "set" and _MIKROTIK_POSITIONAL_RE.match(line)):
        changed = _kv(top)
        name = changed.get("interface")
        port = ports.get(name) if name else None
        # The router refuses a second entry for a port.
        if not name or (verb == "add" and port is not None and port.exists):
            return None, {}, False
        return name, changed, True
    split = _mikrotik_selector(line, verb)
    if split is None:
        return None, {}, False
    selector, rest = split
    pairs = _MIKROTIK_KV_RE.findall(selector)
    keys = [k for k, _ in pairs]
    words = _MIKROTIK_KV_RE.sub(" ", selector).split()
    if (keys.count("interface") != 1 or not set(keys) <= _MIKROTIK_BRIDGE_PORT_FILTERS
            or not set(words) <= _MIKROTIK_SELECTOR_WORDS):
        return None, {}, False
    filters = _kv(selector)
    name = filters["interface"]
    port = ports.get(name)
    if port is None or not port.exists:
        return None, {}, False  # the selector matches nothing on the router
    wanted = filters.get("disabled")
    if wanted is not None and (
            wanted not in ("yes", "true", "no", "false")
            or (wanted in ("yes", "true")) == port.enabled):
        return None, {}, False
    if "bridge" in filters and filters["bridge"] != port.bridge:
        return None, {}, False
    return name, _kv(_top_level(rest)[0]), False


def _parse_mikrotik(content: str) -> list[ParsedInterface]:
    ip_by_name: dict[str, str] = {}
    # Trunk VLANs from /interface bridge vlan, which count only while the
    # port is in the bridge, and from /interface vlan, which always do.
    bridge_trunk_by_name: dict[str, set[int]] = {}
    vlan_trunk_by_name: dict[str, set[int]] = {}
    access_vlan_by_name: dict[str, int] = {}
    bridge_ports: dict[str, _BridgePort] = {}
    # Names a line other than a bridge port noted: by /ip address or
    # /interface vlan, and by /interface bridge vlan.
    named_directly: set[str] = set()
    named_by_bridge_vlan: set[str] = set()
    order: dict[str, None] = {}  # insertion-ordered "seen interface names"
    memberships = 0  # trunk VLAN memberships taken so far, at most
    work = _Work()

    def note(name: str) -> bool:
        """Record `name`; False once MAX_INTERFACES others are known."""
        if name not in order:
            if len(order) >= MAX_INTERFACES:
                return False
            order[name] = None
        return True

    current_path = ""
    for line, top in _mikrotik_lines(content):
        if not line or line.startswith("#"):
            continue
        path = current_path
        path_match = _MIKROTIK_PATH_RE.match(line)
        if path_match:
            # An indented "/..." line is the text of a script body (a
            # source={ ... } block or a wrapped string), not config (#255).
            if not top:
                continue
            rest = path_match.group(1)
            # A one-line command, `/ip address add ...` or v7's
            # `/ip/address/add ...`, runs in that menu without making it
            # the current one, as on the router (#255).
            command = _MIKROTIK_ONE_LINE_RE.match(rest)
            menu = command.group(1) if command else rest
            # RouterOS v7 may write a path with slashes (/ip/address)
            # rather than spaces; both mean the same menu (#250).
            menu = " ".join(menu.lower().replace("/", " ").split())
            if not command:
                current_path = menu
                continue
            # Only the commands in _MIKROTIK_VERBS are read; a ";" chains
            # another command onto the line, whose fields can't be told
            # from this one's.
            text = rest[command.start(2):].strip()
            if command.group(2) not in _MIKROTIK_VERBS or ";" in text:
                continue
            path, line = menu, text
        verb = next((v for v in _MIKROTIK_VERBS if line.startswith(v)), None)
        if verb is None:
            continue
        fields = {k: v.strip('"') for k, v in _MIKROTIK_KV_RE.findall(line)}

        if path == "interface bridge port":
            # A bridge port is named by its one interface=, so a later
            # set, enable, disable or remove that selects that interface
            # changes the same entry, and the script's last word on it
            # counts (#322).
            name, changed, puts = _bridge_port_target(line, verb, bridge_ports)
            if name is None:
                continue
            if puts:
                found = bridge_ports.get(name)
                if found is None:
                    if len(bridge_ports) >= MAX_INTERFACES:
                        continue
                    found = bridge_ports[name] = _BridgePort()
                elif not found.exists:  # a fresh entry after a remove or move
                    found.exists, found.enabled = True, True
                    found.bridge, found.pvid = None, None
                port = found
                # An add is enabled unless it says otherwise; a set keeps
                # the state unless it sets disabled= itself.
                if verb == "add" or "disabled" in changed:
                    port.enabled = changed.get("disabled") not in ("yes", "true")
            elif verb == "remove":
                port = bridge_ports[name]
                port.exists = False
            elif verb in ("enable", "disable"):
                port = bridge_ports[name]
                port.enabled = verb == "enable"
            else:
                port = bridge_ports[name]
                moved = changed.get("interface")
                if moved and moved != name:
                    # The entry moves to another port, which leaves this
                    # one out of the bridge; a port that already has an
                    # entry can't take a second, so the whole line is
                    # refused, its other changes included.
                    target = bridge_ports.get(moved)
                    if (target is not None and target.exists) or (
                            target is None and len(bridge_ports) >= MAX_INTERFACES):
                        continue
                    new = bridge_ports[moved] = _BridgePort()
                    new.enabled, new.bridge, new.pvid = port.enabled, port.bridge, port.pvid
                    port.exists = False
                    name, port = moved, new
                if "disabled" in changed:
                    port.enabled = changed["disabled"] not in ("yes", "true")
            if verb in ("add", "set"):
                if "bridge" in changed:
                    port.bridge = changed["bridge"]
                pvid = changed.get("pvid")
                pvid_number = _vlan_number(pvid) if pvid and pvid.isdigit() else None
                if pvid_number is not None:
                    port.pvid = pvid_number
            # Bridge membership alone is worth recording, like a Cisco
            # `interface X` stanza with nothing else in it, but only
            # while the entry is in the bridge.
            if port.in_bridge:
                note(name)
            continue
        # Any other disabled entry isn't in effect on the router, so it
        # adds nothing: no address (#249), and no bridge VLAN or VLAN
        # interface either, not even a name (#316). The last disabled= on
        # the line counts, one in a [ find ... ] selector included.
        if fields.get("disabled") in ("yes", "true") or verb not in ("add", "set"):
            continue

        if path == "ip address":
            # Only `add` lines are read here (#246). A `set` edits entries
            # chosen by position or by a filter, which can't be resolved
            # without the router's own table, and an /export lists every
            # address as an `add` anyway.
            if not line.startswith("add"):
                continue
            name, address = fields.get("interface"), fields.get("address")
            # Only a host address an interface can carry, as for Ubiquiti
            # (#241): "address=10.0.0/24" or a network address is skipped,
            # and doesn't add the interface on its own. An interface with
            # several addresses keeps the first one added, as the Ubiquiti
            # parser does (#246).
            if (
                name and address
                and _is_interface_address(address) and note(name)
                and name not in ip_by_name
            ):
                ip_by_name[name] = address
                named_directly.add(name)
        elif path == "interface bridge vlan":
            vlan_ids = _parse_vlan_ranges(fields.get("vlan-ids", ""), work)
            if vlan_ids is None:
                continue  # past the work budget: the line adds nothing
            for member in _split_port_list(fields.get("tagged", "")):
                if note(member):
                    named_by_bridge_vlan.add(member)
                    if memberships + len(vlan_ids) <= MAX_TRUNK_MEMBERSHIPS:
                        memberships += len(vlan_ids)
                        bridge_trunk_by_name.setdefault(member, set()).update(vlan_ids)
            for member in _split_port_list(fields.get("untagged", "")):
                if note(member):
                    named_by_bridge_vlan.add(member)
                    if vlan_ids:
                        access_vlan_by_name[member] = vlan_ids[0]
        elif path == "interface vlan":
            parent, vlan_id = fields.get("interface"), fields.get("vlan-id")
            vlan_number = _vlan_number(vlan_id) if vlan_id and vlan_id.isdigit() else None
            if parent and vlan_number is not None and note(parent):
                named_directly.add(parent)
                vlan_trunk_by_name.setdefault(parent, set()).add(vlan_number)

    result: list[ParsedInterface] = []
    for name in order:
        # A port whose bridge port entry ends disabled isn't in the
        # bridge, so the bridge's VLANs and its pvid don't reach it, and
        # it is left out unless another path names it (#322).
        entry = bridge_ports.get(name)
        bridged = entry is None or entry.in_bridge
        if not (name in named_directly or (bridged and (entry or name in named_by_bridge_vlan))):
            continue
        trunk_vlans = set(vlan_trunk_by_name.get(name, ()))
        if bridged:
            trunk_vlans |= bridge_trunk_by_name.get(name, set())
        if trunk_vlans:
            vlan_mode, access_vlan = VlanMode.TRUNK, None
        elif bridged and name in access_vlan_by_name:
            vlan_mode, access_vlan = VlanMode.ACCESS, access_vlan_by_name[name]
        elif entry is not None and entry.in_bridge and entry.pvid is not None:
            vlan_mode, access_vlan = VlanMode.ACCESS, entry.pvid
        else:
            vlan_mode, access_vlan = None, None
        result.append(
            ParsedInterface(
                name=name,
                ip_address=ip_by_name.get(name),
                vlan_mode=vlan_mode,
                access_vlan=access_vlan,
                trunk_vlans=tuple(sorted(trunk_vlans)) if trunk_vlans else (),
            )
        )
    return result


def _split_port_list(raw: str) -> list[str]:
    """RouterOS lists ports in tagged=/untagged= as a bare comma list,
    e.g. "ether2,ether3" — no ranges or quoting, unlike vlan-ids."""
    return [p for p in raw.split(",") if p]


# ------------------------------------------------------------------- Ubiquiti
# Two distinct export shapes both get called Ubiquiti by
# detect_config_format(): VyOS/EdgeOS's flat "set" commands, and the
# same configuration shown as nested brace blocks. Both are parsed;
# whichever the file actually uses contributes results, the other
# simply matches nothing.
# The interface types, shared with format detection (see entities).
_UBIQUITI_IFACE_TYPES = UBIQUITI_INTERFACE_TYPES
# VyOS's "show configuration commands" quotes the address value
# (address '192.0.2.1/24'); EdgeOS's doesn't. Either quote is accepted
# around the address, but only a matching pair, so a stray quote never
# becomes part of it. The rest of the line must be in the exported form.
_UBIQUITI_SET_RE = re.compile(
    rf"^set interfaces (?:{'|'.join(map(re.escape, _UBIQUITI_IFACE_TYPES))}) (\S+)"
    r"(?: vif (\d+))? address (['\"]?)([\d./]+)\3(?:\s|$)"
)
_UBIQUITI_ADDRESS_RE = re.compile(r"""^address\s+(['"]?)([\d./]+)\1;?$""")
# An OpenVPN interface's address is its local-address (#225), in set form
# with an optional subnet-mask on the same line, or in brace form as a
# `local-address A` line or a `local-address A {` block holding a
# `subnet-mask M` line.
_UBIQUITI_OVPN_SET_RE = re.compile(
    r"^set interfaces openvpn (\S+) local-address (['\"]?)([\d.]+)\2(?=\s|$)(.*)$"
)
# What may follow the address on that line: nothing, or a whole
# subnet-mask; anything else (a mask with a /prefix, a stray quote) makes
# the line give nothing rather than the bare address (#225).
_UBIQUITI_OVPN_SET_TAIL_RE = re.compile(r"""^(?:\s+subnet-mask\s+(['"]?)([\d.]+)\1)?\s*$""")
_UBIQUITI_OVPN_LOCAL_RE = re.compile(r"""^local-address\s+(['"]?)([\d.]+)\1;?$""")
_UBIQUITI_OVPN_MASK_RE = re.compile(r"""^subnet-mask\s+(['"]?)([\d.]+)\1;?$""")
_UBIQUITI_IFACE_KEYWORDS = frozenset(_UBIQUITI_IFACE_TYPES)
# Real configs nest a few levels; past this, blocks are counted only.
_UBIQUITI_MAX_DEPTH = 64


def _parse_ubiquiti(content: str) -> list[ParsedInterface]:
    by_name: dict[str, ParsedInterface] = {}

    def keep(name: str, address: str) -> None:
        # The patterns take any run of digits, dots and slashes; only a host
        # address an interface can carry is kept (#180), so "10.0.0/24",
        # "10.0.0.1/33" or "10.0.0.0/24" never syncs onto a port.
        if not _is_interface_address(address):
            return
        # An interface with several addresses keeps the first one in the
        # file (#181): a port holds one address here, and VyOS has no
        # primary address, so this is a fixed rule rather than a guess at
        # one. A skipped value above doesn't block a later valid one.
        if name not in by_name and len(by_name) < MAX_INTERFACES:
            by_name[name] = ParsedInterface(name=name, ip_address=address)

    def ovpn_address(name: str, address: str, mask: str | None) -> None:
        # An OpenVPN local-address, with its subnet-mask if one was given
        # (#225). A bare address is kept; with a mask, A/prefix is kept if
        # the mask is a netmask that leaves a host address, and also turns
        # a bare one kept earlier for the same address into A/prefix; a
        # rejected mask gives nothing new and leaves what was kept.
        if mask is None:
            keep(name, address)
            return
        give_mask(name, address, mask)
        cidr = _cidr_from_netmask(address, mask)
        if cidr:
            keep(name, cidr)

    def settle(entry: tuple[str | None, str]) -> None:
        # A local-address block decided by neither a mask nor a bad mask
        # gives its bare address when it ends: at its "}", at a reset, or
        # at the end of a fragment cut off before it closes.
        name, kind = entry
        if name and kind.startswith("ovpn-local:"):
            keep(name, kind.removeprefix("ovpn-local:"))

    def give_mask(name: str, address: str, mask: str) -> None:
        # An OpenVPN subnet-mask turns the local-address kept for that
        # interface into A/prefix, if it is the one kept and the mask is a
        # netmask that gives a host address (#225).
        kept = by_name.get(name)
        cidr = _cidr_from_netmask(address, mask)
        if kept is not None and kept.ip_address == address and cidr:
            by_name[name] = ParsedInterface(name=name, ip_address=cidr)

    # One pass reads both forms in file order, so "first" is first in the
    # file even where set lines and brace blocks are mixed. Each open block
    # carries the interface name an `address` line directly inside it
    # belongs to, or None, and what kind of block it is,
    # worked out when it opens, so an `address` line costs the same at
    # any depth.
    stack: list[tuple[str | None, str]] = []
    deeper = 0  # blocks open past _UBIQUITI_MAX_DEPTH, counted, not stored
    for raw_line in _lines(content):
        line = raw_line.strip()
        match = _UBIQUITI_SET_RE.match(line)
        if match:
            base, vif, _quote, address = match.groups()
            keep(f"{base}.{vif}" if vif else base, address)
            continue
        ovpn = _UBIQUITI_OVPN_SET_RE.match(line)
        if ovpn:
            tail = _UBIQUITI_OVPN_SET_TAIL_RE.match(ovpn.group(4))
            if tail:
                ovpn_address(ovpn.group(1), ovpn.group(3), tail.group(2))
            continue
        # VyOS and EdgeOS write the interfaces block at column 0, so an
        # "interfaces {" line there starts again from the top level: a stray
        # "{" left unclosed earlier can't hide the interfaces after it.
        if (
            raw_line[:1] not in (" ", "\t") and line.endswith("{")
            and line[:-1].split() == ["interfaces"]
        ):
            for entry in stack:
                settle(entry)
            stack.clear()
            deeper = 0
        if line == "}":
            if deeper:
                deeper -= 1
            elif stack:
                settle(stack.pop())
            continue
        if line.endswith("{") and len(stack) >= _UBIQUITI_MAX_DEPTH:
            deeper += 1  # inside, no address is credited to anything
            continue
        if line.endswith("{"):
            parts = line[:-1].split()
            keyword = parts[0].lower() if parts else ""
            ident = parts[1] if len(parts) >= 2 else None
            outer = stack[-1] if stack else _UBIQUITI_TOP
            local = (ident or "").strip("'\"")
            if (
                keyword == "local-address" and outer[1] == "ovpn" and outer[0]
                and _OVPN_ADDRESS_RE.fullmatch(local)
            ):
                # Decided when the block ends or its subnet-mask is read.
                stack.append((outer[0], "ovpn-local:" + local))
                continue
            stack.append(_ubiquiti_block_name(outer, keyword, ident))
            continue
        top_name, top_kind = stack[-1] if stack and not deeper else (None, "")
        if top_name is not None and top_kind == "ovpn":
            local_match = _UBIQUITI_OVPN_LOCAL_RE.match(line)
            if local_match:
                keep(top_name, local_match.group(2))
                continue
        if (
            top_name is not None and top_kind.startswith("ovpn-local:")
            and line.split()[:1] == ["subnet-mask"]
        ):
            # A whole netmask gives A/prefix; a malformed one gives
            # nothing. Either way the block is decided.
            mask_match = _UBIQUITI_OVPN_MASK_RE.match(line)
            if mask_match:
                ovpn_address(top_name, top_kind.removeprefix("ovpn-local:"),
                             mask_match.group(2))
            stack[-1] = (top_name, "ovpn-local-done")
            continue
        addr_match = _UBIQUITI_ADDRESS_RE.match(line)
        # Only an interface or vif block takes an `address` line; an
        # OpenVPN block's address is its local-address.
        if addr_match and top_name is not None and top_kind in ("iface", "vif"):
            keep(top_name, addr_match.group(2))

    for entry in stack:
        settle(entry)
    return list(by_name.values())


# A plain IPv4 address, the only value a local-address block is read for.
_OVPN_ADDRESS_RE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
# What the top level gives the blocks opened there, as a block's entry.
_UBIQUITI_TOP: tuple[str | None, str] = (None, "top")


def _ubiquiti_block_name(outer: tuple[str | None, str], keyword: str,
                         ident: str | None) -> tuple[str | None, str]:
    """The interface an `address` line directly inside a block opening
    with `keyword ident` belongs to, or None, and the block's kind:
    "interfaces", "iface", "vif", "ovpn" (an OpenVPN interface, whose
    address is its local-address) or "" (anything else). The loop adds
    "ovpn-local:A" for a local-address block still to be decided, and
    "ovpn-local-done" once its subnet-mask has decided it (#225).

    Only an interface block and its `vif N` blocks name one: inside
    ("interfaces", -), ("ethernet", "eth1"), ("vif", "10") an `address`
    line belongs to "eth1.10", VyOS/EdgeOS's own naming for a tagged
    VLAN sub-interface. An interface block counts only directly inside
    the top-level `interfaces {` block, or at the top level of a
    fragment, so a `tunnel 1 {` under an IPsec peer or an `ethernet` block
    under `service` names nothing (#220). Any other block
    (dhcpv6-options, pd, vif-s, firewall, ...) names none, so an `address`
    nested in it is never credited to the interface around it. `outer` is
    what the enclosing block gives; a vif counts only directly inside an
    interface block, not inside another vif. The kind, not a dot in the
    name, tells them apart: an interface may be named eth0.5.
    """
    outer_name, outer_kind = outer
    if keyword == "interfaces" and ident is None and outer_kind == "top":
        return None, "interfaces"
    if keyword in _UBIQUITI_IFACE_KEYWORDS and ident and outer_kind in ("top", "interfaces"):
        # An OpenVPN block has no address lines or vifs; its local-address
        # is read in the loop (#225).
        return ident, "ovpn" if keyword == "openvpn" else "iface"
    if keyword == "vif" and ident and outer_kind == "iface":
        return f"{outer_name}.{ident}", "vif"
    return None, ""
