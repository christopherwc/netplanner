"""Generate the screenshots used by README.md, userguide.md and the wiki, headless.

Run from the repository root:
    QT_QPA_PLATFORM=offscreen uv run python docs/make_screenshots.py docs/images [name ...]
Naming one or more shots (e.g. ``main-window``) renders only those;
``menus`` stands for the four menu-bar shots.
Uses a temp database and temp QSettings so nothing touches the user's data.

It ends by counting the shots it wrote against those it was asked for,
and exits non-zero naming any missing or any it couldn't save. A run
that dies early (a crash in Qt, #307) also exits non-zero, after
overwriting only some shots. So render into a scratch directory and
copy the shots into docs/images only after a run that exits 0.
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageChops, ImageDraw, ImageFont
from PyQt6.QtCore import QPoint, QPointF, QSettings, Qt, QTimer
from PyQt6.QtWidgets import QApplication

from netplanner.app.controller import AppController
from netplanner.domain.entities import (
    ConfigFile,
    ConfigFormat,
    DeviceStatus,
    DeviceType,
    LinkType,
    VlanMode,
)
from netplanner.persistence.repository import PlanRepository

OUT = Path(sys.argv[1])
ONLY = set(sys.argv[2:])
# Every shot this script writes, one PNG each (#307).
SHOTS = frozenset({
    "add-component", "add-module", "auto-layout", "card-closeup", "compact-view",
    "config-viewer", "dark-theme", "device-context-menu", "edit-menu", "empty-window",
    "enclosure", "export-png", "file-menu", "first-link", "link-context-menu",
    "link-dialog", "main-window", "node-picker", "palette", "plan-menu", "port-picker",
    "props-configs", "props-general", "props-hardware", "props-interfaces",
    "props-terminals", "security-devices", "site-dialog", "status-tags",
    "template-picker", "textbox-dialog", "underlay-context-menu", "underlay",
    "validation", "view-menu", "vlan-highlight",
})
MENUS = frozenset({"file-menu", "edit-menu", "view-menu", "plan-menu"})
if ONLY - SHOTS - {"menus"}:
    raise SystemExit(f"no such shot: {', '.join(sorted(ONLY - SHOTS - {'menus'}))}")
EXPECTED = (ONLY - {"menus"}) | (MENUS if "menus" in ONLY else set()) if ONLY else set(SHOTS)
WRITTEN: set[str] = set()
OUT.mkdir(parents=True, exist_ok=True)
TMP = Path(tempfile.mkdtemp(prefix="np-shots-"))

app = QApplication(sys.argv)
app.setApplicationName("NetPlanner")

from netplanner.gui.main_window import MainWindow  # noqa: E402
from netplanner.gui.theme import Theme, save_theme  # noqa: E402

SETTINGS = QSettings(str(TMP / "settings.ini"), QSettings.Format.IniFormat)
save_theme(Theme.LIGHT, SETTINGS)


def pump(n: int = 10) -> None:
    for _ in range(n):
        app.processEvents()


def want(name: str) -> bool:
    return not ONLY or name in ONLY




CISCO_CFG = """! sw-core running-config (sample, sanitised)
hostname sw-core
!
vlan 10
 name USERS
vlan 20
 name VOICE
vlan 30
 name SECURITY
!
interface GigabitEthernet0/1
 description uplink to fw1
 switchport mode trunk
 switchport trunk allowed vlan 10,20,30
!
interface GigabitEthernet0/2
 description access - office
 switchport mode access
 switchport access vlan 10
!
interface GigabitEthernet0/3
 description access - security
 switchport mode access
 switchport access vlan 30
!
interface Vlan10
 ip address 10.10.10.2 255.255.255.0
