"""Core domain entities for network plans.

Plain dataclasses, independent of GUI and persistence layers.
"""

from __future__ import annotations

import base64
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from enum import Enum
from ipaddress import IPv4Network


def new_id() -> str:
    """Generate a unique hex id for any entity (device, link, VLAN...)."""
    return uuid.uuid4().hex


def blank_mac() -> str:
    """Default MAC for a freshly created interface: all zeros.

    Left as a placeholder for the user to fill in with a real or
    generated address; all-zeros is unambiguous and never looks like a
    plausible real address, unlike a randomly generated one.
    """
    return "00:00:00:00:00:00"


# The forms a MAC address is written in, one separator throughout: six
# pairs split by colons, dashes or spaces; three groups of four split by
# dots (Cisco) or dashes (HPE Comware); two groups of six split by a dash
# (HP ProCurve); or twelve hex digits run together.
_MAC_FORMS = re.compile(
    r"[0-9A-Fa-f]{2}([:\- ])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}"
    r"|[0-9A-Fa-f]{4}([.\-])[0-9A-Fa-f]{4}\2[0-9A-Fa-f]{4}"
    r"|[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}"
    r"|[0-9A-Fa-f]{12}"
)


def mac_digits(text: str) -> str | None:
    """The twelve hex digits of the MAC address `text`, in lower case, or
    None when it isn't one. Surrounding spaces are ignored. One address
    written two ways gives the same digits, so compare these (#305)."""
    text = text.strip()
    if _MAC_FORMS.fullmatch(text) is None:
        return None
    return "".join(c for c in text if c not in ":-. ").lower()


def is_mac(text: str) -> bool:
    """True when `text` is a MAC address in a form people write one:
    00:11:22:33:44:55, 00-11-22-33-44-55, 0011.2233.4455, 0011-2233-4455,
    001122-334455, 00 11 22 33 44 55 or 001122334455 (#305)."""
    return mac_digits(text) is not None


# Words in a DeviceType value that are acronyms, kept in capitals in labels.
_LABEL_ACRONYMS = {"ap": "AP", "rex": "REX"}


class DeviceType(Enum):
    """Kinds of equipment available in the palette; each has its own
    color scheme, glyph, auto-name prefix, and default interface set."""

    ROUTER = "router"
    SWITCH = "switch"
    FIREWALL = "firewall"
    SERVER = "server"
    # A blade frame or modular chassis: compute nodes (servers) sit in
    # its bays; see Device.enclosure_id.
    ENCLOSURE = "enclosure"
    ACCESS_POINT = "access_point"
    DISH_RADIO = "dish_radio"
    AP_RADIO = "ap_radio"
    WORKSTATION = "workstation"
    OTHER = "other"
    # Physical security and life safety. Most of these never carry an
    # IP: readers, keypads and door sensors hang off a panel's reader
    # bus or input terminals, which the diagram draws as Serial links.
    ACCESS_CONTROL_PANEL = "access_control_panel"
    SECURITY_CAMERA = "security_camera"
    CARD_READER = "card_reader"
    KEYPAD = "keypad"
    REX_SENSOR = "rex_sensor"
    DOOR_CONTACT = "door_contact"
    FIRE_ALARM_PANEL = "fire_alarm_panel"
    INTRUSION_ALARM_PANEL = "intrusion_alarm_panel"

    @property
    def label(self) -> str:
        """Human-readable name for the palette button.

        Title-casing each word of the value is right except for acronyms,
        which .title() would turn into "Ap" and "Rex": AP (access point)
        and REX (request to exit) keep their capitals.
        """
        return " ".join(_LABEL_ACRONYMS.get(w, w.title()) for w in self.value.split("_"))


class DeviceStatus(Enum):
    """Deployment status of a device, shown as a visual tag on its card."""

    ACTIVE = "active"    # normal type colors, no overlay
    PLANNED = "planned"  # normal type colors + diagonal gray stripe overlay
    BROKEN = "broken"    # normal type colors + alternating red/black stripes

    @property
    def label(self) -> str:
        """Human-readable label for the properties dialog's Status dropdown."""
        return {
            DeviceStatus.ACTIVE: "Active",
            DeviceStatus.PLANNED: "Planned",
            DeviceStatus.BROKEN: "Broken",
        }[self]


# Rates are kept to the kilobit: enough for a T1 (1.544 Mbps) or an E1
# (2.048), and coarse enough that converting a figure between Mbps and
# Gbps never leaves floating-point noise behind.
SPEED_DECIMALS = 3


