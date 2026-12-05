"""Transceivers, the cages they plug into, and the cables between them.

optics.json holds three tables:

    cages         a port's socket ("SFP+") and the module forms it takes
                  (["SFP+", "SFP"]). "RJ45" takes none: it is fixed copper.
    media         cable types ("om4", "os2", "cat6a"), each with a class:
                  copper, mmf, smf, or dac/aoc for an assembly whose
                  modules and cable are one part.
    transceivers  modules: the generic IEEE 802.3 types with the reach the
                  standard gives them, and vendor parts transcribed from
                  their data sheets. Each states its form, rate, media
                  class and reach per cable type, plus source and date.

"builtin" transceivers are not pluggable: they are the PHY of a fixed
RJ45 port, chosen by the port's rate, so a copper port's reach is
checked by the same rule as a module's.

A module that fits physically does not always work: 1G in an SFP28 cage
is up to the platform. The checks built on this table therefore warn
and never refuse (see app.validation).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from netplanner.domain.entities import Interface, Link, LinkType, Transceiver
from netplanner.persistence.checks import check_keys

OPTICS_FILE = "optics.json"
# The keys each object in optics.json may hold; any other is refused (see
# netplanner/schemas/catalog-optics-v1.schema.json).
OPTICS_FILE_KEYS = ("note", "cages", "media", "transceivers")
MEDIA_KEYS = ("key", "label", "class", "link_type")
TRANSCEIVER_KEYS = ("model", "manufacturer", "standard", "form", "rate_mbps", "media",
                    "connector", "wavelength_nm", "reach_m", "source", "checked", "builtin")


@dataclass(frozen=True)
class Media:
    """A kind of cable a link can be run in."""

    key: str  # "om4"
    label: str  # "OM4 multimode (50/125, laser-optimized)"
    media_class: str  # copper, mmf, smf, dac, aoc
    link_type: LinkType  # how a link run in it is drawn


@dataclass(frozen=True)
class TransceiverSpec:
    """A catalog module, with where its figures came from."""

    part: Transceiver
    source: str
    checked: str
    builtin: bool = False

    @property
    def key(self) -> str:
        """Stable identifier: the manufacturer and model."""
        return f"{self.part.manufacturer}/{self.part.model}"

    @property
    def label(self) -> str:
        maker = f"{self.part.manufacturer} " if self.part.manufacturer else ""
        return f"{maker}{self.part.label}"

    def build(self) -> Transceiver:
        """A fresh snapshot for a port: its own reach dict, not the catalog's."""
        return Transceiver(**{**self.part.__dict__, "reach_m": dict(self.part.reach_m)})


def _read() -> dict:
    return json.loads(files(__package__).joinpath(OPTICS_FILE).read_text("utf-8"))


@cache
def _doc() -> dict:
    doc = _read()
    check_keys("optics file", doc, OPTICS_FILE_KEYS)
    return doc


@cache
def cages() -> dict[str, tuple[str, ...]]:
    """Cage form factor -> the module forms it takes."""
    return {cage: tuple(forms) for cage, forms in _doc()["cages"].items()}


@cache
def load_media() -> tuple[Media, ...]:
    for m in _doc()["media"]:
        check_keys("cable medium", m, MEDIA_KEYS)
    return tuple(
        Media(m["key"], m["label"], m["class"], LinkType(m["link_type"]))
        for m in _doc()["media"]
    )


def find_media(key: str | None) -> Media | None:
    return next((m for m in load_media() if m.key == key), None)


def _spec(data: dict) -> TransceiverSpec:
    check_keys("transceiver", data, TRANSCEIVER_KEYS)
    return TransceiverSpec(
        part=Transceiver(
            model=data["model"],
            standard=data["standard"],
            form=data["form"],
            rate_mbps=data["rate_mbps"],
            media=data["media"],
            manufacturer=data["manufacturer"],
            connector=data["connector"],
            wavelength_nm=data["wavelength_nm"],
            reach_m=dict(data["reach_m"]),
        ),
        source=data["source"],
        checked=data["checked"],
        builtin=data.get("builtin", False),
    )


@cache
def load_transceivers() -> tuple[TransceiverSpec, ...]:
    """Every module in the catalog, built-in RJ45 PHYs included."""
    return tuple(_spec(t) for t in _doc()["transceivers"])


def pluggable() -> list[TransceiverSpec]:
    """Modules a person can fit: everything but the RJ45 PHYs."""
    return [t for t in load_transceivers() if not t.builtin]


def find_transceiver(key: str) -> TransceiverSpec | None:
    return next((t for t in load_transceivers() if t.key == key), None)


def generic(standard: str) -> TransceiverSpec | None:
    """The catalog's generic module for an IEEE type: what a template means
    by a port with built-in optics ("optic": "10GBASE-SR")."""
    return next(
        (t for t in pluggable() if not t.part.manufacturer and t.part.standard == standard),
        None,
    )


def fits(cage: str | None, form: str) -> bool:
    """Whether a module of `form` goes in `cage`. An unstated cage takes
    anything: nothing is known that says otherwise."""
    if cage is None or cage not in cages():
        return True
    return form in cages()[cage]


def transceivers_for(cage: str | None) -> list[TransceiverSpec]:
    """Modules that fit a cage, fastest first, generic types before parts."""
    found = [t for t in pluggable() if fits(cage, t.part.form)]
    return sorted(found, key=lambda t: (-t.part.rate_mbps, t.part.manufacturer, t.part.model))


def port_phy(iface: Interface) -> Transceiver | None:
    """What actually drives the cable from this port.

    The fitted module if there is one; for a fixed RJ45 port, the BASE-T
    PHY its rate implies; otherwise nothing is known.
    """
    if iface.transceiver is not None:
        return iface.transceiver
    if iface.cage != "RJ45" or iface.max_speed_mbps is None:
        return None
    builtin = next(
        (
            t for t in load_transceivers()
            if t.builtin and t.part.rate_mbps == iface.max_speed_mbps
        ),
        None,
    )
    return builtin.part if builtin else None


def cable_problems(phy: Transceiver, link: Link) -> list[str]:
    """What is wrong with running `link`'s cable from a port driven by `phy`.

    Empty when nothing is wrong or the cable is not stated. Each entry
    reads as the end of a sentence about the port: "is a 10GBASE-SR
    module, which needs multimode fiber, but the cable is Cat6A".
    """
    media = find_media(link.cable)
    if media is None:
        return []
    if media.media_class != phy.media:
        return [
            f"is {phy.label}, which needs {_CLASS_NAMES[phy.media]}, "
            f"but the cable is {media.label}"
        ]
    reach = _rated_reach(phy, media)
    if reach is None:
        return [f"is {phy.label}, which is not rated for {media.label}"]
    if link.length_m is not None and link.length_m > reach:
        return [
            f"is {phy.label}, rated for {reach:g} m over {media.label}, "
            f"but the run is {link.length_m:g} m"
        ]
    return []


def _rated_reach(phy: Transceiver, media: Media) -> float | None:
    """The module's reach over `media`, or over the best lower grade it is
    rated for: a part rated on OM3 reaches at least that far on OM4.
    Load order is grade order within a class (OM1 < ... < OM5)."""
    same_class = [m.key for m in load_media() if m.media_class == media.media_class]
    for key in reversed(same_class[: same_class.index(media.key) + 1]):
        if key in phy.reach_m:
            return phy.reach_m[key]
    return None


_CLASS_NAMES = {
    "copper": "twisted-pair copper",
    "mmf": "multimode fiber",
    "smf": "singlemode fiber",
    "dac": "a direct-attach copper cable",
    "aoc": "an active optical cable",
}
