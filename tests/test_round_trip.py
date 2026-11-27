"""Round-trip guarantee (#58, Phase 1.1).

create → save to SQLite → export .netplan → import → export PDF/PNG gives
an identical plan, for plans Hypothesis generates: devices of every type
with edited ports, transceivers, configs and hardware; cables between
them; sites, text boxes, underlays, VLANs and subnets; names and notes in
any Unicode. "Identical" is every field of every entity, compared through
dataclasses.asdict, not through the serializer under test; the two
exports must match byte for byte.

A failing example is shrunk by Hypothesis to the smallest plan that loses
something, and printed: add it to KNOWN_DIFFERENCES only with a reason,
and never to hide a bug.
"""

from __future__ import annotations

import base64
import dataclasses
import io
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from PIL import Image

from netplanner.app.controller import AppController
from netplanner.domain.catalog.optics import transceivers_for
from netplanner.domain.entities import (
    Component,
    ConfigFile,
    ConfigFormat,
    DeviceStatus,
    DeviceType,
    LinkType,
    Subnet,
    Underlay,
    Vlan,
    VlanMode,
)
from netplanner.domain.model import NetworkPlan
from netplanner.export.pdf_exporter import export_pdf
from netplanner.export.png_exporter import export_png
from netplanner.persistence.project_file import load_project, save_project
from netplanner.persistence.repository import PlanRepository

# Text a user can type or paste: any Unicode except surrogates (which can't
# be encoded) and NUL; kept short so a plan stays quick to render.
TEXT = st.text(st.characters(exclude_categories=("Cs",), exclude_characters="\x00"),
               max_size=24)
COORD = st.floats(min_value=-5000, max_value=5000, allow_nan=False).map(lambda v: round(v, 2))
SIZE = st.floats(min_value=20, max_value=2000, allow_nan=False).map(lambda v: round(v, 2))
VLAN_ID = st.integers(1, 4094)
TRANSCEIVERS = [spec.build() for spec in transceivers_for(None)]


def _tiny_png(colour: tuple[int, int, int]) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 3), colour).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


@st.composite
def plans(draw) -> NetworkPlan:
    """A plan built the way the app builds one: through the controller,
    then edited field by field as the dialogs do."""
    controller = AppController(repository=MagicMock())
    controller.new_plan(draw(TEXT))
    for _ in range(draw(st.integers(0, 5))):
        device = controller.add_device(
            draw(TEXT), draw(st.sampled_from(list(DeviceType))), draw(COORD), draw(COORD))
        device.notes = draw(TEXT)
        device.device_model = draw(TEXT)
        device.manufacturer = draw(TEXT)
        device.loopback_ip = draw(st.none() | st.sampled_from(["10.255.0.1/32", "fd00::1/128"]))
        device.native_vlan = draw(VLAN_ID)
        device.status = draw(st.sampled_from(list(DeviceStatus)))
        for iface in device.interfaces:
            if iface.terminal:
                continue
            iface.ip_address = draw(st.none() | st.sampled_from(
                ["10.0.0.1/24", "192.0.2.7/24", "not an ip"]))
            iface.mac_address = draw(st.sampled_from(
                ["00:00:00:00:00:00", "aa:bb:cc:dd:ee:ff", "AA-BB-CC-00-11-22"]))
            iface.vlan_mode = draw(st.sampled_from(list(VlanMode)))
            iface.access_vlan = draw(VLAN_ID)
            iface.trunk_vlans = draw(st.lists(VLAN_ID, max_size=4, unique=True))
            iface.max_speed_mbps = draw(st.none() | st.integers(1, 800_000))
            if draw(st.booleans()):
                module = draw(st.sampled_from(TRANSCEIVERS))
                iface.cage, iface.transceiver = module.form, module
        device.configs = [
            ConfigFile(filename=draw(TEXT), content=draw(st.text(max_size=200)),
                       config_format=draw(st.sampled_from(list(ConfigFormat))),
                       source_path=draw(st.sampled_from(["", "/srv/configs/core.cfg"])))
            for _ in range(draw(st.integers(0, 2)))
        ]
        device.components = [
            Component(kind=draw(st.sampled_from(["cpu", "memory", "drive", "psu"])),
                      model=draw(TEXT), quantity=draw(st.integers(1, 64)),
                      capacity_gb=draw(st.none() | st.integers(1, 30_000).map(float)))
            for _ in range(draw(st.integers(0, 2)))
        ]
    devices = controller.plan.devices
    for _ in range(draw(st.integers(0, 4)) if len(devices) > 1 else 0):
        a, b = draw(st.sampled_from(devices)), draw(st.sampled_from(devices))
        free_a, free_b = controller.free_interfaces(a.id), controller.free_interfaces(b.id)
        if a.id == b.id or not free_a or not free_b:
            continue
        link = controller.add_link(
            a.id, b.id, draw(st.sampled_from(list(LinkType))), draw(TEXT),
            a_interface_id=draw(st.sampled_from(free_a)).id,
            b_interface_id=draw(st.sampled_from(free_b)).id)
        link.length_m = draw(st.none() | st.floats(0, 10_000, allow_nan=False))
    for _ in range(draw(st.integers(0, 2))):
        site = controller.add_site(draw(TEXT), draw(COORD), draw(COORD),
                                   width=draw(SIZE), height=draw(SIZE))
        site.notes = draw(TEXT)
    for _ in range(draw(st.integers(0, 2))):
        controller.add_textbox(draw(TEXT), draw(COORD), draw(COORD))
    for _ in range(draw(st.integers(0, 1))):
        underlay = Underlay(image_png_b64=_tiny_png((10, 120, 200)), name=draw(TEXT),
                            x=draw(COORD), y=draw(COORD), width=draw(SIZE), height=draw(SIZE),
                            opacity=round(draw(st.floats(0.1, 1.0)), 2),
                            locked=draw(st.booleans()))
        controller.plan.underlays[underlay.id] = underlay
    for vid in draw(st.lists(VLAN_ID, max_size=3, unique=True)):
        controller.plan.add_vlan(Vlan(vlan_id=vid, name=draw(TEXT)))
    controller.set_subnets([
        Subnet(cidr=f"10.{n}.0.0/16", name=draw(TEXT))
        for n in draw(st.lists(st.integers(0, 255), max_size=3, unique=True))
    ])
    return controller.plan


