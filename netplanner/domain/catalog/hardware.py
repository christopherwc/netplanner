"""Server hardware: what a chassis holds and the parts that go in it.

A server template's "hardware" says how much it takes:

    {"cpu": 2, "dimm": 32, "psu": 2,
     "bays": [{"form": "2.5in", "count": 10}],   # "nvme_only": true for NVMe-only bays
     "slots": [{"id": "Slot 1", "kind": "pcie"}, {"id": "OCP", "kind": "ocp"},
               {"id": "Front RAID", "kind": "controller"}, {"id": "BOSS", "kind": "boot"}]}

CPUs, DIMMs, drives and power supplies are *capacity* parts: a row of 16
DIMMs uses 16 of the 32 DIMM slots, and drives use bays of their form
factor. Controllers, boot modules, NIC cards and GPUs are *positional*:
each goes in one named slot of its kind. A NIC card's ports become the
device's interfaces when it is fitted, named "<slot> Port <n>" ("OCP
Port 1", "Slot 3 Port 2") -- servers have no config parser to match, so
one neutral convention serves every vendor.

The parts a family takes are its "options": names of shared pools in
parts.json (CPU families, DIMMs, drives), plus the vendor's own parts
(RAID and boot controllers, NICs, PSUs) listed with the family.

Counts are hard limits: the Hardware tab never offers a 33rd DIMM. The
finer rules -- a CPU's TDP against what the chassis can cool, how DIMMs
spread over memory channels -- are only advice, reported by
compatibility_warnings() when the plan is validated. A chassis that
states no limit ("max_cpu_tdp_w", "dimm_mts_1dpc"/"dimm_mts_2dpc" in its
hardware) is simply not checked against one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from netplanner.domain.catalog import optics
from netplanner.domain.entities import COMPONENT_KINDS, Component, Interface, sized_model
from netplanner.persistence.checks import (
    MAX_CAPACITY_GB,
    MAX_COUNT,
    MAX_SPEED_MBPS,
    CheckError,
    check_bool,
    check_keys,
    check_member,
    check_number,
    check_text,
    check_text_list,
    label,
    located,
    require_list,
    shown,
)

CAPACITY_KINDS = {"cpu": "cpu", "memory": "dimm", "psu": "psu", "drive": "bay"}
POSITIONAL_KINDS = ("controller", "boot", "nic", "gpu")

# The keys each object in the catalog files may hold, and those it must;
# any other is refused (see the catalog schemas in netplanner/schemas).
# The values are checked as a plan file's are, with its bounds, so a
# part fitted from the catalog saves a plan that opens again.
HARDWARE_KEYS = ("cpu", "dimm", "psu", "bays", "slots",
                 "max_cpu_tdp_w", "dimm_mts_1dpc", "dimm_mts_2dpc")
BAY_KEYS = ("form", "count", "nvme_only")
HW_SLOT_KEYS = ("id", "kind")
PART_KEYS = ("kind", "model", "detail", "capacity_gb", "cores", "tdp_w", "memory_channels",
             "single_socket", "mrdimm", "form", "slot_kinds", "ports")
PART_PORT_KEYS = ("name", "count", "speed", "form")
OPTIONS_KEYS = ("pools", "parts")
BAY_REQUIRED = ("form", "count")
HW_SLOT_REQUIRED = ("id", "kind")
PART_REQUIRED = ("kind", "model")
PART_PORT_REQUIRED = ("name",)


def check_speed(what: str, group: dict) -> None:
    """A port's rate, if stated: any a plan file holds, fractional ones
    included (a T1 is 1.544 Mbit/s), and a whole one read as an int."""
    check_number(what, group, "speed", 0, MAX_SPEED_MBPS, optional=True)
    speed = group.get("speed")
    if isinstance(speed, float) and speed.is_integer():
        group["speed"] = int(speed)


def check_port_names(group: dict) -> None:
    """A port group counting more than one port numbers them with {n}."""
    count = group.get("count", 1)
    if count != 1 and "{n}" not in group["name"]:
        raise CheckError(f"a count of {count} needs {{n}} in the name")


def check_form(group: dict) -> None:
    """A port group's form, if stated, is a cage optics.json lists."""
    form = group.get("form")
    if form is not None and form not in optics.cages():
        raise CheckError(f"unknown form {shown(form)}: not a cage in optics.json")