def normalize_mbps(value: float) -> float | None:
    """A rate as it should be stored: to the kilobit, or None for unset.

    A whole figure comes back as an int, so 1000 is saved as 1000 rather
    than 1000.0 and plan files don't change for whole-number ports. A
    figure that rounds to zero, or is negative, is unset: no port runs
    at nothing.
    """
    rounded = round(value, SPEED_DECIMALS)
    if rounded <= 0:
        return None
    return int(rounded) if rounded.is_integer() else rounded


def best_unit_for(mbps: float) -> int:
    """The unit a figure reads best in: gigabits once it reaches 1000.

    One rule, used by the formatter and by the Speed column's unit
    selector, so a rate is shown the same way wherever it appears.
    """
    return GBPS if mbps >= GBPS else MBPS


def format_speed_value(mbps: float, unit: int) -> str:
    """Just the number, as it should read in `unit`.

    Fixed-point with trailing zeros dropped, never exponent notation: a
    64 kbps channel in Gbps reads 0.000064, which the speed field can
    take back, where 6.4e-05 is text it would refuse.
    """
    text = f"{mbps / unit:.{SPEED_DECIMALS + 3}f}".rstrip("0").rstrip(".")
    return text or "0"


def format_speed_mbps(mbps: float) -> str:
    """Render a Mbps figure in whichever unit reads better."""
    unit = best_unit_for(mbps)
    return f"{format_speed_value(mbps, unit)} {'Gbps' if unit == GBPS else 'Mbps'}"


# What "1 unit" is worth in Mbps, for the unit selector and for reading
# bare numbers. Gbps leads: ports are specified in gigabits far more
# often than megabits.
GBPS = 1000
MBPS = 1

# What a port states for itself when nothing else is known. One gigabit
# is both the commonest access port and the rate the old type-derived
# default produced, so a port built without a stated rate describes
# itself the same way it did before the rate became a field.
DEFAULT_MAX_SPEED_MBPS = 1_000

# The usable 802.1Q VLAN IDs: 0 and 4095 are reserved.
VLAN_ID_MIN, VLAN_ID_MAX = 1, 4094


def negotiated_speed_mbps(a: Interface | None, b: Interface | None) -> float | None:
    """The usable rate of a link between two interfaces: the slower end.

    A 10G port patched into a 1G port runs at 1G, so a link's throughput
    is the minimum of its two ends. Interfaces with no fixed rate
    (wireless) are ignored rather than treated as zero: a dish linked to
    a 1G port is limited by the radio, but by an amount NetPlanner can't
    know, so the wired end is the best available estimate. When neither
    end has a fixed rate, the result is None ("not set").
    """
    return negotiate_rates(
        a.speed_mbps if a else None,
        b.speed_mbps if b else None,
    )


def negotiate_rates(a_mbps: float | None, b_mbps: float | None) -> float | None:
    """The negotiation rule itself, over two bare rates.

    Separated so the interfaces table can show what a port will
    negotiate while it is being edited, without inventing a second
    definition that could drift from the one links use.
    """
    speeds = [rate for rate in (a_mbps, b_mbps) if rate is not None]
    return min(speeds) if speeds else None


class VlanMode(Enum):
    """How an interface handles VLAN tagging."""

    ACCESS = "access"  # untagged traffic for a single VLAN
    TRUNK = "trunk"    # tagged traffic for multiple VLANs

    @property
    def label(self) -> str:
        """Human-readable label for the interfaces table's VLAN mode dropdown."""
        return {VlanMode.ACCESS: "Access", VlanMode.TRUNK: "Trunk"}[self]


class LinkType(Enum):
    """Physical media of a connection; each renders with a distinct
    line color and dash pattern (see export.styles.LINK_STYLES)."""

    ETHERNET = "ethernet"
    FIBER = "fiber"
    WIRELESS = "wireless"
    SERIAL = "serial"
    WAN = "wan"


# Every character str.splitlines() treats as a line boundary, "\r\n" as one.
# The one definition of a line break: text boxes and site notes break
# lines at it, and export.labels.one_line turns it into a space.
LINE_BREAK = re.compile("\r\n|[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")


def split_paragraphs(text: str) -> list[str]:
    """`text` split at each line break, as its author means one (#132).

    Text was split at "\\n" alone (a "\\r\\n" also worked, as the word
    wrap dropped its "\\r"). A lone "\\r", U+2028 and the other breaks
    str.splitlines() knows drew as a space between words instead. Like
    split("\\n"), a trailing break leaves an empty last paragraph, so a
    blank line typed at the end still shows.
    """
    return LINE_BREAK.split(text)


