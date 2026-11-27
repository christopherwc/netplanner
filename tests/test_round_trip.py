"""Round-trip guarantee (#58, Phase 1.1).

create → save to SQLite → export .netplan → import → export PDF/PNG gives
an identical plan, for plans Hypothesis generates: devices of every type
with edited ports, transceivers, configs and hardware; cables between
them; sites, text boxes, underlays, VLANs and subnets; names and notes in
any Unicode. The generator sets every field of every entity, terminal
ports included, and the references between them (a device's site and
enclosure, a port's subnet, a subnet's VLAN, a component's ports).

"Identical" is every field compared through dataclasses.asdict, not
through the serializer under test, with exact types (1, 1.0 and True
differ; floats compare bit for bit) and in the original order, since the
order devices are drawn in is the order they stack. The two exports must
match byte for byte. The one intended difference is exported(): a
.netplan file leaves out where each config was imported from.

A failing example is shrunk by Hypothesis to the smallest plan that
loses something, and printed. In CI (CI set) Hypothesis loads its own
"ci" profile, which derandomizes the examples, so a failure there
reproduces locally with CI=1.
"""

from __future__ import annotations

import base64
import dataclasses
import io
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from PIL import Image

from netplanner.app.controller import AppController
from netplanner.domain.catalog.optics import load_media, transceivers_for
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

# Text a user can type or paste: any Unicode except lone surrogates, which
# UTF-8 can't encode. Short, so a plan stays quick to render.
TEXT = st.text(st.characters(exclude_categories=("Cs",)), max_size=24)
COORD = st.floats(min_value=-5000, max_value=5000, allow_nan=False).map(lambda v: round(v, 2))
SIZE = st.floats(min_value=20, max_value=2000, allow_nan=False).map(lambda v: round(v, 2))
VLAN_ID = st.integers(1, 4094)
TRANSCEIVERS = [spec.build() for spec in transceivers_for(None)]
MEDIA = [media.key for media in load_media()]  # the cable types the app knows