def snapshot(plan: NetworkPlan) -> dict:
    """Every field of every entity, independent of the serializers."""
    def rows(items):
        return sorted((dataclasses.asdict(i) for i in items), key=lambda r: r["id"])

    return {
        "id": plan.id,
        "name": plan.name,
        "devices": rows(plan.devices),
        "links": rows(plan.links),
        "subnets": rows(plan.subnets.values()),
        "vlans": rows(plan.vlans.values()),
        "sites": rows(plan.sites.values()),
        "textboxes": rows(plan.textboxes.values()),
        "underlays": rows(plan.underlays.values()),
    }


def exported(expected: dict) -> dict:
    """What a .netplan file keeps: everything but where each config was
    imported from, a local path the export strips on purpose."""
    copy = dict(expected)
    copy["devices"] = [
        {**device, "configs": [{**cfg, "source_path": ""} for cfg in device["configs"]]}
        for device in expected["devices"]
    ]
    return copy


def _exports(plan: NetworkPlan, folder: Path, tag: str) -> tuple[bytes, bytes]:
    from reportlab import rl_config

    png, pdf = folder / f"{tag}.png", folder / f"{tag}.pdf"
    export_png(plan, png)
    invariant = rl_config.invariant
    rl_config.invariant = 1  # no creation date or random id in the file
    try:
        export_pdf(plan, pdf)
    finally:
        rl_config.invariant = invariant
    return png.read_bytes(), pdf.read_bytes()


@settings(max_examples=60, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(plans())
def test_a_plan_survives_sqlite_netplan_import_and_export_unchanged(plan):
    expected = snapshot(plan)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        db = folder / "plans.db"

        # create → save to SQLite, read back through a separate handle
        writer = PlanRepository(db_path=db)
        writer.save(plan)
        writer.close()
        reader = PlanRepository(db_path=db)
        from_db = reader.load(plan.id)
        reader.close()
        assert snapshot(from_db) == expected, "lost in SQLite"

        # → export .netplan → import
        path = folder / "plan.netplan"
        save_project(from_db, path)
        assert snapshot(load_project(path)) == exported(expected), "lost in .netplan"

        # import through the app, which writes it to the database again
        controller = AppController(repository=PlanRepository(db_path=db))
        controller.import_project(path)
        imported = controller.plan
        controller.repository.close()
        assert snapshot(imported) == exported(expected), "lost on import"
        again = PlanRepository(db_path=db)
        assert snapshot(again.load(plan.id)) == exported(expected), "lost re-saving the import"
        again.close()

        # → export PDF/PNG: the same picture as the plan it started from
        assert _exports(imported, folder, "after") == _exports(plan, folder, "before")