@dataclass
class TextBox:
    """A free-floating text annotation placed on the canvas.

    Unlike devices, text boxes are not part of the network topology —
    they carry no ports and no links, and never appear in validation or
    graph queries. They exist purely to label regions of a diagram
    ("DMZ", "Rack 3 — scheduled for replacement Q3"), so they live in a
    plain list on the plan rather than as graph nodes.
    """

    text: str = ""
    x: float = 0.0
    y: float = 0.0
    width: float = 200.0     # wrap width in canvas units; height follows the text
    font_size: float = 11.0
    bold: bool = False
    color: str = "#1a1a1a"   # hex; the palette default reads as body text
    id: str = field(default_factory=new_id)

    @property
    def display_lines(self) -> list[str]:
        """Text split into rendered lines, honoring explicit newlines.

        Word wrapping is applied per paragraph so a long note wraps at
        the box width, while blank lines the user typed are preserved.
        """
        # 0.55 em is a reasonable average glyph width for the sans faces
        # used by all three renderers; bold runs wider, so allow for it or
        # long bold lines overflow the box on the canvas.
        em_ratio = 0.62 if self.bold else 0.55
        chars_per_line = max(8, int(self.width / (self.font_size * em_ratio)))
        lines: list[str] = []
        for paragraph in split_paragraphs(self.text):
            if not paragraph.strip():
                lines.append("")
                continue
            current = ""
            for word in paragraph.split():
                candidate = f"{current} {word}".strip()
                if len(candidate) > chars_per_line and current:
                    lines.append(current)
                    current = word
                else:
                    current = candidate
            # Unconditional: the paragraph was checked non-blank above,
            # so its word loop ran at least once and every branch of that
            # loop leaves `current` holding a word.
            lines.append(current)
        return lines or [""]

    @property
    def height(self) -> float:
        """Rendered height, derived from the wrapped line count."""
        return max(self.font_size * 1.6, len(self.display_lines) * self.font_size * 1.35 + 8)


@dataclass
class Site:
    """A physical or logical location grouping devices.

    Drawn as a resizable box behind everything else on the canvas — a
    backdrop for the equipment that lives in that room, rack, or
    building. Membership is deliberately positional rather than a
    stored device list: users move equipment around constantly, and a
    box that says what it visually contains can't fall out of sync with
    what the diagram shows.
    """

    name: str = ""
    x: float = 0.0
    y: float = 0.0
    width: float = 420.0
    height: float = 320.0
    color: str = "#1a73e8"   # border/label hue; the fill is a light tint of it
    id: str = field(default_factory=new_id)
    notes: str = ""

    def contains_point(self, px: float, py: float) -> bool:
        """Whether a canvas point falls inside this site's box."""
        return self.x <= px <= self.x + self.width and self.y <= py <= self.y + self.height


# Longest side, in pixels, of an underlay's stored picture. A PDF page is
# rasterized to fit and a larger image is scaled down to it on import.
# 4096 keeps an A1 drawing legible at the canvas's 400% zoom ceiling
# while holding a typical floor plan to a few megabytes of PNG — which
# matters, because the picture travels inside every saved plan and
# exported .netplan file, and those are capped (MAX_PROJECT_BYTES).
UNDERLAY_MAX_SIDE_PX = 4096


@dataclass
class Underlay:
    """A floor plan, site map or drawing placed behind the diagram.

    Imported from a PDF page or an image file so equipment can be laid
    out over the real building. Like sites and text boxes it is not
    topology: it carries no ports and never appears in validation.

    The picture is held as PNG bytes, base64-encoded so the dataclass
    serializes through asdict() and JSON like every other entity. PDFs
    are rasterized at import time rather than kept as PDFs, so nothing
    downstream — the exporters in particular — needs a PDF renderer.

    Locked by default: an underlay is something to draw *on*, and one
    that moves when you miss a device by a few pixels is a hazard.
    """

    image_png_b64: str
    name: str = ""            # the source file's name, never its path
    x: float = 0.0
    y: float = 0.0
    width: float = 800.0      # scene units; the picture stretches to fill
    height: float = 600.0
    opacity: float = 0.5      # 0..1; faded toward the page so cards stay readable
    locked: bool = True
    id: str = field(default_factory=new_id)

    @property
    def image_png(self) -> bytes:
        """The decoded PNG bytes."""
        return base64.b64decode(self.image_png_b64)


@dataclass
class Vlan:
    """A named VLAN in the plan-wide catalog (e.g. 10 = "Servers")."""

    vlan_id: int
    name: str
    id: str = field(default_factory=new_id)


@dataclass
class Subnet:
    """An IP subnet, optionally tied to a VLAN from the catalog."""

    cidr: str  # e.g. "10.0.1.0/24"
    name: str = ""
    vlan_id: str | None = None  # references Vlan.id
    id: str = field(default_factory=new_id)

    @property
    def network(self) -> IPv4Network:
        """The parsed network object, for overlap checks and math."""
        return IPv4Network(self.cidr)