# The colour picker gives #rrggbb, and the loader accepts nothing else.
COLOUR = st.sampled_from(["#00838f", "#c62828", "#ffffff", "#000000"])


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
            iface.name = draw(st.sampled_from([iface.name, draw(TEXT)]))
            iface.terminal = draw(st.booleans())
            iface.ip_address = draw(st.none() | st.sampled_from(
                ["10.0.0.1/24", "192.0.2.7/24", "not an ip"]))
            iface.mac_address = draw(st.sampled_from(
                ["00:00:00:00:00:00", "aa:bb:cc:dd:ee:ff", "AA-BB-CC-00-11-22"]))
            iface.vlan_mode = draw(st.sampled_from(list(VlanMode)))
            iface.access_vlan = draw(VLAN_ID)
            iface.trunk_vlans = draw(st.lists(VLAN_ID, max_size=4, unique=True))
            iface.max_speed_mbps = draw(st.none() | st.integers(1, 800_000))
            fit = draw(st.sampled_from(["none", "cage", "module"]))
            if fit == "cage":
                iface.cage = draw(st.sampled_from(["SFP+", "QSFP28", "RJ45"]))
            elif fit == "module":
                module = draw(st.sampled_from(TRANSCEIVERS))
                iface.cage, iface.transceiver = module.form, module
        device.configs = [
            ConfigFile(filename=draw(TEXT), content=draw(st.text(max_size=200)),
                       config_format=draw(st.sampled_from(list(ConfigFormat))),
                       source_path=draw(st.sampled_from(["", "/srv/configs/core.cfg"])))
            for _ in range(draw(st.integers(0, 2)))
        ]
        device.components = [
            Component(kind=draw(st.sampled_from(["cpu", "memory", "drive", "psu", "nic"])),
                      model=draw(TEXT), quantity=draw(st.integers(1, 64)),
                      slot=draw(TEXT), detail=draw(TEXT),
                      capacity_gb=draw(st.none() | st.floats(0.5, 30_000, allow_nan=False)),
                      cores=draw(st.none() | st.integers(1, 288)),
                      form=draw(st.sampled_from(["", "2.5in", "E3.S 1T", "M.2"])),
                      interface_ids=draw(st.lists(
                          st.sampled_from([i.id for i in device.interfaces]),
                          max_size=2, unique=True)) if device.interfaces else [])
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
        link.cable = draw(st.none() | st.sampled_from(MEDIA))
        if draw(st.booleans()):  # a speed typed by hand rather than derived
            link.bandwidth_auto = False
            link.bandwidth_mbps = draw(st.none() | st.integers(1, 400_000))
    for _ in range(draw(st.integers(0, 2))):
        site = controller.add_site(draw(TEXT), draw(COORD), draw(COORD),
                                   width=draw(SIZE), height=draw(SIZE))
        site.notes = draw(TEXT)
        site.color = draw(COLOUR)
    for _ in range(draw(st.integers(0, 2))):
        box = controller.add_textbox(draw(TEXT), draw(COORD), draw(COORD))
        box.width = draw(SIZE)
        box.font_size = draw(st.floats(6, 72, allow_nan=False))
        box.bold = draw(st.booleans())
        box.color = draw(COLOUR)
    for _ in range(draw(st.integers(0, 1))):
        colour = (draw(st.integers(0, 255)), draw(st.integers(0, 255)), draw(st.integers(0, 255)))
        underlay = Underlay(image_png_b64=_tiny_png(colour), name=draw(TEXT),
                            x=draw(COORD), y=draw(COORD), width=draw(SIZE), height=draw(SIZE),
                            opacity=round(draw(st.floats(0.1, 1.0)), 2),
                            locked=draw(st.booleans()))
        controller.plan.underlays[underlay.id] = underlay
    vlans = [controller.plan.add_vlan(Vlan(vlan_id=vid, name=draw(TEXT)))
             for vid in draw(st.lists(VLAN_ID, max_size=3, unique=True))]
    controller.set_subnets([
        Subnet(cidr=f"10.{n}.0.0/16", name=draw(TEXT),
               vlan_id=draw(st.none() | st.sampled_from([v.id for v in vlans] or [None])))
        for n in draw(st.lists(st.integers(0, 255), max_size=3, unique=True))
    ])
    # The references between entities: a device's site and enclosure, a
    # port's subnet. Ids that point at something real.
    sites = list(controller.plan.sites)
    subnets = list(controller.plan.subnets)
    enclosures = [d for d in devices if d.device_type is DeviceType.ENCLOSURE]
    for device in devices:
        device.site_id = draw(st.none() | st.sampled_from(sites or [None]))
        if enclosures and device.device_type is DeviceType.SERVER and draw(st.booleans()):
            device.enclosure_id = draw(st.sampled_from(enclosures)).id
            device.enclosure_bay = draw(st.sampled_from(["Bay 1", "Bay 12", draw(TEXT)]))
        for iface in device.interfaces:
            iface.subnet_id = draw(st.none() | st.sampled_from(subnets or [None]))
    return controller.plan


def typed(value):
    """`value` with its exact type spelled out, so 1, 1.0 and True differ
    and floats compare bit for bit (0.0 and -0.0 too)."""
    if isinstance(value, dict):
        return {k: typed(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [type(value).__name__, [typed(v) for v in value]]
    if isinstance(value, float):
        return ["float", value.hex()]
    return [type(value).__name__, value]


def snapshot(plan: NetworkPlan) -> dict:
    """Every field of every entity, independent of the serializers, typed
    exactly and in the plan's own order."""
    def rows(items):
        return [typed(dataclasses.asdict(i)) for i in items]

    return {
        "id": typed(plan.id),
        "name": typed(plan.name),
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
    def blank(cfg: dict) -> dict:
        return {**cfg, "source_path": ["str", ""]}

    copy = dict(expected)
    copy["devices"] = [
        {**device, "configs": ["list", [blank(c) for c in device["configs"][1]]]}
        for device in expected["devices"]
    ]
    return copy


@contextmanager
def _repository(db: Path):
    """A repository closed however the step ends: a failing example
    mustn't leave a connection open while Hypothesis shrinks it."""
    repository = PlanRepository(db_path=db)
    try:
        yield repository
    finally:
        repository.close()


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
        with _repository(db) as writer:
            writer.save(plan)
        with _repository(db) as reader:
            from_db = reader.load(plan.id)
        assert snapshot(from_db) == expected, "lost in SQLite"

        # → export .netplan → import
        path = folder / "plan.netplan"
        save_project(from_db, path)
        assert snapshot(load_project(path)) == exported(expected), "lost in .netplan"

        # import through the app, which writes it to the database again
        with _repository(db) as repository:
            controller = AppController(repository=repository)
            controller.import_project(path, mode="replace")  # the plan is already stored
            imported = controller.plan
        assert snapshot(imported) == exported(expected), "lost on import"
        with _repository(db) as again:
            assert snapshot(again.load(plan.id)) == exported(expected), (
                "lost re-saving the import")

        # → export PDF/PNG: the same picture as the plan it started from
        assert _exports(imported, folder, "after") == _exports(plan, folder, "before")


def test_a_label_with_a_line_break_exports_as_one_line(tmp_path):
    """Found by the round trip: a device, port or cable label with a line
    break in it (an imported plan, a synced config) made Pillow's
    textlength raise, and the whole PNG export failed. Both exporters now
    draw it as one line: the same picture as the label with spaces."""
    def plan(gap: str, port_gap: str, label_gap: str) -> NetworkPlan:
        controller = AppController(repository=MagicMock())
        controller.new_plan(f"two{gap}lines")
        a = controller.add_device(f"core{gap}switch", DeviceType.SWITCH, 0, 0)
        b = controller.add_device(f"edge{gap}router", DeviceType.ROUTER, 400, 0)
        a.interfaces[0].name = f"Gi1/0/1{port_gap}uplink"
        controller.add_link(a.id, b.id, LinkType.ETHERNET, f"line{label_gap}separated",
                            a_interface_id=a.interfaces[0].id,
                            b_interface_id=b.interfaces[0].id)
        return controller.plan

    broken = plan("\n", "\r\n", "\u2028")
    spaced = plan(" ", " ", " ")  # "\r\n" is one break, so one space
    spaced.id = broken.id
    assert _exports(broken, tmp_path, "broken") == _exports(spaced, tmp_path, "spaced")


def test_the_one_line_helpers_leave_non_text_alone(tmp_path):
    """Pillow and reportlab also take bytes; only str labels are flattened,
    so bytes reach them exactly as given rather than as their repr."""
    from PIL import ImageDraw
    from reportlab.pdfgen import canvas as pdf_canvas

    from netplanner.export.pdf_exporter import _OneLineCanvas
    from netplanner.export.png_exporter import _text_draw

    ours_image, plain_image = Image.new("RGB", (40, 20)), Image.new("RGB", (40, 20))
    ours, plain = _text_draw(ours_image, None), ImageDraw.Draw(plain_image)
    assert ours.textlength(b"ab") == plain.textlength(b"ab")
    ours.text((1, 1), b"ab", fill="white")
    plain.text((1, 1), b"ab", fill="white")
    assert ours_image.tobytes() == plain_image.tobytes()

    pdf = _OneLineCanvas(str(tmp_path / "x.pdf"))
    assert pdf.stringWidth(b"ab", "Helvetica", 10) == pdf_canvas.Canvas(
        str(tmp_path / "y.pdf")).stringWidth(b"ab", "Helvetica", 10)