@dataclass(frozen=True)
class HwSlot:
    """One named place a positional part goes: "Slot 3" (pcie), "OCP" (ocp)."""

    id: str
    kind: str  # pcie, ocp, mezz, minimezz, controller, boot


@dataclass(frozen=True)
class ServerHardware:
    cpu: int = 0
    dimm: int = 0
    psu: int = 0
    bays: tuple[tuple[str, int], ...] = ()  # (form factor, count)
    # Bay forms that take NVMe drives only: a direct-connect NVMe backplane
    # has no SAS/SATA lanes (#103). Bays are counted by form, so a chassis
    # has at most one kind of bay per form.
    nvme_only: frozenset[str] = frozenset()
    slots: tuple[HwSlot, ...] = ()
    # Advisory limits, only where the vendor states them (see the docstring).
    max_cpu_tdp_w: int | None = None  # hottest CPU this configuration can cool
    dimm_mts_1dpc: int | None = None  # memory speed with one DIMM per channel
    dimm_mts_2dpc: int | None = None  # ... and with two

    @classmethod
    def parse(cls, data: dict) -> ServerHardware:
        with located("hardware"):
            check_keys("the hardware", data, HARDWARE_KEYS)
            for name in ("cpu", "dimm", "psu"):
                check_number("hardware", data, name, 0, MAX_COUNT, integer=True)
            for name in ("max_cpu_tdp_w", "dimm_mts_1dpc", "dimm_mts_2dpc"):
                check_number("hardware", data, name, 1, MAX_COUNT, integer=True)
            forms: set[str] = set()
            for bay in require_list("hardware", data, "bays"):
                with located(label("bay", bay, "form")):
                    check_keys("a bay", bay, BAY_KEYS, BAY_REQUIRED)
                    check_text("bay", bay, "form")
                    check_number("bay", bay, "count", 1, MAX_COUNT, integer=True)
                    check_bool("bay", bay, "nvme_only")
                    # Bays are counted, and marked NVMe-only, by form (#103).
                    if bay["form"] in forms:
                        raise CheckError("another bay entry has the same form")
                    forms.add(bay["form"])
            for slot in require_list("hardware", data, "slots"):
                with located(label("hardware slot", slot, "id")):
                    check_keys("a hardware slot", slot, HW_SLOT_KEYS, HW_SLOT_REQUIRED)
                    check_text("hardware slot", slot, "id", "kind")
        return cls(
            cpu=data.get("cpu", 0),
            dimm=data.get("dimm", 0),
            psu=data.get("psu", 0),
            bays=tuple((b["form"], b["count"]) for b in data.get("bays", [])),
            nvme_only=frozenset(
                b["form"] for b in data.get("bays", []) if b.get("nvme_only") is True
            ),
            slots=tuple(HwSlot(s["id"], s["kind"]) for s in data.get("slots", [])),
            max_cpu_tdp_w=data.get("max_cpu_tdp_w"),
            dimm_mts_1dpc=data.get("dimm_mts_1dpc"),
            dimm_mts_2dpc=data.get("dimm_mts_2dpc"),
        )

    def bay_label(self, form: str) -> str:
        """"2.5in", or "2.5in NVMe-only" for bays that take NVMe drives only."""
        return f"{form} NVMe-only" if form in self.nvme_only else form

    def summary(self) -> str:
        """"2 sockets, 32 DIMM slots, 10x 2.5in bays, 3 PCIe + OCP"."""
        bits = []
        if self.cpu:
            bits.append(f"{self.cpu} socket{'s' if self.cpu != 1 else ''}")
        if self.dimm:
            bits.append(f"{self.dimm} DIMM slots")
        bits += [f"{n}x {self.bay_label(form)} bays" for form, n in self.bays]
        pcie = sum(1 for s in self.slots if s.kind == "pcie")
        if pcie:
            bits.append(f"{pcie} PCIe")
        if any(s.kind == "ocp" for s in self.slots):
            bits.append("OCP 3.0")
        return ", ".join(bits)