class ConfigFormat(Enum):
    """Vendor/format of a stored configuration file.

    Drives syntax highlighting in the viewer and the comment character
    used when detecting the format from file contents.
    """

    PLAIN_TEXT = "text"
    CISCO_IOS = "cisco_ios"
    UBIQUITI = "ubiquiti"
    MIKROTIK = "mikrotik"

    @property
    def label(self) -> str:
        """Human-readable label for the format dropdown."""
        return {
            ConfigFormat.PLAIN_TEXT: "Plain text",
            ConfigFormat.CISCO_IOS: "Cisco IOS",
            ConfigFormat.UBIQUITI: "Ubiquiti",
            ConfigFormat.MIKROTIK: "MikroTik RouterOS",
        }[self]

    @property
    def comment_prefixes(self) -> tuple[str, ...]:
        """Line prefixes that mark a comment in this format."""
        return {
            ConfigFormat.PLAIN_TEXT: ("#",),
            ConfigFormat.CISCO_IOS: ("!",),
            ConfigFormat.UBIQUITI: ("#",),
            ConfigFormat.MIKROTIK: ("#",),
        }[self]


def device_name_key(name: str) -> str:
    """What two device names are compared by to decide they're the same:
    Unicode-normalised, without case or surrounding spaces. Cable labels,
    exports and configs refer to devices by name, and "RTR1" beside "rtr1"
    reads as the same box (#171)."""
    return unicodedata.normalize("NFKC", name).strip().casefold()


_IOS_XR_BANNER_RE = re.compile(r"^!! ios xr (?:admin )?configuration\b", re.MULTILINE)


def detect_config_format(text: str, filename: str = "") -> ConfigFormat:
    """Best-effort guess at a config's vendor from its contents.

    Uses signature lines each vendor emits in exported configs. Falls
    back to PLAIN_TEXT rather than guessing wrong; the user can change it
    with Format… on the device's Configs tab.
    """
    head = "\n".join(text.splitlines()[:80]).lower()

    # Junos is recognised before anything else, so neither the substring
    # checks for other vendors nor the broad Ubiquiti rules below catch it
    # (#232). NetPlanner has no Junos parser, so it is plain text.
    if _JUNOS_RE.search(head):
        return ConfigFormat.PLAIN_TEXT
    # An IOS-XR running-config opens with this banner and has no `version`
    # line; its interface syntax is read as Cisco's (#282). Only a line
    # that starts with it counts, and it is checked before the loose
    # vendor rules below, so a description quoting another vendor's name
    # doesn't win, and one quoting this banner elsewhere doesn't either.
    if _IOS_XR_BANNER_RE.search(head):
        return ConfigFormat.CISCO_IOS

    # MikroTik exports open with "# <date> by RouterOS" and use /path lines,
    # written with spaces or, in RouterOS v7, slashes (#250). Only a line
    # that starts with such a path counts, so a URL holding "/interface/"
    # in another vendor's description or in notes doesn't.
    if "routeros" in head or _MIKROTIK_PATH_LINE_RE.search(head):
        return ConfigFormat.MIKROTIK
    # Cisco IOS uses ! comments plus these near-universal globals.
    if "version " in head and ("service timestamps" in head or "hostname " in head):
        return ConfigFormat.CISCO_IOS
    if "interface gigabitethernet" in head or "spanning-tree mode" in head:
        return ConfigFormat.CISCO_IOS
    # UniFi/EdgeOS/VyOS: brace blocks or "set" commands. A set-command
    # export may open with a comment or many other set lines, so its
    # "set interfaces <type> " lines count anywhere in the file, for any
    # interface type the parser reads (#226).
    if (
        "ubnt" in head or "edgeos" in head or head.startswith("set ")
        or _SET_INTERFACE_RE.search(text)
    ):
        return ConfigFormat.UBIQUITI
    if filename.endswith(".cfg") and "{" in head and "}" in head:
        return ConfigFormat.UBIQUITI
    # An EdgeOS or VyOS config.boot often opens with a long firewall block,
    # so its markers sit past the head (#166): the version footer it ends
    # with (vyatta-config-version on EdgeOS and older VyOS,
    # vyos-config-version on VyOS 1.3 and later), or a top-level brace-style
    # interfaces block with a "<type> NAME {" block inside it, such as
    # ethernet eth0 or wireguard wg0. The search stops where that block
    # closes, so a later block elsewhere doesn't count. A Junos brace
    # config opens each interface with its name alone (ge-0/0/0 {), so
    # this rule doesn't match it. Trailing blank lines don't hide the
    # footer. A brace fragment with no interfaces wrapper counts too when
    # the Ubiquiti parser itself reads an interface address from it
    # (#235), so detection and Sync interfaces agree on indentation, case
    # and nesting: a bare "bridge foo {" or "switch (mode) {" in notes or
    # code gives the parser nothing, and stays plain text.
    tail = "\n".join(text.rstrip().splitlines()[-5:]).lower()
    if "vyatta-config-version" in tail or "vyos-config-version" in tail:
        return ConfigFormat.UBIQUITI
    interfaces = _BRACE_INTERFACES_RE.search(text)
    if interfaces:
        closing = _BRACE_TOP_CLOSE_RE.search(text, interfaces.end())
        end = closing.start() if closing else len(text)
        if _BRACE_INTERFACE_RE.search(text, interfaces.end(), end):
            return ConfigFormat.UBIQUITI
    if _ubiquiti_parser_reads_an_address(text):
        return ConfigFormat.UBIQUITI
    return ConfigFormat.PLAIN_TEXT