!
end
"""


def floorplan_png() -> bytes:
    """A simple drawn floor plan to use as an underlay."""
    w, h = 1600, 1000
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([20, 20, w - 20, h - 20], outline="black", width=8)
    d.line([700, 20, 700, 600], fill="black", width=6)
    d.line([20, 600, 1100, 600], fill="black", width=6)
    d.line([1100, 600, 1100, h - 20], fill="black", width=6)
    d.line([1200, 20, 1200, 600], fill="black", width=6)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 40)
    except OSError:
        font = ImageFont.load_default()
    for (x, y), label in {
        (250, 280): "OFFICE", (900, 280): "SERVER ROOM", (1300, 280): "LOBBY",
        (450, 780): "WAREHOUSE", (1250, 780): "LOADING",
    }.items():
        d.text((x, y), label, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def iface(dev, name):
    return next(i for i in dev.interfaces if i.name == name)



from PyQt6.QtCore import QEvent, QRectF  # noqa: E402
from PyQt6.QtGui import QPainter, QPixmap  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QCheckBox,
    QTableWidget,
    QTabWidget,
)

from netplanner.domain.catalog import (  # noqa: E402
    find_template,
    free_slots,
    modules_for,
    nodes_for,
)
from netplanner.gui.canvas import LinkItem, UnderlayItem  # noqa: E402
from netplanner.gui.config_viewer import ConfigViewerDialog  # noqa: E402
from netplanner.gui.dialogs import (  # noqa: E402
    DevicePropertiesDialog,
    LinkPropertiesDialog,
    SiteDialog,
    TextBoxDialog,
)
from netplanner.gui.template_picker import (  # noqa: E402
    ModulePickerDialog,
    NodePickerDialog,
    TemplatePickerDialog,
)

SERVER_KEY = "Dell/PowerEdge R670 (10x 2.5in)"
MODULE_HOST_KEY = "Cisco/C9300-24T"
ENCLOSURE_KEY = "Dell/PowerEdge MX7000"


def flush():
    for _ in range(5):
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        app.processEvents()


def build_plan(c, *, underlay=False):
    c.rename_plan("Head Office")
    if underlay:
        c.add_underlay("floorplan.png", floorplan_png(), -230, -300, 1760, 1100)
    site = c.add_site("Server Room", -140, -230, width=880, height=570,
                      notes="Building A · Rack 1 · badge access", color="#1a73e8")
    sec_site = c.add_site("Lobby", 770, -230, width=560, height=570,
                          notes="Main entrance, door 1", color="#137333")
    fw = c.add_device("fw1", DeviceType.FIREWALL, 0, 0)
    sw = c.add_device("sw-core", DeviceType.SWITCH, 300, 0)
    srv = c.add_device_from_template(find_template(SERVER_KEY), 600, -60)
    srv.name = "srv1"
    rtr = c.add_device("rtr1", DeviceType.ROUTER, 0, 640)
    ap = c.add_device("ap1", DeviceType.ACCESS_POINT, 300, 640)
    sw2 = c.add_device("sw2", DeviceType.SWITCH, 600, 640)
    acp = c.add_device("acp1", DeviceType.ACCESS_CONTROL_PANEL, 900, 170)
    rdr = c.add_device("rdr1", DeviceType.CARD_READER, 1180, 20)
    rex = c.add_device("rex1", DeviceType.REX_SENSOR, 1180, 240)
    cam = c.add_device("cam1", DeviceType.SECURITY_CAMERA, 900, 640)

    fw.device_model = "MX68"
    fw.manufacturer = "Meraki"
    fw.loopback_ip = "10.255.0.1/32"
    iface(fw, "wan0").ip_address = "203.0.113.10/29"
    iface(fw, "lan0").ip_address = "10.10.10.1/24"
    iface(fw, "lan0").vlan_mode = VlanMode.TRUNK
    iface(fw, "lan0").trunk_vlans = [10, 20, 30]

    sw.device_model = "C9300-48P"
    sw.manufacturer = "Cisco"
    sw.notes = "Core switch. Stacked pair planned for Q3."
    g1 = iface(sw, "Gig0/1")
    g1.vlan_mode, g1.trunk_vlans = VlanMode.TRUNK, [10, 20, 30]
    iface(sw, "Gig0/2").access_vlan = 10
    iface(sw, "Gig0/3").access_vlan = 30
    iface(sw, "Gig0/4").access_vlan = 30
    sw.configs = [ConfigFile(filename="sw-core-running.cfg", content=CISCO_CFG,
                             config_format=ConfigFormat.CISCO_IOS)]

    host = find_template(SERVER_KEY)
    parts = host.options.parts
    comps = []
    for kind, qty in (("cpu", 2), ("memory", 16), ("drive", 4), ("psu", 2)):
        matching = [p for p in parts if p.kind == kind]
        if matching:
            comps.append(matching[0].to_component(quantity=qty)[0])
    from netplanner.domain.catalog.hardware import free_hw_slots
    nic = next(p for p in parts if p.kind == "nic")
    slot = free_hw_slots(host.hardware, comps, nic.slot_kinds)[0]
    nic_comp, nic_ports = nic.to_component(slot=slot)
    comps.append(nic_comp)
    srv.interfaces.extend(nic_ports)
    srv.components = comps
    srv_port = nic_ports[0]
    srv_port.ip_address = "10.10.10.20/24"
    srv_port.access_vlan = 10

    rtr.device_model = "ISR 4331"
    rtr.status = DeviceStatus.BROKEN
    rtr.notes = "PSU failed 2026-11-20, RMA open."
    iface(rtr, "Gig0/0").ip_address = "10.10.10.1/24"  # duplicate on purpose

    ap.status = DeviceStatus.PLANNED
    ap.device_model = "MR46"
    iface(ap, "eth0").access_vlan = 10

    sw2.status = DeviceStatus.PLANNED
    sw2.notes = "Warehouse switch, not yet installed."

    acp.device_model = "LP1502"
    iface(acp, "eth0").ip_address = "10.10.30.10/24"
    iface(acp, "eth0").access_vlan = 30
    acp.native_vlan = 30
    cam.device_model = "P3265-LVE"
    iface(cam, "eth0 (PoE)").ip_address = "10.10.30.21/24"
    iface(cam, "eth0 (PoE)").access_vlan = 30

    c.add_link(fw.id, sw.id, LinkType.FIBER, "Core uplink", iface(fw, "lan0").id, g1.id)
    c.add_link(sw.id, srv.id, LinkType.ETHERNET, "", iface(sw, "Ten0/1").id, srv_port.id)
    c.add_link(fw.id, rtr.id, LinkType.WAN, "ISP circuit CID-44812",
               iface(fw, "wan0").id, iface(rtr, "Gig0/0").id)
    c.add_link(sw.id, ap.id, LinkType.ETHERNET, "", iface(sw, "Gig0/2").id, iface(ap, "eth0").id)
    c.add_link(sw.id, sw2.id, LinkType.FIBER, "", iface(sw, "Ten0/2").id, iface(sw2, "Ten0/1").id)
    c.add_link(sw.id, acp.id, LinkType.ETHERNET, "", iface(sw, "Gig0/3").id, iface(acp, "eth0").id)
    c.add_link(acp.id, rdr.id, LinkType.SERIAL, "Door 1",
               iface(acp, "rdr1").id, iface(rdr, "rdr0 (OSDP/Wiegand)").id)
    c.add_link(acp.id, rex.id, LinkType.SERIAL, "",
               iface(acp, "in1").id, iface(rex, "in0 (dry contact)").id)
    c.add_link(sw.id, cam.id, LinkType.ETHERNET, "",
               iface(sw, "Gig0/4").id, iface(cam, "eth0 (PoE)").id)
    tb = c.add_textbox("DMZ (fw1 dmz0) not yet cabled. Confirm with ISP before go-live.",
                       -120, 880, width=300, font_size=12, bold=True, color="#c5221f")
    return {"fw": fw, "sw": sw, "srv": srv, "rtr": rtr, "ap": ap, "sw2": sw2,
            "acp": acp, "rdr": rdr, "rex": rex, "cam": cam, "site": site,
            "sec_site": sec_site, "tb": tb}


# The committed set's window size. The palette once held the window to
# this height; it scrolls now, so the size is set outright (#199).
WINDOW_SIZE = (1500, 1197)


def make_window(*, underlay=False, plan=True, size=WINDOW_SIZE):
    repo = PlanRepository(db_path=TMP / f"plans-{os.urandom(4).hex()}.db")
    c = AppController(repo)
    objs = build_plan(c, underlay=underlay) if plan else {}
    w = MainWindow(c, settings=SETTINGS)
    # A throwaway plan: closing it never asks to save (#139), as nobody
    # is here to answer a headless question.
    if not hasattr(MainWindow, "_confirm_discard"):
        raise SystemExit("MainWindow._confirm_discard is gone: closing would hang")
    w._confirm_discard = lambda: True  # type: ignore[method-assign]
    w.resize(*size)
    w.show()
    w._refresh_all()
    flush()
    return w, c, objs


def fit(w, rect=None, margin=30):
    if rect is None:
        rect = w.canvas.scene().itemsBoundingRect()
    rect = QRectF(rect).adjusted(-margin, -margin, margin, margin)
    w.canvas.setSceneRect(w.canvas.scene().itemsBoundingRect().adjusted(-2000, -2000, 2000, 2000))
    w.canvas.resetTransform()
    w.canvas.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
    flush()


def items_rect(w, devices):
    r = QRectF()
    for d in devices:
        r = r.united(w.canvas.scene()._device_items[d.id].sceneBoundingRect())
    return r


def wrote(name):
    if name not in SHOTS:
        raise SystemExit(f"{name} is not in SHOTS: add it there")
    WRITTEN.add(name)
    print("wrote", name)


def save_pixmap(pix, name):
    # QPixmap.save reports failure (a null grab, an unwritable folder)
    # only by returning False, which would count a shot never written.
    if not pix.save(str(OUT / f"{name}.png")):
        raise SystemExit(f"could not save {name}.png")
    wrote(name)


def save(widget, name):
    flush()
    save_pixmap(widget.grab(), name)


def trim(path, margin=24):
    """Crop a canvas shot to its content plus a white margin."""
    img = Image.open(path).convert("RGB")
    bg = Image.new("RGB", img.size, "white")
    box = ImageChops.difference(img, bg).getbbox()
    if box:
        left, top, right, bottom = box
        img.crop((max(left - margin, 0), max(top - margin, 0),
                  min(right + margin, img.width), min(bottom + margin, img.height))).save(path)


def save_canvas(w, name):
    save(w.canvas.viewport(), name)


def grab_popup_during(trigger, delay=250, tries=20):
    """Run a blocking call (menu.exec / dialog.exec) and grab its popup.

    Looks for the popup every `delay` ms, up to `tries` times, so one
    that opens late is still grabbed and closed rather than left open
    with the script waiting on it.
    """
    out = {}

    def grab(left=tries):
        pop = QApplication.activePopupWidget() or QApplication.activeModalWidget()
        if pop is not None:
            flush()
            out["pix"] = pop.grab()
            pop.close()
        elif left > 1:
            QTimer.singleShot(delay, lambda: grab(left - 1))
    QTimer.singleShot(delay, grab)
    trigger()
    if "pix" not in out:
        raise SystemExit("no popup or dialog was open to grab")
    return out["pix"]


def _inward(click, size, room):
    """Where a context menu of `size` opens along one axis: at the click,
    or before it when it would run past `room`, or against the far edge
    when it fits on neither side, as Qt places one at a screen edge."""
    if click + size <= room:
        return click
    return click - size if click >= size else max(0, room - size)


def composite(base, overlay, at, name, *, inward=False):
    # A context menu that would run past the canvas opens inward, as Qt
    # opens one at a screen edge, so the shot stays the canvas's size
    # rather than padded beside it (#301). A menu-bar drop-down never
    # flips, so it is drawn where it opened.
    if inward:
        at = QPoint(_inward(at.x(), overlay.width(), base.width()),
                    _inward(at.y(), overlay.height(), base.height()))
    w = max(base.width(), at.x() + overlay.width())
    h = max(base.height(), at.y() + overlay.height())
    canvas = QPixmap(w, h)
    canvas.fill(Qt.GlobalColor.white)
    p = QPainter(canvas)
    p.drawPixmap(0, 0, base)
    p.drawPixmap(at, overlay)
    p.setPen(Qt.GlobalColor.gray)
    p.drawRect(at.x(), at.y(), overlay.width() - 1, overlay.height() - 1)
    p.end()
    save_pixmap(canvas, name)


def context_menu_shot(w, item, name, scene_pt=None):
    vp = w.canvas.viewport()
    base = vp.grab()
    if scene_pt is None:
        scene_pt = item.sceneBoundingRect().center()
    view_pt = w.canvas.mapFromScene(scene_pt)
    from PyQt6.QtGui import QContextMenuEvent
    ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, view_pt, vp.mapToGlobal(view_pt))
    pix = grab_popup_during(lambda: QApplication.sendEvent(vp, ev))
    composite(base, pix, view_pt, name, inward=True)


def props_dialog(c, dev, tab, name, size=(1000, 520), prep=None):
    d = DevicePropertiesDialog(dev, c.plan.peer_speeds_for(dev),
                               linked_ports=c.plan.linked_interface_ids(dev))
    d.resize(*size)
    d.findChild(QTabWidget).setCurrentIndex(tab)
    d.show()
    if prep is not None:
        prep(d)
    for table in d.findChildren(QTableWidget):
        table.resizeColumnsToContents()
    save(d, name)
    d.close()


def wan_link(w):
    return next(i for i in w.canvas.scene().items()
                if isinstance(i, LinkItem) and i.link.link_type is LinkType.WAN)


# ------------------------------------------------------------------ shots
w, c, o = make_window()
dev_items = w.canvas.scene()._device_items

if want("main-window"):
    fit(w)
    save(w, "main-window")

if want("palette"):
    save(w.palette_dock, "palette")

if want("card-closeup"):
    fit(w, items_rect(w, [o["fw"], o["sw"]]), 20)
    save_canvas(w, "card-closeup")

if want("status-tags"):
    fit(w, items_rect(w, [o["rtr"], o["ap"], o["sw2"]]), 20)
    save_canvas(w, "status-tags")

if want("security-devices"):
    fit(w, items_rect(w, [o["acp"], o["rdr"], o["rex"]]), 40)
    save_canvas(w, "security-devices")

if want("device-context-menu"):
    fit(w, items_rect(w, [o["fw"], o["sw"]]), 120)
    context_menu_shot(w, dev_items[o["sw"].id], "device-context-menu")

if want("link-context-menu"):
    fit(w, items_rect(w, [o["fw"], o["rtr"]]), 80)
    li = wan_link(w)
    context_menu_shot(w, li, "link-context-menu", li.mapToScene(li.line().center()))

if want("port-picker"):
    fit(w, items_rect(w, [o["sw"], o["sw2"], o["ap"]]), 60)
    scene = w.canvas.scene()
    base = w.canvas.viewport().grab()
    item = dev_items[o["sw2"].id]
    pt = w.canvas.mapFromScene(item.sceneBoundingRect().center())
    pix = grab_popup_during(lambda: scene._pick_interface(item))
    composite(base, pix, pt, "port-picker")

if want("vlan-highlight"):
    fit(w)
    for cb in w.vlan_panel.findChildren(QCheckBox):
        if cb.text().startswith("VLAN 30"):
            cb.setChecked(True)
    flush()
    save(w, "vlan-highlight")
    for cb in w.vlan_panel.findChildren(QCheckBox):
        cb.setChecked(False)
    flush()

if want("compact-view"):
    w.canvas.set_show_details(False)
    fit(w)
    save_canvas(w, "compact-view")
    w.canvas.set_show_details(True)
    flush()

if want("props-general"):
    props_dialog(c, o["fw"], 0, "props-general", size=(753, 500))  # its least width

if want("props-interfaces"):
    props_dialog(c, o["sw"], 1, "props-interfaces", size=(1150, 560))

if want("props-terminals"):
    props_dialog(c, o["acp"], 1, "props-terminals", size=(1150, 420))

if want("props-configs"):
    props_dialog(c, o["sw"], 2, "props-configs", size=(760, 380),
                 prep=lambda d: d._configs.table.selectRow(0))

if want("props-hardware"):
    props_dialog(c, o["srv"], 3, "props-hardware", size=(900, 460))

if want("config-viewer"):
    d = ConfigViewerDialog(o["sw"].configs[0], "sw-core")
    d.resize(760, 560)
    d.show()
    save(d, "config-viewer")
    d.close()

if want("template-picker"):
    d = TemplatePickerDialog()
    d.show()
    d.search.setText("C9300 48P")
    flush()

    def first_visible_leaf(node):
        for i in range(node.childCount()):
            ch = node.child(i)
            if ch.isHidden():
                continue
            if ch.childCount() == 0:
                return ch
            r = first_visible_leaf(ch)
            if r:
                return r
        return None
    leaf = first_visible_leaf(d.tree.invisibleRootItem())
    if leaf:
        d.tree.setCurrentItem(leaf)
    save(d, "template-picker")
    d.close()

if want("link-dialog"):
    li = wan_link(w)
    d = LinkPropertiesDialog(li.link, li._endpoint_summary(), c.link_derived_speed(li.link))
    d.show()
    save(d, "link-dialog")
    d.close()

if want("site-dialog"):
    d = SiteDialog(o["site"], contained=len(c.devices_in_site(o["site"].id)))
    d.show()
    save(d, "site-dialog")
    d.close()

if want("textbox-dialog"):
    d = TextBoxDialog(o["tb"])
    d.show()
    save(d, "textbox-dialog")
    d.close()

if want("validation"):
    pix = grab_popup_during(w._validate)
    save_pixmap(pix, "validation")

if want("menus") or ONLY & MENUS:
    bar = w.menuBar()
    base = w.grab()
    for name, title in (("file-menu", "&File"), ("edit-menu", "&Edit"),
                        ("view-menu", "&View"), ("plan-menu", "&Plan")):
        act = next(a for a in bar.actions() if a.text() == title)
        menu = act.menu()
        at = bar.mapTo(w, bar.actionGeometry(act).bottomLeft())
        pix = grab_popup_during(lambda m=menu, p=at: m.exec(w.mapToGlobal(p)))
        crop = base.copy(0, 0, at.x() + pix.width() + 60, at.y() + pix.height() + 30)
        composite(crop, pix, at, name)

if want("export-png"):
    path = TMP / "export.png"
    c.export_to_png(path)
    img = Image.open(path)
    img.thumbnail((1600, 1600))
    img.save(OUT / "export-png.png", optimize=True)
    wrote("export-png")

if want("empty-window") or want("first-link"):
    w2, c2, _ = make_window(plan=False)
    save(w2, "empty-window")
    r = c2.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    s = c2.add_device("sw1", DeviceType.SWITCH, 320, 0)
    c2.add_link(r.id, s.id, LinkType.ETHERNET, "", r.interfaces[0].id, s.interfaces[0].id)
    w2._refresh_all()
    fit(w2, margin=150)
    save_canvas(w2, "first-link")
    w2.close()

if want("underlay") or want("underlay-context-menu"):
    w3, c3, o3 = make_window(underlay=True)
    fit(w3)
    save(w3, "underlay")
    und = next(i for i in w3.canvas.scene().items() if isinstance(i, UnderlayItem))
    context_menu_shot(w3, und, "underlay-context-menu", QPointF(1420, 760))
    w3.close()

if want("add-module"):
    host = find_template(MODULE_HOST_KEY)
    mods = modules_for(host.manufacturer, host.model)
    # A fresh unit's ports, without placing one in the sample plan.
    ports = host.build_interfaces()
    slots = {m.kind: free_slots(host, ports, m.kind) for m in mods}
    d = ModulePickerDialog(mods, slots)
    d.show()
    d.modules.setCurrentRow(0)
    save(d, "add-module")
    d.close()

if want("add-component"):
    from netplanner.gui.hardware_tab import ComponentPickerDialog
    host = find_template(SERVER_KEY)
    d = ComponentPickerDialog(list(host.options.parts), host.hardware, o["srv"].components)
    d.show()
    # Memory: the sample server has free DIMM slots, so the picker shows the room left.
    d.kind.setCurrentIndex(d.kind.findData("memory"))
    first = next(i for i in range(d.parts.count()) if not d.parts.item(i).isHidden())
    d.parts.setCurrentRow(first)
    save(d, "add-component")
    d.close()

if want("node-picker") or want("enclosure"):
    w4, c4, _ = make_window(plan=False)
    enc_t = find_template(ENCLOSURE_KEY)
    enc = c4.add_device_from_template(enc_t, 0, 0)
    nodes = nodes_for(enc_t)
    if want("node-picker"):
        d = NodePickerDialog(nodes, c4.free_bays(enc.id))
        d.show()
        d.nodes.setCurrentRow(0)
        save(d, "node-picker")
        d.close()
    if want("enclosure"):
        for bay in c4.free_bays(enc.id)[:3]:
            c4.add_node(enc.id, nodes[0], bay)
        w4._refresh_all()
        fit(w4, margin=40)
        save_canvas(w4, "enclosure")
        trim(OUT / "enclosure.png")
    w4.close()

if want("auto-layout"):
    w5, c5, _ = make_window()
    c5.run_auto_layout()
    w5._refresh_all()
    fit(w5)
    save_canvas(w5, "auto-layout")
    w5.close()

if want("dark-theme"):
    w._set_theme(Theme.DARK)
    fit(w)
    save(w, "dark-theme")
    w._set_theme(Theme.LIGHT)

missing = EXPECTED - WRITTEN
print(f"wrote {len(EXPECTED & WRITTEN)} of {len(EXPECTED)} shots")
if WRITTEN - EXPECTED:
    # Some shots come in sets (the four menus; empty-window with
    # first-link; the underlay pair), so a partial run writes these too.
    print(f"also wrote: {', '.join(sorted(WRITTEN - EXPECTED))}")
if missing:
    raise SystemExit(f"not written: {', '.join(sorted(missing))}")