@dataclass(frozen=True)
class Part:
    """Something that can be fitted: a CPU, a DIMM, a drive, a controller..."""

    kind: str  # Component kind: cpu, memory, drive, controller, boot, nic, gpu, psu
    model: str
    detail: str = ""
    capacity_gb: float | None = None
    cores: int | None = None
    tdp_w: int | None = None  # CPUs: thermal design power
    memory_channels: int | None = None  # CPUs: DDR channels per socket
    single_socket: bool = False  # CPUs: a 1-socket-only SKU (no UPI/xGMI links)
    mrdimm: bool = False  # memory: an MRDIMM, which runs at one DIMM per channel only
    form: str = ""  # drives: the bay form factor they need ("2.5in", "E3.S", "3.5in")
    slot_kinds: tuple[str, ...] = ()  # positional parts: slot kinds they fit
    # NIC: (name with {slot}/{n}, count, Mbps, cage form or None)
    ports: tuple[tuple[str, int, int | float | None, str | None], ...] = ()

    @classmethod
    def parse(cls, data: dict) -> Part:
        with located(label("part", data, "model")):
            check_keys("a part", data, PART_KEYS, PART_REQUIRED)
            check_member("part", data, "kind", COMPONENT_KINDS)
            check_text("part", data, "model", "detail", "form")
            check_number("part", data, "capacity_gb", 0, MAX_CAPACITY_GB)
            check_number("part", data, "cores", 0, MAX_COUNT, integer=True)
            for name in ("tdp_w", "memory_channels"):
                check_number("part", data, name, 1, MAX_COUNT, integer=True)
            check_bool("part", data, "single_socket", "mrdimm")
            check_text_list("part", data, "slot_kinds")
            for group in require_list("part", data, "ports"):
                with located(label("port group", group, "name")):
                    check_keys("a port group", group, PART_PORT_KEYS, PART_PORT_REQUIRED)
                    check_text("port group", group, "name", "form")
                    check_number("port group", group, "count", 1, MAX_COUNT, integer=True)
                    check_speed("port group", group)
                    check_port_names(group)
                    check_form(group)
        return cls(
            kind=data["kind"],
            model=data["model"],
            detail=data.get("detail", ""),
            capacity_gb=data.get("capacity_gb"),
            cores=data.get("cores"),
            tdp_w=data.get("tdp_w"),
            memory_channels=data.get("memory_channels"),
            single_socket=data.get("single_socket", False),
            mrdimm=data.get("mrdimm", False),
            form=data.get("form", ""),
            slot_kinds=tuple(data.get("slot_kinds", [])),
            ports=tuple(
                (g["name"], g.get("count", 1), g.get("speed"), g.get("form"))
                for g in data.get("ports", [])
            ),
        )

    @property
    def label(self) -> str:
        """How a picker lists the part: "3.84 TB NVMe SSD — 2.5in NVMe SSD"."""
        model = sized_model(self.kind, self.model, self.capacity_gb)
        return f"{model} — {self.detail}" if self.detail else model

    def build_interfaces(self, slot: str) -> list[Interface]:
        return [
            Interface(
                name=name.replace("{slot}", slot).replace("{n}", str(n)),
                # As in PortSpec.build: a fractional rate is stored as is (#275).
                max_speed_mbps=speed,  # type: ignore[arg-type]
                cage=form,
            )
            for name, count, speed, form in self.ports
            for n in range(1, count + 1)
        ]

    def to_component(self, quantity: int = 1, slot: str = "") -> tuple[Component, list[Interface]]:
        """The Component row for this part, and any interfaces it brings."""
        interfaces = self.build_interfaces(slot) if self.ports else []
        component = Component(
            kind=self.kind,
            model=self.model,
            quantity=quantity,
            slot=slot,
            detail=self.detail,
            capacity_gb=self.capacity_gb,
            cores=self.cores,
            form=self.form,
            interface_ids=[i.id for i in interfaces],
        )
        return component, interfaces