def _ubiquiti_parser_reads_an_address(text: str) -> bool:
    """Whether the Ubiquiti parser reads an interface address from the
    start of `text`. Only the first _FRAGMENT_SAMPLE characters are
    looked at: a full config.boot is caught by the rules above, so this
    one is for fragments, which are short, and detection runs on the GUI
    thread for every imported file. A cheap check for an interface-type
    block opener comes first, so ordinary text is never parsed."""
    sample = text[:_FRAGMENT_SAMPLE]
    if not _ANY_INTERFACE_OPENER_RE.search(sample):
        return False
    # Imported here: config_interfaces imports this module.
    from netplanner.domain.config_interfaces import parse_interfaces

    return any(p.ip_address for p in parse_interfaces(sample, ConfigFormat.UBIQUITI))


# How much of a file the fragment rule parses (#235): far more than a
# pasted fragment, and little enough to parse at once.
_FRAGMENT_SAMPLE = 64 * 1024


# A line opening with a MikroTik menu path the parser reads, spaced or
# slashed: /interface ..., /ip address or /ip/address.
_MIKROTIK_PATH_LINE_RE = re.compile(
    r"^/(?:interface|ip[ /]address)(?:[ /\t]|\r?$)", re.MULTILINE
)
# [ \t], not \s: \s also matches newlines, and a run of blank lines then
# made these searches quadratic on a file of up to 16 MiB.
_BRACE_INTERFACES_RE = re.compile(r"^interfaces[ \t]*\{[ \t]*\r?$", re.MULTILINE)
# A Junos export's own markers, in the lowercased head: its version line
# in set form ("set version 21.4r3") or brace form ("version 21.4r3;",
# possibly indented), the "## last commit:" or "## last changed:" header,
# or a Junos interface name after "set interfaces" or opening a block
# (ge-0/0/0, xe-1/0/2, ae0, lo0, irb, reth1, fxp0). VyOS and EdgeOS
# interface names never hold a slash, and theirs follow a type keyword.
# No other vendor's version line ends in ";", and Cisco's has none.
_JUNOS_IFACE = r"(?:[a-z]{2,3}-\d+/\d+/\d+|ae\d+|lo\d+|irb|reth\d+|fxp\d+)"
_JUNOS_RE = re.compile(
    r"^(?:set version [0-9]|[ \t]*version [0-9][^;\n]*;[ \t]*\r?$"
    r"|## last (?:commit|changed):"
    rf"|set interfaces {_JUNOS_IFACE}[ .]|[ \t]*{_JUNOS_IFACE}[ \t]*\{{)",
    re.MULTILINE,
)
# The line closing a top-level block: a "}" at the start of a line.
_BRACE_TOP_CLOSE_RE = re.compile(r"^\}[ \t]*\r?$", re.MULTILINE)
# The VyOS/EdgeOS interface types a static `address` can sit on: one list
# for format detection here and the Ubiquiti parser in config_interfaces
# alike (#179, #226). Not pppoe: EdgeOS nests `pppoe 0 {` inside an
# ethernet block, where it would name an interface "0", and a PPPoE
# session's address is dynamic anyway; nor wwan, whose address is
# dynamic too. openvpn's address is a `local-address`, which the parser
# reads for it (#225).
UBIQUITI_INTERFACE_TYPES = (
    "bonding", "bridge", "dummy", "ethernet", "geneve", "ipv6-tunnel",
    "l2tpv3", "loopback", "macsec", "openvpn", "pseudo-ethernet", "switch",
    "tunnel", "virtual-ethernet", "vti", "vxlan", "wireguard", "wireless",
)
_UBIQUITI_TYPE_ALT = "|".join(re.escape(t) for t in UBIQUITI_INTERFACE_TYPES)
_BRACE_INTERFACE_RE = re.compile(
    rf"^[ \t]+(?:{_UBIQUITI_TYPE_ALT})[ \t]+[^\s{{}}]+[ \t]*\{{[ \t]*\r?$",
    re.MULTILINE,
)
_SET_INTERFACE_RE = re.compile(
    rf"^set interfaces (?:{_UBIQUITI_TYPE_ALT}) ", re.MULTILINE
)
# A "<type> NAME ... {" line at any indent and in any case, as the
# Ubiquiti parser reads one: the gate before it is run on a fragment
# (#235).
_ANY_INTERFACE_OPENER_RE = re.compile(
    rf"^[ \t]*(?:{_UBIQUITI_TYPE_ALT})[ \t][^\n{{}}]*\{{[ \t]*\r?$",
    re.MULTILINE | re.IGNORECASE,
)


