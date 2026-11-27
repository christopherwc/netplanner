"""Server hardware: what a chassis holds and the parts that go in it.

A server template's "hardware" says how much it takes:

    {"cpu": 2, "dimm": 32, "psu": 2,
     "bays": [{"form": "2.5in", "count": 10}],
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
"""

from __future__ import annotations

from dataclasses import dataclass, field

from netplanner.domain.entities import Component, Interface

CAPACITY_KINDS = {"cpu": "cpu", "memory": "dimm", "psu": "psu", "drive": "bay"}
POSITIONAL_KINDS = ("controller", "boot", "nic", "gpu")


@dataclass(frozen=True)
class HwSlot:
    """One named place a positional part goes: "Slot 3" (pcie), "OCP" (ocp)."""

    id: str
    kind: str  # pcie, ocp, controller, boot


@dataclass(frozen=True)
class ServerHardware:
    cpu: int = 0
    dimm: int = 0
    psu: int = 0
    bays: tuple[tuple[str, int], ...] = ()  # (form factor, count)
    slots: tuple[HwSlot, ...] = ()

    @classmethod
    def parse(cls, data: dict) -> ServerHardware:
        return cls(
            cpu=data.get("cpu", 0),
            dimm=data.get("dimm", 0),
            psu=data.get("psu", 0),
            bays=tuple((b["form"], b["count"]) for b in data.get("bays", [])),
            slots=tuple(HwSlot(s["id"], s["kind"]) for s in data.get("slots", [])),
        )

    def summary(self) -> str:
        """"2 sockets, 32 DIMM slots, 10x 2.5in bays, 3 PCIe + OCP"."""
        bits = []
        if self.cpu:
            bits.append(f"{self.cpu} socket{'s' if self.cpu != 1 else ''}")
        if self.dimm:
            bits.append(f"{self.dimm} DIMM slots")
        bits += [f"{n}x {form} bays" for form, n in self.bays]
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
    form: str = ""  # drives: the bay form factor they need ("2.5in", "E3.S", "3.5in")
    slot_kinds: tuple[str, ...] = ()  # positional parts: slot kinds they fit
    # NIC: (name with {slot}/{n}, count, Mbps, cage form or None)
    ports: tuple[tuple[str, int, int | None, str | None], ...] = ()

    @classmethod
    def parse(cls, data: dict) -> Part:
        return cls(
            kind=data["kind"],
            model=data["model"],
            detail=data.get("detail", ""),
            capacity_gb=data.get("capacity_gb"),
            cores=data.get("cores"),
            form=data.get("form", ""),
            slot_kinds=tuple(data.get("slot_kinds", [])),
            ports=tuple(
                (g["name"], g.get("count", 1), g.get("speed"), g.get("form"))
                for g in data.get("ports", [])
            ),
        )

    @property
    def label(self) -> str:
        return f"{self.model} — {self.detail}" if self.detail else self.model

    def build_interfaces(self, slot: str) -> list[Interface]:
        return [
            Interface(
                name=name.replace("{slot}", slot).replace("{n}", str(n)),
                max_speed_mbps=speed,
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
        resolved: list[Part] = []
        for pool in data.get("pools", []):
            resolved += [Part.parse(p) for p in pools[pool]]
        resolved += [Part.parse(p) for p in data.get("parts", [])]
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
        elif c.kind == "drive" and f"bay:{c.form}" in left:
            left[f"bay:{c.form}"] -= c.quantity
    return left


def free_hw_slots(
    hw: ServerHardware, components: list[Component], kinds: tuple[str, ...]
) -> list[str]:
    """Named slots of `kinds` that no fitted part occupies."""
    used = {c.slot for c in components if c.slot}
    return [s.id for s in hw.slots if s.kind in kinds and s.id not in used]


def capacity_room(hw: ServerHardware, components: list[Component], part: Part) -> int:
    """How many more of a capacity part (CPU, DIMM, drive, PSU) fit."""
    left = capacity_left(hw, components)
    key = f"bay:{part.form}" if part.kind == "drive" else CAPACITY_KINDS[part.kind]
    return max(0, left.get(key, 0))