@dataclass(frozen=True)
class ServerOptions:
    """Everything a server family takes, resolved from pools and its own list."""

    parts: tuple[Part, ...] = field(default_factory=tuple)

    @classmethod
    def parse(cls, data: dict, pools: dict[str, list[dict]]) -> ServerOptions:
        with located("options"):
            check_keys("the options", data, OPTIONS_KEYS)
            check_text_list("options", data, "pools")
            resolved: list[Part] = []
            for pool in data.get("pools", []):
                if pool not in pools:
                    raise CheckError(f"options name a pool parts.json doesn't have: {shown(pool)}")
                resolved += [Part.parse(p) for p in pools[pool]]
            resolved += [Part.parse(p) for p in require_list("options", data, "parts")]
        return cls(tuple(resolved))


def capacity_left(hw: ServerHardware, components: list[Component]) -> dict[str, int]:
    """Free capacity: {"cpu": 1, "dimm": 16, "psu": 2, "bay:2.5in": 6}.

    Drives count against the bays of their form factor.
    """
    left = {"cpu": hw.cpu, "dimm": hw.dimm, "psu": hw.psu}
    left.update({f"bay:{form}": n for form, n in hw.bays})
    for c in components:
        if c.kind in ("cpu", "psu"):
            left[c.kind] -= c.quantity
        elif c.kind == "memory":
            left["dimm"] -= c.quantity
        elif c.kind == "drive" and f"bay:{c.form.strip()}" in left:
            # Stripped as unplaced_drives and Validate do, so an edited
            # plan's " 2.5in" counts in one place, not none.
            left[f"bay:{c.form.strip()}"] -= c.quantity
    return left


def unplaced_drives(hw: ServerHardware, components: list[Component]) -> int:
    """How many fitted drives have no bay of their form (#105).

    capacity_left can't count them against any bay, since which bay they
    would take is unknown; Validate says what to fix (see
    compatibility_warnings).
    """
    forms = {form for form, _count in hw.bays}
    return sum(c.quantity for c in components
               if c.kind == "drive" and c.form.strip() not in forms)


def free_hw_slots(
    hw: ServerHardware, components: list[Component], kinds: tuple[str, ...]
) -> list[str]:
    """Named slots of `kinds` that no fitted part occupies."""
    used = {c.slot for c in components if c.slot}
    return [s.id for s in hw.slots if s.kind in kinds and s.id not in used]


def fits_chassis(hw: ServerHardware, part: Part) -> bool:
    """Whether this chassis has anywhere for `part` at all, used or not.

    A family's layouts differ: a direct-attach NVMe model has no RAID
    controller slot, an all-E3.S model no 2.5in bays. Parts that can never
    go in are not offered rather than shown with "no free slot".
    """
    if part.slot_kinds:
        return any(s.kind in part.slot_kinds for s in hw.slots)
    if part.kind == "drive":
        if part.form in hw.nvme_only and not is_nvme(part.model, part.detail):
            return False
        return any(form == part.form for form, _ in hw.bays)
    return True


_NVME = re.compile(r"(?<![a-z0-9])nvme(?![a-z0-9])", re.IGNORECASE)


def is_nvme(model: str, detail: str) -> bool:
    """Whether a drive is NVMe: its model ("NVMe SSD") or description says
    so, in any case and next to any punctuation ("SAS/NVMe", "(NVME)")."""
    return bool(_NVME.search(model) or _NVME.search(detail))


def capacity_room(hw: ServerHardware, components: list[Component], part: Part) -> int:
    """How many more of a capacity part (CPU, DIMM, drive, PSU) fit."""
    left = capacity_left(hw, components)
    key = f"bay:{part.form}" if part.kind == "drive" else CAPACITY_KINDS[part.kind]
    return max(0, left.get(key, 0))