@dataclass
class ConfigFile:
    """A configuration file stored on a device.

    Content is held in the plan itself rather than as a path reference,
    so a saved plan or exported .netplan travels with its configs and
    stays readable on another machine.
    """

    filename: str  # display name, e.g. "core-sw-running.cfg"
    content: str = ""
    config_format: ConfigFormat = ConfigFormat.PLAIN_TEXT
    source_path: str = ""  # where it was imported from, for reference only
    id: str = field(default_factory=new_id)

    @property
    def line_count(self) -> int:
        """Number of lines, shown in the config list."""
        return len(self.content.splitlines())

    @property
    def size_label(self) -> str:
        """Compact size description for the config list."""
        chars = len(self.content)
        if chars < 1024:
            return f"{chars} B"
        return f"{chars / 1024:.1f} KB"


@dataclass
class Transceiver:
    """The pluggable module fitted in a port: an SFP, a QSFP28, a DAC.

    Stored as a snapshot of the catalog entry it was picked from (see
    domain.catalog.optics), the way a Component is: a plan states what
    is plugged in even on a build whose catalog no longer lists that
    part, and opens the same on any machine.

    `media` is the class of cable it drives: "mmf" (multimode fiber),
    "smf" (singlemode), "copper" (twisted pair), or "dac"/"aoc" for a
    direct-attach or active optical cable, where module and cable are
    one assembly. `reach_m` is its rated distance per cable type, keyed
    by the media catalog's keys ("om3": 300, "os2": 10000).
    """

    model: str  # "SFP-10G-SR", or the standard itself for a generic part
    standard: str  # "10GBASE-SR"
    form: str  # "SFP+": what cage it plugs into
    rate_mbps: int
    media: str  # mmf, smf, copper, dac, aoc
    manufacturer: str = ""
    connector: str = ""  # "LC duplex", "MPO-12", "RJ45"
    wavelength_nm: int | None = None
    reach_m: dict[str, float] = field(default_factory=dict)

    @property
    def integral(self) -> bool:
        """Module and cable are one assembly (DAC, AOC): no separate cable."""
        return self.media in ("dac", "aoc")

    @property
    def label(self) -> str:
        """"SFP-10G-SR (10GBASE-SR)", or just the standard for a generic part."""
        return self.model if self.model == self.standard else f"{self.model} ({self.standard})"