def compatibility_warnings(
    hw: ServerHardware, options: ServerOptions | None, components: list[Component]
) -> list[str]:
    """Advice on a server's fitted parts that counts alone don't catch.

    Each rule runs only on data the catalog states: a CPU without a TDP
    is not checked against the cooling limit, a chassis without stated
    memory speeds gets no figures in its 2DPC note.
    """
    known = {(p.kind, p.model): p for p in options.parts} if options else {}
    cpus = [c for c in components if c.kind == "cpu"]
    sockets = sum(c.quantity for c in cpus)
    dimms = sum(c.quantity for c in components if c.kind == "memory")
    warnings: list[str] = []

    if len({c.model for c in cpus}) > 1:
        warnings.append("processors differ; every socket needs the same CPU model")
    if len({c.model for c in components if c.kind == "memory"}) > 1:
        warnings.append("DIMMs differ; mixing memory types or sizes is unsupported or slower")
    if len({c.model for c in components if c.kind == "psu"}) > 1:
        warnings.append("power supplies differ; redundant PSUs must be the same model")

    for c in cpus:
        part = known.get(("cpu", c.model))
        if part and part.single_socket and sockets > 1:
            warnings.append(f"{c.model} is a 1-socket-only processor; fit just one")
        tdp = part.tdp_w if part else None
        if tdp and hw.max_cpu_tdp_w and tdp > hw.max_cpu_tdp_w:
            warnings.append(
                f"{c.model} is {tdp} W; this configuration cools at most {hw.max_cpu_tdp_w} W"
            )

    # A drive whose form no bay has isn't counted against the bays, so it
    # would otherwise pass silently: a plan saved before a chassis's bays
    # were split (ST250 V3 simple-swap, #64), or a drive moved between
    # templates.
    # A drive with no form is counted against no bay either (#101). The
    # catalog gives every drive a form, so such a drive comes from an edited
    # or imported plan; re-adding it from the catalog sets one.
    bay_forms = {form for form, _count in hw.bays}
    for c in components:
        if c.kind != "drive":
            continue
        form = c.form.strip()
        if not bay_forms:
            warnings.append(f"{c.model} is a drive; this chassis has no drive bays")
        elif form and form not in bay_forms:
            warnings.append(f"{c.model} is a {form} drive; this chassis has no {form} bay")
        elif form in hw.nvme_only and not is_nvme(c.model, c.detail):
            warnings.append(f"{c.model} isn't an NVMe drive; this chassis's {form} bays"
                            " take NVMe only")
        elif not form:
            kinds = " or ".join(sorted(bay_forms))
            warnings.append(
                f"{c.model} has no drive form, so it isn't counted against the {kinds}"
                " bays; remove it and add the drive from the catalog"
            )

    if dimms and not sockets:
        warnings.append("memory is fitted but no processor; DIMMs need a CPU to work")
    elif dimms and hw.cpu:
        # Each socket drives its own share of the DIMM slots.
        usable = hw.dimm * sockets // hw.cpu
        if dimms > usable:
            plural = "s" if sockets != 1 else ""
            warnings.append(
                f"{dimms} DIMMs but only {usable} slots work with {sockets} CPU{plural} fitted"
            )
        mrdimm = any(
            (p := known.get(("memory", c.model))) and p.mrdimm
            for c in components if c.kind == "memory"
        )
        warnings += _population_warnings(hw, known, cpus, sockets, dimms, mrdimm=mrdimm)
    return warnings


def _population_warnings(
    hw: ServerHardware,
    known: dict[tuple[str, str], Part],
    cpus: list[Component],
    sockets: int,
    dimms: int,
    *,
    mrdimm: bool = False,
) -> list[str]:
    """Memory spread: even over sockets, every channel filled, 2DPC speed."""
    if dimms % sockets:
        return [f"{dimms} DIMMs don't divide evenly over {sockets} processors"]
    per_cpu = dimms // sockets
    parts = [known[("cpu", c.model)] for c in cpus if ("cpu", c.model) in known]
    channels = next((p.memory_channels for p in parts if p.memory_channels), None)
    if not channels:
        return []
    if per_cpu % channels:
        return [
            f"{per_cpu} DIMMs per CPU over {channels} memory channels is unbalanced; "
            f"fit {channels} or {2 * channels} per CPU for full bandwidth"
        ]
    if per_cpu > channels and mrdimm:
        return [f"MRDIMMs run at one DIMM per channel only; fit at most {channels} per CPU"]
    if per_cpu > channels:
        speeds = (
            f" ({hw.dimm_mts_2dpc} MT/s instead of {hw.dimm_mts_1dpc})"
            if hw.dimm_mts_1dpc and hw.dimm_mts_2dpc
            else ""
        )
        return [f"two DIMMs per channel: memory runs slower than with one{speeds}"]
    return []