@dataclass
class Interface:
    """A single port on a device.

    Interfaces are referenced by id from Link endpoints, so an interface
    keeps its identity across edits (renaming a port does not detach its
    cable).
    """

    name: str  # e.g. "eth0", "Gig0/1", "wlan0"
    ip_address: str | None = None  # CIDR notation, e.g. "10.0.1.1/24"
    mac_address: str = field(default_factory=blank_mac)
    subnet_id: str | None = None  # references Subnet.id
    vlan_mode: VlanMode = VlanMode.ACCESS
    access_vlan: int = 1  # VLAN carried untagged when vlan_mode is ACCESS
    trunk_vlans: list[int] = field(default_factory=list)  # tagged VLANs when TRUNK
    # The fastest this port can run, in Mbps. A port's whole physical
    # specification: a 2.5G access port, a 200 Mbps licensed radio, a
    # T1 at 1.544 and a rate-limited handoff each say what they are, in
    # a figure, to the kilobit (normalize_mbps). None
    # means the rate is unknown — a radio nobody has measured yet — and
    # is carried as unknown rather than guessed.
    max_speed_mbps: float | None = DEFAULT_MAX_SPEED_MBPS
    # A terminal rather than a network port: field wiring (a reader
    # bus, a dry-contact input, an alarm zone) or a serial console. It
    # has no IP, MAC or VLAN, so cards, the VLAN legend and the editor
    # leave those out.
    terminal: bool = False
    # The physical socket: "RJ45" for fixed copper, or the cage a module
    # plugs into ("SFP+", "QSFP28"). None when nothing has said, which
    # accepts any module and is never flagged.
    cage: str | None = None
    transceiver: Transceiver | None = None  # the module fitted in the cage
    id: str = field(default_factory=new_id)

    @property
    def speed_mbps(self) -> float | None:
        """The port's own rate, before the far end has any say.

        A module slower than its cage caps it: a 1G SFP in a 10G SFP+
        cage runs at 1G. A port with no stated rate takes the module's.
        """
        if self.transceiver is None:
            return self.max_speed_mbps
        if self.max_speed_mbps is None:
            return self.transceiver.rate_mbps
        return min(self.max_speed_mbps, self.transceiver.rate_mbps)

    @property
    def speed_label(self) -> str:
        """How this port's rate reads in menus and pickers.

        A port whose rate was never established says so, rather than
        offering a figure nobody established.
        """
        speed = self.speed_mbps
        if speed is None:
            return "rate unknown"
        return format_speed_mbps(speed)

    def vlan_summary(self) -> str:
        """Short human-readable VLAN description for cards and menus."""
        if self.vlan_mode is VlanMode.TRUNK:
            if self.trunk_vlans:
                ids = ",".join(str(v) for v in sorted(self.trunk_vlans))
                return f"Trunk: {ids}"
            return "Trunk: (none)"
        return f"VLAN {self.access_vlan}"


# What a Component is, which also says which kind of slot it takes.
COMPONENT_KINDS = ("cpu", "memory", "drive", "controller", "boot", "nic", "gpu", "psu")


@dataclass
class Component:
    """A part fitted inside a device: CPUs, DIMMs, drives, a RAID
    controller, a NIC card, power supplies.

    One row per kind of part: sixteen identical DIMMs are one Component
    with quantity 16. `slot` names where a positional part sits ("Slot 3",
    "OCP", "Front RAID"); capacity parts (CPUs, DIMMs, drives, PSUs) leave
    it empty and are counted against the chassis' sockets, DIMM slots and
    bays. A NIC card lists the interfaces it added in `interface_ids`, so
    removing the card can take its ports with it.
    """

    kind: str  # one of COMPONENT_KINDS
    model: str
    quantity: int = 1
    slot: str = ""
    detail: str = ""  # "32 cores, 2.1 GHz, 270 W" / "64 GB DDR5-6400 RDIMM"
    capacity_gb: float | None = None  # per unit, for totals: RAM or drive size
    cores: int | None = None  # per CPU, for totals
    form: str = ""  # drives: the bay form factor they occupy ("2.5in", "E3.S")
    interface_ids: list[str] = field(default_factory=list)
    id: str = field(default_factory=new_id)


def _size(gb: float, *, binary: bool) -> str:
    """A capacity the way it is sold: memory in binary units (1536 GB ->
    "1.5 TB"), drives in decimal ones (3840 GB -> "3.84 TB")."""
    unit = 1024 if binary else 1000
    if gb >= unit:
        return f"{round(gb / unit, 2):g} TB"
    return f"{gb:g} GB"


def sized_model(kind: str, model: str, capacity_gb: float | None) -> str:
    """A part's model as a list shows it: "3.84 TB NVMe SSD".

    Drives are sold by size, but a catalog drive's model ("NVMe SSD")
    doesn't say it, so without the size a 960 GB and a 61.44 TB drive read
    the same. Memory models already name their size, and other kinds
    have none.
    """
    if kind == "drive" and capacity_gb:
        return f"{_size(capacity_gb, binary=False)} {model}"
    return model


def hardware_summary(components: list[Component]) -> str:
    """One line for a card: "2x Xeon 6737P · 512 GB RAM · 8x 3.84 TB NVMe SSD".

    CPUs and drives by model and count, memory as a total; controllers,
    NICs and power supplies are left to the Hardware tab.
    """
    parts = []
    for c in components:
        if c.kind == "cpu":
            parts.append(f"{c.quantity}x {c.model}")
    ram = sum((c.capacity_gb or 0) * c.quantity for c in components if c.kind == "memory")
    if ram:
        parts.append(f"{_size(ram, binary=True)} RAM")
    for c in components:
        if c.kind == "drive":
            # A part number says nothing on a card; a model like "NVMe SSD"
            # or "Boot SSD" already does, so it is kept.
            named = drive_type(c.detail) if _is_part_number(c.model) else ""
            parts.append(f"{c.quantity}x {sized_model(c.kind, named or c.model, c.capacity_gb)}")
    return " · ".join(parts)


def _is_part_number(model: str) -> bool:
    """"4XB7B07612" or "P63930-B21", not "NVMe SSD": one word with a digit."""
    return bool(model) and not any(ch.isspace() for ch in model) and any(
        ch.isdigit() for ch in model)


_ENDURANCE = (("Very Read Optimized", "VRO"), ("Read Optimized", "RO"),
              ("Read Intensive", "RI"), ("Mixed Use", "MU"), ("Write Intensive", "WI"))
_RPM = re.compile(r"\d+(\.\d+)?K")


def drive_type(detail: str) -> str:
    """A drive's kind from its description: "SAS SSD MU", "SATA HDD 7.2K SED".

    Vendor drives are modelled by part number, which says nothing on a
    card, while the description does ("2.5in VA Mixed Use SAS 24Gb HS
    SSD"). Interface and medium, then an HDD's speed or an SSD's endurance
    class, then SED or FIPS. That tells most drives of one size apart, but
    not all: two product lines of the same class still read alike, and the
    Hardware tab keeps the part number. Empty when the description names no
    interface and medium. Linear in the description's length.
    """
    words = detail.split()
    interface = next((w for w in words if w in ("NVMe", "SAS", "SATA")), "")
    if not interface:
        return ""
    after = words[words.index(interface) + 1:]
    medium = next((w for w in after if w in ("SSD", "HDD")), "")
    if not medium:
        return ""
    extra = []
    if medium == "HDD":
        extra += [w for w in words if _RPM.fullmatch(w)][:1]
    else:
        extra += [short for phrase, short in _ENDURANCE if phrase in detail][:1]
    # Lenovo writes "SED", HPE "Self-encrypting".
    if "SED" in words or "Self-encrypting" in words:
        extra.append("SED")
    if "FIPS" in words:
        extra.append("FIPS")
    return " ".join([interface, medium, *extra])


@dataclass
class Device:
    """A piece of equipment on the canvas.

    Rendered as a multi-section card (see export.nodecard) showing its
    name, model, type, native VLAN, loopback, interfaces, and notes;
    its status tag (Active/Planned/Broken) controls the stripe overlay.
    """

    name: str
    device_type: DeviceType = DeviceType.OTHER
    site_id: str | None = None
    interfaces: list[Interface] = field(default_factory=list)
    # Canvas position (used by GUI and renderer)
    x: float = 0.0
    y: float = 0.0
    notes: str = ""  # free-form text shown in its own card section
    device_model: str = ""  # e.g. "C9300-48P" or "ISR 4331", shown under the name
    manufacturer: str = ""  # e.g. "Cisco"; set when placed from a template
    loopback_ip: str | None = None  # CIDR, e.g. "10.255.0.1/32"; not tied to a physical interface
    native_vlan: int = 1  # device-wide native/management VLAN, shown on the card
    status: DeviceStatus = DeviceStatus.ACTIVE  # deployment tag, shown on the card
    configs: list[ConfigFile] = field(default_factory=list)  # attached config files
    components: list[Component] = field(default_factory=list)  # CPUs, RAM, drives...
    # A compute node seated in a blade enclosure: the enclosure device's
    # id and the bay it occupies ("Bay 3"). None for a free-standing box.
    enclosure_id: str | None = None
    enclosure_bay: str = ""
    id: str = field(default_factory=new_id)

    def interface_by_name(self, name: str) -> Interface | None:
        """Find an interface by display name; None if absent."""
        return next((i for i in self.interfaces if i.name == name), None)

    @property
    def on_network(self) -> bool:
        """False for equipment wired only through field terminals — a
        card reader, a door contact — which has no native VLAN to show.

        A device with no ports at all still counts as networked: nobody
        has said what it is wired with yet, and hiding its native VLAN
        would change how every bare "Other" box has always looked.
        """
        return not self.interfaces or any(not i.terminal for i in self.interfaces)


@dataclass
class Link:
    """A connection between two device interfaces."""

    a_device_id: str
    b_device_id: str
    a_interface_id: str | None = None
    b_interface_id: str | None = None
    link_type: LinkType = LinkType.ETHERNET
    bandwidth_mbps: float | None = None
    # True while the speed is derived from the two interfaces' line
    # rates, so it can follow a port upgrade. Cleared as soon as the
    # user types a figure themselves: a measured or contracted rate is
    # real data that must never be silently overwritten.
    bandwidth_auto: bool = True
    label: str = ""
    # The cable run itself: a media catalog key ("cat6a", "om4", "os2")
    # and its length. Both optional; checked against the modules at
    # either end when known (see app.validation).
    cable: str | None = None
    length_m: float | None = None
    id: str = field(default_factory=new_id)
