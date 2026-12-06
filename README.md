# NetPlanner

[![CI](https://github.com/christopherwc/netplanner/actions/workflows/ci.yml/badge.svg)](https://github.com/christopherwc/netplanner/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/badge/packaged%20with-uv-de5fe9)](https://docs.astral.sh/uv/)

A network planning tool for Linux with a PyQt6 GUI, SQLite persistence,
and PDF/PNG export. Design network diagrams Packet Tracer-style: place
equipment, cable it up port-by-port, and export the result.

Where the project is headed (a solid foundation, a rewrite in Go on a
user-extensible database, a comprehensive vendor catalog,
virtualization, and an agentic AI assistant) is laid out in
[ROADMAP.md](ROADMAP.md).

![The NetPlanner main window with the sample Head Office plan](docs/images/main-window.png)

The [User Guide](userguide.md) walks through every feature with screenshots.
The [behaviour reference](docs/behaviour-reference.md) specifies the rules
tests can't make obvious: speed negotiation, terminals, site membership and
config-sync name matching.

## Features

- **Equipment palette** — routers, switches, firewalls, servers, enclosures, access
  points, dish radios (PtP), AP radios (sector), and workstations, each
  with its own color and glyph. Click a type, click the canvas to place;
  devices are auto-named (`rtr1`, `sw1`, `dish1`, ...).
- **Security & life safety** — a second palette section for access
  control panels, card readers, keypads, REX (request-to-exit) sensors,
  door contacts, security cameras, intrusion alarm panels, and fire
  alarm control panels (`acp1`, `rdr1`, `rex1`, `facp1`, ...). Field
  devices come with the terminal they really have rather than an
  Ethernet port: readers and keypads get an OSDP/Wiegand reader port,
  REX sensors and door contacts a dry-contact input, and panels get
  reader, input, zone or SLC/NAC terminals alongside their `eth0`. Wire
  those with a **Serial** connection, and cameras with **Ethernet**.
  Terminals are not network ports: cards show just their name (no MAC
  or VLAN), they are left out of the VLAN legend, and their rate, IP,
  MAC and VLAN cells are locked in the interface editor. A reader, keypad,
  REX sensor or door contact has no native VLAN line either. The editor's
  **Terminal** checkbox switches any port between the two, so a port
  added by hand with *Add interface* can be made a terminal too.

  <img src="docs/images/security-devices.png" alt="An access control panel wired to a card reader and REX sensor" width="600">

- **Equipment templates** — about 425 current Cisco, Meraki, MikroTik
  and Ubiquiti models with their real ports; for Ubiquiti that is UniFi
  cloud gateways, switches, Wi-Fi access points and Protect cameras, and
  EdgeRouters (its radios are below). Click **From template…** in the
  palette,
  search or browse Manufacturer › Family › Model, then click the canvas:
  the device arrives named, typed, with its manufacturer, model, a
  one-line spec in its notes, and every interface at its rated speed,
  including console ports (as terminals) and management ports. Port
  names follow the vendor's own (`GigabitEthernet1/0/1`, `ether1`,
  `sfp-sfpplus1`, EdgeOS `eth0`), so *Configs → Sync* matches a real
  running config onto them. An existing device can take a template too: *Edit
  properties → General → Apply template…* offers models of the same
  type, keeps cables and settings on same-named ports, and asks before
  removing a port that has a cable in it. The catalog lives in
  `netplanner/domain/catalog/*.json`, one file per vendor, each family
  recording the datasheet it came from and the date it was checked. The
  file format is published as a JSON Schema,
  [`netplanner/schemas/catalog-v1.schema.json`](netplanner/schemas/catalog-v1.schema.json)
  (with
  [`catalog-parts-v1`](netplanner/schemas/catalog-parts-v1.schema.json)
  for the shared server parts). A file can name its schema in a
  `$schema` key, so an editor checks it as you type. The loader checks
  every file against the same rules, with a plan file's bounds, so a
  device placed from the catalog always saves a plan that opens again;
  an error names the file and the model, a JSON syntax error included.
  Fixed-wireless radios are covered too: about 85 current Ubiquiti
  (airMAX, LTU, airFiber, Wave), Siklu (EtherHaul, MultiHaul TG), Aviat
  (WTM 4000/4800, CTR, Pasolink) and MikroTik (5 and 60 GHz) PtP links,
  CPEs and base stations, as Dish Radio or AP Radio devices. Each has
  its wired ports at their rated speed plus one radio interface per
  radio, with no fixed rate.
  Switches with modular uplinks (Catalyst 9200, 9300, 9300X, 9350, and
  the 9500-16X) take a network module: *Edit properties → Interfaces →
  Add module…* lists the free slots and the modules that fit that model
  (e.g. C9300-NM-8X), and adds its ports (`TenGigabitEthernet1/1/1`…).
  A module's ports are ordinary interfaces afterwards; remove them like
  any others. The same button fits Secure Firewall network modules
  (`Ethernet2/1`…, NM-2/NM-3), Catalyst 8200/8300 NIMs and cellular
  PIMs (`GigabitEthernet0/1/0`, `Cellular0/2/0`; `Cellular0/3/0` on a
  2RU Catalyst 8300, whose second NIM slot is `0/2`), the Catalyst 8300's
  C-SM-16P4M2X switch module (`GigabitEthernet1/0/0`…), and builds out modular
  chassis: place a Catalyst 9404R/9407R/9410R or 9606R, then add a
  supervisor and line cards; each kind is only offered the slots that
  take it (`HundredGigE3/0/5`, `GigabitEthernet1/0/1`…).

  <img src="docs/images/template-picker.png" alt="The template picker filtered to C9300 48-port switches" width="600">

- **Interfaces** — every device is created with a realistic set of ports
  (e.g. routers get 4x 1 Gbps, switches get 8x 1 Gbps + 2x 10 Gbps
  uplinks, radios get a port with no rate yet). Right-click a device →
  *Edit properties…* → **Interfaces** tab to add or remove any number of
  ports, set their speeds, and give them IP addresses in CIDR notation.

  <img src="docs/images/props-interfaces.png" alt="The Interfaces tab for the core switch" width="600">

- **Maximum Interface Speed** — a port's rate is the whole of its
  physical specification, and it is stated outright rather than picked
  from a list of classes. Type the number into **Maximum Interface
  Speed**; the **Unit** column beside it says what the number means and
  starts at **Gbps**, so `2.5` is 2.5 Gbps. Switch the row to Mbps and
  `850` is 850 Mbps.

  Any rate is expressible, so a 2.5 GbE access port, a licensed radio
  measured at 450 Mbps, a T1 at 1.544 Mbps, and a handoff rate-limited
  below its port speed are all just figures — there is no preset list
  to fall outside of. Fractions are kept to the kilobit.
  Switching the unit **re-expresses** the figure rather than rescaling
  it: a 2.5 Gbps port shown in Mbps reads `2500`, and the port still
  runs at the same speed. A rate opens in whichever unit reads better,
  so an 850 Mbps port comes up in Mbps and a 2.5 Gbps one in Gbps.

  **Leave the field blank when the rate is not known.** A radio nobody
  has surveyed yet is carried as unmeasured rather than filled in with a
  plausible number. A link to it then takes whatever the other end
  states; only a link with no rate at either end is left unset for you
  to complete.
- **Negotiated** — the column to the right of Unit, and not an input. It
  shows what the port will actually run at once the far end has had its
  say: the slower of its own maximum and the maximum of the port it is
  patched into. Patch a 40 Gbps port into a 10 Gbps one and it reads
  10 Gbps. It updates as you type, so the row always shows what pressing
  OK would produce. A port with no rate at either end shows `—`.
- **Transceivers and cabling** — the **Cage** column says what a port
  physically is: `RJ45` for fixed copper, or the cage a module plugs
  into (`SFP`, `SFP+`, `SFP28`, `SFP56`, `QSFP+`, `QSFP28`, `QSFP56`,
  `QSFP112`, `QSFP-DD`, `OSFP`). **Module** offers the transceivers that
  cage takes (an SFP+ cage also takes a 1G SFP): the generic IEEE 802.3
  types (1000BASE-SX/LX, 10GBASE-SR/LR/ER, 25G/50G SR and LR, 40G and
  100G SR4/LR4, CWDM4, DR, FR1, 200G/400G, and DAC assemblies), plus
  Cisco and MikroTik parts transcribed from their data sheets
  (`SFP-10G-SR`, `QSFP-100G-LR4-S`, `S+RJ10`…). A module slower than its
  port caps it, so a 1G SFP in a 10G cage negotiates 1 Gbps. Templates
  fill the cage in where the vendor's data states it: MikroTik and
  Meraki port names, server NIC cards, and Cisco uplink modules and
  line cards. Firewall modules with built-in SR/LR optics arrive with
  them fitted. Cisco's fixed ports are still `—` (unknown), which takes
  any module and is never flagged. On a link, *Link properties* adds
  **Cable** (Cat5e–Cat8, OM1–OM5, OS2, DAC, AOC) and **Length**, and
  choosing a cable restyles an Ethernet or Fiber link to match.
  Validation then warns about:
  - a module in a cage that does not take it
  - ends that cannot interoperate (SR at one end and LR at the other, or
    a DAC at one end only)
  - a cable of the wrong class for the optics
  - a cable the optics are not rated for
  - a run longer than the rated reach (`10GBASE-T` over Cat6 past 55 m)

  The catalog is `netplanner/domain/catalog/optics.json`, described by
  [`netplanner/schemas/catalog-optics-v1.schema.json`](netplanner/schemas/catalog-optics-v1.schema.json).
  Every entry names its source: an IEEE clause, an MSA, or a data-sheet
  URL with the date it was checked. Breakout cables and BiDi pairs are not modelled
  yet.
- **MAC addresses** — every interface starts with an all-zeros placeholder
  MAC (`00:00:00:00:00:00`), editable per-port in the Interfaces tab when
  documenting real hardware. Colon, dash, dotted and bare forms are all
  accepted, and OK refuses text that isn't a MAC address
  ([#311](https://github.com/christopherwc/netplanner/pull/311)). Plans saved
  before this feature load fine; missing MACs get the same placeholder on load.
- **Device properties** — right-click a device → *Edit properties…* →
  **General** tab for:
  - **Device model** — free text (e.g. "Cisco ISR 4331"), shown under
    the device name.
  - **Loopback IP** — a device-level IP (CIDR) not tied to any physical
    interface, shown as its own highlighted line on the card.
  - **Native VLAN** — a device-wide VLAN ID (1–4094), defaulting to
    **1**, shown as its own line on the card just like an unconfigured
    switch's default VLAN.
  - **Status** — a deployment tag: **Active**, **Planned**, or
    **Broken** (see below for how each renders).
  - **Notes** — free-form text, word-wrapped and shown at the bottom of
    the card (up to 3 lines, truncated with "…" if longer — the full
    text is still saved).

  All of the above are undoable together as one edit and visible on the
  canvas by default.

  <img src="docs/images/props-general.png" alt="The General tab of the device properties dialog" width="600">

- **Sites** — click **▭ Site** under *Annotations*, then click the
  canvas to drop a location box. Sites sit **behind** everything else
  and mark where equipment physically lives — a room, rack, building,
  or closet. Each has a colored header with its **name** and a
  **notes** section shown right on the box (address, rack numbers,
  access instructions, contacts).

  Drag the body to move a site; drag the **bottom-right corner** to
  resize it. Double-click (or right-click → *Edit site…*) to change the
  name, notes, and color. Sites render on the canvas and in both
  exports, and the exported page grows to include them.

  Membership is **positional**: a device belongs to whichever site its
  box covers, so dragging equipment in or out just works — there's no
  list to maintain and nothing to fall out of sync. Deleting a site
  removes only the box; the devices drawn on it stay exactly where they
  are.
- **Underlays (floor plans, site maps)** — *File → Import underlay (PDF
  or image)…* places a drawing behind the diagram so equipment can be
  laid out over the real building. PDFs (a multi-page PDF asks which
  page), PNG, JPEG, BMP, GIF, WebP and TIFF are accepted. The drawing
  lands in the middle of the view and sits behind everything, sites
  included.

  An underlay arrives **locked**: clicks pass straight through it, so
  placing equipment, cabling, rubber-band selection and
  double-click-to-add all work on top of it as if it weren't there.
  Right-click it to **unlock** it, then drag to move it and drag the
  bottom-right corner to resize — the aspect ratio is kept, so a floor
  plan never distorts. Right-click → *Underlay opacity…* fades it
  (50% by default) so device cards stay readable. Lock it again when
  it's in place. Every change is undoable, and an underlay can be
  deleted like anything else; nothing drawn over it moves.

  The drawing is stored **inside the plan** as a PNG, so saved plans and
  exported `.netplan` files carry it, and it renders in both PDF and PNG
  exports. PDFs are rasterized on import (up to 4096 px on the longest
  side), so nothing downstream needs a PDF renderer. Re-encoding also
  drops the source file's metadata — a phone photo's GPS location
  doesn't travel with the plan — and only the file's name is kept, never
  its path.

  <img src="docs/images/underlay.png" alt="A floor-plan underlay behind the diagram" width="600">

- **Text boxes** — click **🗨 Text box** under *Annotations* in the
  palette, then click the canvas to place a free-floating label. Set the
  text, font size, bold, color, and wrap width in the dialog; drag to
  reposition, double-click (or right-click → *Edit text…*) to change it,
  and Delete to remove it. Annotations render on the canvas and in both
  PDF and PNG exports, and the exported page grows to include notes that
  sit outside the device cluster.

  Annotations paint their own white panel, so they stay readable on any
  desktop theme and where they overlap a device card. The canvas itself
  keeps your system theme's background.

  Text boxes are **not** part of the topology: they have no ports, take
  no links, never appear in validation, and deleting a device never
  removes them. Use them to label regions ("DMZ", "Rack 3"), record
  caveats, or mark planned changes.
- **VLAN highlighting** — the **VLANs** dock lists every VLAN in the
  plan with a color swatch, its name (from the VLAN catalog, if set),
  and where it appears — e.g. *"3 device(s) · 6 access, 2 trunk, native
  on 1"*. Every interface on every card shows a small color chip per
  VLAN it carries, so membership is scannable without reading numbers.

  Tick one or more VLANs to **highlight** them: matching devices and
  interfaces keep full color, everything else dims to gray. Untick to
  return to the normal view. *Select all* / *Clear* toggle the whole
  list at once. Highlighting only recolors — card sizes and device
  positions never shift, so the diagram stays stable while you explore.

  A VLAN's color comes from its ID, not from the order VLANs appear,
  so VLAN 20 is the same color in every plan, every session, and every
  export. Exports honor the active filter, so a filtered PDF or PNG
  shows exactly what was on screen — useful for handing someone a
  "here's just VLAN 30" diagram.

  <img src="docs/images/vlan-highlight.png" alt="VLAN 30 highlighted: security devices and their path stay in color" width="600">

- **Link labels and speed** — double-click a cable (or right-click →
  *Edit link…*) to set a **label**, change its **media type**, and
  record its **bandwidth**. The label is drawn on the cable on the
  canvas and in exports — useful for circuit IDs, carrier references,
  or capacity notes. Labels and port names sit just above the cable so
  the line never strikes through the text.

  **Bandwidth entry accepts Mbps or Gbps**, switchable in the dialog;
  the stored value is always Mbps, so switching units converts the
  value rather than reinterpreting the number. Sub-gigabit links are
  fine — 500 Mbps shows as 0.5 Gbps — and so are fractional circuits:
  a T1 is 1.544 Mbps.

  **Links derive their speed from the ports they connect**, taking the
  *slower* of the two interfaces: patch a 10 Gbps port into a 1 Gbps
  port and the link records 1 Gbps, because that's what it actually
  carries. A port whose rate is not known is skipped in favor of the
  end that has one; a link between two such ports is left unset for you
  to fill in.

  **The speed keeps tracking the interfaces**: change a port's maximum
  speed in the device properties dialog and every attached link
  recomputes automatically — raise that 1 Gbps port to 25 Gbps and the
  link becomes 10 Gbps, now capped by the other end; throttle a 10 Gbps
  port to 2.5 and both it and the link follow. It reverts with the same
  single Ctrl+Z that undoes the interface edit.

  Tracking is shown as a **Track interface speeds** checkbox in the link
  dialog. While it's ticked the bandwidth field is locked to the derived
  speed. Untick it (and type your own figure, if you like): from then on
  that link keeps whatever figure the field held when you pressed OK, no
  matter what happens to the ports — a measured or contracted rate is
  real data and is never overwritten. Re-tick the box to resume tracking.
- **Status tags** — every device is tagged **Active**, **Planned**, or
  **Broken**, changing how its whole card is painted (the device-type
  color scheme is always kept; statuses differ only in the stripe
  overlay):
  - **Active** (default): normal device-type colors, no overlay.
  - **Planned**: a diagonal **gray** stripe pattern overlaid across the
    card — useful for equipment that's designed but not yet installed.
  - **Broken**: a diagonal stripe pattern alternating **red and black**
    (hazard-tape style) overlaid across the card — failed equipment
    stands out at a glance.

  Stripes are drawn semi-transparently so the card's text (IPs, MACs,
  VLANs, notes) stays readable underneath. Status is set from the
  **General** tab of *Edit properties…* and renders identically on the
  canvas, in PDF exports, and in PNG exports.

  <img src="docs/images/status-tags.png" alt="Broken router, planned access point and planned switch" width="600">

- **Configuration files** — attach real device configs to any device via
  *Edit properties…* → **Configs**. Import one or more files from disk;
  the vendor format is auto-detected (**Cisco IOS**, **MikroTik
  RouterOS**, **Ubiquiti**, or plain text; **Format…** corrects a wrong
  guess) and files are stored *inside*
  the plan, so a saved plan or exported `.netplan` carries its configs
  and stays readable on another machine. Double-click a file to open a
  read-only viewer with line numbers, find-as-you-type, and vendor-aware
  highlighting (comments, commands, IP addresses, quoted strings). You
  can also rename a file, or save a copy back out to disk. Devices with
  attached configs show an indicator on their card, on the canvas and in
  exports.

  Viewing is deliberately read-only: a stored config documents what the
  hardware actually runs, and silently editing it would let the plan
  drift from reality. Re-import to update one.

  <img src="docs/images/props-configs.png" alt="The Configs tab with an attached Cisco running-config" width="600">

- **Sync interfaces from a config** — in the **Configs** tab, select an
  attached file and click **Sync interfaces from this…** to read its
  interface names, IP addresses, and (Cisco and MikroTik) VLAN
  access/trunk membership, and apply them to the **Interfaces** tab.
  Matched by interface name — a running-config's full name
  (`GigabitEthernet0/1`) matches NetPlanner's own abbreviated defaults
  (`Gig0/1`) without renaming either side, so it works against real
  device output out of the box. An interface the config doesn't
  mention is left alone; one the config mentions but the device
  doesn't have is added. MAC address and port speed are never
  touched — only what the config actually states.

  **Cisco IOS**: IP addressing (`ip address`; IOS-XR's `ipv4 address` too) and IOS VLANs
  (`switchport access vlan` / `switchport mode trunk` +
  `switchport trunk allowed vlan`, including `10-12,20` range syntax and
  `add`/`remove` continuation lines). `switchport trunk allowed vlan
  except …` is recognized but not applied — there's no finite VLAN list
  to represent "every VLAN but these" — so it's a no-op rather than a
  guess.
  **MikroTik RouterOS**: IP addressing (`/ip address`) and VLANs from
  either bridge VLAN filtering (`/interface bridge vlan`'s
  tagged/untagged port lists, with a bare `pvid` as fallback) or VLAN
  sub-interfaces (`/interface vlan`, which also marks the parent port
  as a trunk member). **Ubiquiti/VyOS**: IP addressing only — its
  `vif` sub-interfaces don't map onto a single access/trunk choice per
  port. Plain-text configs have no interface syntax to sync.

  Applied to the dialog's working copy, not committed directly — it
  becomes part of the same single undo step as everything else edited
  in that dialog session, and Cancel discards it like any other edit.
- **VLANs per interface** — every interface has its own VLAN
  configuration, set from the **Interfaces** tab of *Edit properties…*:
  - **Access mode** (default): the interface carries a single VLAN,
    untagged. Defaults to VLAN 1.
  - **Trunk mode**: the interface carries multiple VLANs, tagged —
    enter a comma-separated list (e.g. `10,20,30`) in the VLAN(s)
    column.

  Each interface's VLAN membership is shown on the card right under its
  MAC address (`VLAN 10` or `Trunk: 10,20,30`), in blue. Plan → Validate
  flags a trunk port left with no VLANs assigned.
- **Device cards** — devices render as sectioned cards: name header,
  optional model line, a colored device-type band, the native VLAN
  line, an optional loopback line, the interface list (name, IP, MAC,
  and VLAN per port, capped at 6 with a "+N more…" overflow), and
  optional notes at the bottom — all visible by default. *View → Show
  device details* toggles back to compact glyph+name nodes for dense
  diagrams. PDF/PNG exports draw identical cards via the shared
  `export/nodecard.py` layout.

  <img src="docs/images/card-closeup.png" alt="Close-up of firewall and switch cards" width="600">

- **Media-typed connections** — pick Copper/Ethernet, Fiber, Wireless,
  Serial, or WAN from the palette, then click two devices. Each click
  pops up that device's free ports so you choose exactly which
  interface the cable lands on; occupied ports don't appear. Each media
  type has a distinct line style (color + dash pattern).
- **No overlapping links** — parallel links between the same two devices
  automatically fan out so every cable stays visible.
- **Editing** — drag to move, double-click to rename, full undo/redo
  (Ctrl+Z / Ctrl+Shift+Z) for every mutation including interface edits.
- **Deleting** — select any device or cable and press **Delete**, or
  right-click it and choose *Delete device* / *Delete link*
  (*Edit → Delete selected* works too). Rubber-band select to remove
  several at once. Deleting a device also removes the cables attached
  to it — you're warned first, and a single undo brings the device and
  all of its cabling back, interface assignments intact. Every way of
  deleting asks first, and names the devices and cables it will remove.
  Deleting a cable frees the ports at both ends for reuse.
- **Validation** — Plan → Validate flags duplicate device names, duplicate IPs (loopbacks included), IPs and loopbacks that
  aren't addresses, duplicate MACs
  (typically a copy-paste typo; one address written two ways still counts),
  MACs that can't be read, overlapping subnets (entered in
  *Plan → Subnets…*), devices with no links, and cables whose port was
  removed.

  <img src="docs/images/validation.png" alt="Validation reporting a duplicate IP" width="600">

- **Auto-layout** — *Plan → Auto layout* → spring, circular, or Kamada-Kawai via networkx
  (backed by numpy/scipy, which are project dependencies; if they're
  ever missing the layout degrades to a simple circle instead of
  crashing). Devices snap to a grid so no two cards overlap, each site
  keeps its devices and moves with them, and blade nodes stay with
  their enclosure.
- **Zoom** — *View → Zoom In / Zoom Out / Reset Zoom* (`Ctrl+=`,
  `Ctrl+-`, `Ctrl+0`), clamped to 25%–400% so the diagram can't be
  scaled into an unreadable extreme. Each step resets the view's
  transform rather than compounding it, so zooming in and back out
  returns to exactly where you started.
- **Full screen** — *View → Full Screen* (`F11`; the platform's own
  key elsewhere) toggles full screen, and its tick follows the window.
  The palette scrolls rather than forcing the window taller than the
  screen, so it fits a 768 px display.
- **Panels** — *View → Panels* opens or closes the Palette, Properties
  and VLANs docks, so a dock closed with its ✕ can always be brought back.
- **Theme** — *View → Theme*: **System** (default — matches whatever
  your desktop hands the app, unchanged from before this existed),
  **Light**, or **Dark**. Light and Dark force a consistent palette via
  Qt's Fusion style regardless of your desktop theme; the choice
  persists across restarts.

  <img src="docs/images/dark-theme.png" alt="The Dark theme" width="600">

- **Recent projects** — *File → Open Recent* lists the last 5 opened
  `.netplan` files, most recent first, rebuilt fresh each time you open
  the menu. An entry for a file that's been moved or deleted quietly
  drops off the list instead of erroring when clicked, even if it went
  while the menu was open; the status bar says it was removed. One that
  is still there but won't open says why and offers to remove it.
- **Persistence** — plans are saved to SQLite
  (`~/.local/share/netplanner/plans.db`) with *File → Save*, and
  reopened with *File → Open saved plan…* (`Ctrl+O`), which lists them
  newest save first, with when each was last saved; portable `.netplan` JSON import/export is also available.
  Replacing or closing a plan with unsaved changes asks to save,
  discard or cancel first.
- **Export** — one-click PDF (reportlab) and PNG (Pillow) that match the
  canvas exactly: same colors, line styles, fan-out, and port labels.

  <img src="docs/images/export-png.png" alt="The sample plan exported to PNG" width="600">

## Architecture

Five layers, strictly downward dependencies (GUI never leaks into core):

| Layer | Package | Contents |
|---|---|---|
| Presentation | `netplanner/gui/` | Main window, canvas, palette, panels, dialogs |
| Application | `netplanner/app/` | Controller, undo/redo commands, validation |
| Domain | `netplanner/domain/` | Entities, networkx plan model, interface templates, layout |
| Export | `netplanner/export/` | Shared renderer + geometry, PDF and PNG exporters, style tables |
| Persistence | `netplanner/persistence/` | SQLAlchemy repository, SQLite schema, `.netplan` files |
| Shared checks | `netplanner/checks.py` | Field checks and bounds used by both the catalog loader and the plan loaders |

`netplanner/checks.py` sits beside the layers rather than in one: the
domain's equipment catalog and persistence both check their JSON with
it, so it imports nothing from `netplanner` at run time.
`tests/test_layering.py` holds it to that, and holds the domain to no
imports from persistence, export, the application layer or the GUI.

`export/styles.py` and `export/geometry.py` are shared by the canvas and
both exporters, which is what keeps on-screen and exported output
identical.

## Setup

Dependencies are managed with [uv](https://docs.astral.sh/uv/). Install it
first:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
# or: pacman -S uv   (Arch)   |   pipx install uv   (anywhere)
```

Qt links against a handful of system libraries even though PyQt6 bundles
Qt itself. Arch Linux:

```bash
sudo pacman -S glib2 libglvnd libxkbcommon-x11 dbus fontconfig freetype2 zstd \
               krb5 brotli
```

Debian/Ubuntu:

```bash
sudo apt install libglib2.0-0 libegl1 libgl1 libx11-6 libxkbcommon-x11-0 \
                 libdbus-1-3 libfontconfig1 libfreetype6 libzstd1 \
                 libgssapi-krb5-2 libbrotli1
```

A desktop install has all of these already; the full list matters on a
minimal system. It is what `objdump -p` reports as NEEDED for Qt's core
libraries, QtPdf (used to import PDF underlays) and the offscreen
platform plugin, minus what the PyQt6 wheels
bundle themselves (ICU).

Showing a window needs the **xcb** plugin as well, which pulls in eight
more `libxcb-*` libraries — `libxcb-cursor` has been mandatory since Qt
6.5. Qt loads that plugin with `dlopen`, so a missing one produces
"could not load the Qt platform plugin" and no other clue:

```bash
# Debian/Ubuntu, only needed for a GUI on a minimal system
sudo apt install libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
                 libxcb-keysyms1 libxcb-render-util0 libxcb-render0 \
                 libxcb-shape0 libxcb-util1
# Arch
sudo pacman -S xcb-util-cursor xcb-util-wm xcb-util-image \
               xcb-util-keysyms xcb-util-renderutil xcb-util
```

Then, from the repository root:

```bash
uv sync --extra dev
```

That creates `.venv/`, installs the exact versions recorded in `uv.lock`,
and installs NetPlanner itself in editable mode. uv fetches its own
Python if you do not have 3.12+; there is no separate venv step.

Commands run through `uv run`, which activates the environment for you:

```bash
uv run netplanner        # launch the app
uv run pytest            # run the tests
```

`source .venv/bin/activate` works too if you prefer an activated shell.

## Dependency pinning

Every runtime and development dependency is pinned to an exact version in
`pyproject.toml` (`numpy==2.5.2`, not `numpy>=1.26`), and `uv.lock`
records the resolved version **and the SHA-256 hash** of every artifact,
including transitive ones.

This is a supply-chain measure, and it buys three specific things:

- **An update is a commit, not an event.** With a floor like `>=1.26`, a
  compromised or simply broken release enters the project the next time
  anyone runs an install, on whatever machine happens to install first.
  With a pin, that release cannot arrive until someone changes a line and
  a reviewer approves it. The dependency set becomes reviewable history.
- **The artifact is verified, not just named.** A version number alone
  does not tell you that the file you downloaded is the file the
  maintainer published. `uv sync` checks each download against the hash
  in `uv.lock` and fails if it differs, so a tampered or substituted
  artifact stops the install rather than executing.
- **What CI tested is what ships.** Developer machines, all three CI
  Python versions, and the release job resolve to identical bytes, so a
  green pipeline is evidence about the artifact users actually get — not
  about a similar one.

**The tradeoff is real and worth stating: pins go stale, and stale pins
miss security fixes.** Pinning only helps if something moves the pins.
That job belongs to Dependabot (`.github/dependabot.yml`), which opens a
grouped PR weekly against the `uv` ecosystem; the pipeline then runs in
full against the proposed versions before anyone merges. Pinning without
that is worse than floors, not better.

CI enforces this with `uv sync --locked` and `UV_LOCKED=1`: if
`pyproject.toml` and `uv.lock` ever disagree, the run fails instead of
quietly installing a set nobody reviewed. (`--frozen` is the weaker
flag — it installs from the lock but accepts one that has fallen behind
`pyproject.toml`, which is exactly the case worth catching.)

To move a pin deliberately:

```bash
uv lock --upgrade-package numpy      # or --upgrade for everything
uv sync --extra dev
uv run pytest --cov=netplanner --cov-fail-under=100
```

Commit `pyproject.toml` and `uv.lock` together — they are one unit, and
`--locked` will reject them if they drift apart.

### Python version support

NetPlanner requires **Python 3.12 or newer**. That floor is a consequence
of pinning rather than a use of any 3.12 feature: the current numpy and
scipy releases require 3.12, and the current networkx requires 3.11, so
covering 3.10 and 3.11 as well would mean three different pinned versions
of each — which is not pinning. Supporting one exact set per dependency
was the more valuable half of the trade.

## Run

```bash
uv run netplanner
# or: uv run python -m netplanner.main
```

### Quick tour

1. Click **Router** in the palette, click the canvas — `rtr1` appears
   with four gigabit ports.
2. Click **Switch**, place `sw1`.
3. Click **Copper / Ethernet** under Connections, click `rtr1`, pick
   `Gig0/0`, click `sw1`, pick `Gig0/1` — cabled.

   <img src="docs/images/first-link.png" alt="A router and switch cabled together" width="500">
4. Right-click `sw1` → *Edit properties…* → **Interfaces** tab to add a
   port and type `25` next to Gbps, set IPs, paste in real MAC
   addresses, or switch a port to **Trunk** mode and list its VLANs
   (e.g. `10,20,30`).
5. Switch to the **General** tab to set a device model, a loopback IP,
   a native VLAN (defaults to 1), a status (Active/Planned/Broken), and
   notes — all show up on the card immediately, with Planned adding
   gray stripes and Broken adding red/black hazard stripes.
6. Each device card lists every port with its IP, MAC, and VLAN —
   uncheck **View → Show device details** if you prefer compact nodes.
7. **File → Export PDF…** for a shareable diagram.
8. **View → Theme** to force Light or Dark regardless of your desktop
   setting, and **View → Zoom In/Out** (or **Ctrl+=** / **Ctrl+-**) once
   the diagram grows past one screen.
9. Got a real running-config for `sw1`? *Edit properties…* → **Configs**
   → **Import config…**, select it, then **Sync interfaces from
   this…** to pull its IPs and VLANs onto the ports you just laid out.

Esc always returns to Select/Move mode. **File → Open Recent** remembers
the last 5 projects you opened, so the next session starts one click
from where you left off.

## Test

```bash
uv run pytest
```

The GUI tests need a Qt platform plugin; they set `QT_QPA_PLATFORM=offscreen`
themselves, so no display server is required.

To run what CI runs:

```bash
uv sync --locked --extra dev                           # exactly what CI installs
uv run ruff check .                                    # lint (incl. bandit rules)
uv run mypy netplanner                                 # types
uv run pytest --cov=netplanner --cov-fail-under=100    # tests + coverage gate
uv run python .github/scripts/startup_smoke.py         # launches the app, quits itself

# static analysis: semgrep in its own environment, from its hashed lock
SEMGREP_VENV=$(mktemp -d)
uv venv -q --python 3.12 "$SEMGREP_VENV"
uv pip install --python "$SEMGREP_VENV" --require-hashes -r .github/semgrep/requirements.txt
"$SEMGREP_VENV/bin/semgrep" scan --config p/python --config p/security-audit --metrics=off --error .
rm -rf "$SEMGREP_VENV"
```

Coverage is at 100% of lines **and branches**, and the gate enforces
both, so new code needs tests to merge. Branch coverage is the half that
catches an untested guard: a line gate is satisfied the first time an
`if` runs, whichever way it went.

Every feature listed above also has a test that drives it as a user
would: a palette button, a menu action, a canvas context menu, or a
dialog's own widgets and its OK button. Most are in
`tests/test_user_flows.py`, and sites, text boxes, underlays, theme and
persistence have theirs beside their other tests. Each one checks what
the user sees, such as the device, its card, or a single undo step. Only
what would wait for a person is stubbed: a modal's `exec`, a message
box, a file chooser, the catalog picker's choice.

`tests/conformance/` is the conformance corpus: input `.netplan` files
and the validation issues, link speeds, VLAN legend and config sync
result each one gives, as plain JSON a reimplementation can check itself against,
and in its `exports` area the PNG and PDF each one exports to. Its README
specifies the files, and how an export is compared. The cases are defined in
`tests/conformance/generate.py`; after changing one, regenerate with
`uv run python tests/conformance/generate.py` and commit the result.
`tests/test_conformance.py` fails if the files and the definitions
disagree.

`tests/fixtures/history/` keeps a `.netplan` file for each shape the
format has had and a `plans.db` sample from before and after each
schema change, each written by the build of its day and never edited.
`tests/test_format_history.py` opens each one (the databases always as
a copy) and checks what comes back, and fails if a fixture changes, or
if the format version moves, the saver's output changes or a column is
added without a new one.
Its README lists them and says how to add one.

`tests/test_round_trip.py` checks the round-trip guarantee with
[Hypothesis](https://hypothesis.readthedocs.io). It generates plans with
every kind of device and edited ports, transceivers, configs, hardware,
cables, sites, text boxes, underlays, VLANs, subnets and any Unicode text.
For each one it checks that saving to SQLite, exporting a `.netplan`,
importing it and exporting PDF and PNG gives an identical plan and
byte-identical pictures. A failure is shrunk to the smallest plan that
loses something.

Nothing is excluded — there is no `# pragma: no cover` anywhere in the
package. A pragma is a claim that a line cannot run, and it is worth as
much as the reasoning behind it, which is to say it should be a test or
a deletion instead. Warnings are errors (`filterwarnings = ["error"]`), which
is how a deprecation in PyQt6 or SQLAlchemy announces itself on the weekly
scheduled run rather than on launch day.

## CI/CD

`.github/workflows/ci.yml` runs on every push and pull request, weekly on
a schedule, and is called by the release workflow:

| Job | What it guards |
| --- | --- |
| Commit messages | Every commit in a PR follows the git conventions: `Area: what changed` subjects of at most 72 characters, a blank line, bodies wrapped at 72, no fixup, squash, amend or WIP commits (`.github/scripts/check_commits.py`) |
| Lint | ruff, reported as inline annotations on the diff |
| Type check | mypy, blocking — zero errors on `netplanner/` |
| Tests | Python 3.12–3.15, gated at 100% line and branch coverage |
| Startup smoke | launches the real entry point; catches import errors a green suite misses |
| Dependency audit | pip-audit against the dependencies exported from `uv.lock` |
| Static analysis | semgrep's `p/python` and `p/security-audit` rulesets, a broader pattern set than ruff's bandit rules |
| Container image | builds and hardening-checks both Docker images (see below) |
| Build and verify distributions | `uv build`, installs the wheel clean, checks the console script |
| CI passed | aggregate gate — fails if any job above failed or was canceled; this is the one branch protection requires |

The source distribution carries the whole test suite, with the helpers,
fixtures and commit-message check it reads, and `uv.lock` (`MANIFEST.in`),
so the tests run from an unpacked sdist too, against the locked versions:

```bash
d=$(mktemp -d) && uv build --sdist -o "$d" && tar xzf "$d"/netplanner-*.tar.gz -C "$d"
cd "$d"/netplanner-*/ && uv sync --locked --extra dev
QT_QPA_PLATFORM=offscreen uv run --locked pytest -q
```

Every job that runs the project installs with `uv sync --locked`, so a
lockfile that disagrees with `pyproject.toml` fails the run rather than
resolving around it. The static analysis job installs only semgrep, from
its own hashed lock in `.github/semgrep/requirements.txt`.

Security scanning of the source runs in two required jobs. In the Lint
job, ruff's `S` rules are the flake8-bandit checks. The static analysis
job runs semgrep's `p/python` and `p/security-audit` rulesets over the
whole repository, tests included; `.semgrepignore` lists what it skips.
Both fail `CI passed`. They are pattern rules, not dataflow analysis (see
SECURITY.md). There is no CodeQL workflow. The repository is
private, and GitHub code scanning on a private repository needs a Code
Security license.

Tagging `vX.Y.Z` runs the same pipeline, verifies the tag matches the
version in `pyproject.toml`, and publishes a GitHub release with the
distributions and their checksums.

Every action reference, across `.github/workflows/` and
`.github/actions/setup/action.yml`, is pinned by full commit SHA rather
than a mutable tag — `actions/checkout@<sha>` — with the version kept as
a trailing comment (`# v7`) so Dependabot can still move the pin forward.

## Docker

Two images, for two jobs. Neither replaces installing NetPlanner
normally — a desktop application is better served by a distribution
package than by a container.

### Running the gates

The useful one. Reproduces CI exactly, with no display and nothing
installed on the host:

```bash
docker compose run --build --rm ci
```

That runs `ruff check .`, `mypy netplanner`, and the test suite with the
100% coverage gate, the same three commands the pipeline's lint, type
check and test jobs run. CI requires more than those: the startup smoke,
dependency audit, semgrep, image and package jobs aren't run in the
container, so a green container doesn't guarantee a green pipeline.

**`--build` is not optional after you change anything.** `docker compose
run` builds only when the image is missing, not when the sources it was
built from have moved, so without it you get a silent rerun of the last
image with no indication that is what happened.

### Running the GUI

Which service depends on your session:

```bash
echo $XDG_SESSION_TYPE
```

**Wayland** — no grant to make, and nothing to revoke:

```bash
docker compose up netplanner-wayland
```

If the daemon needs `sudo`, name the two variables explicitly:

```bash
sudo XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" WAYLAND_DISPLAY="$WAYLAND_DISPLAY" \
     docker compose up netplanner-wayland
```

`sudo -E` is not enough. sudoers resets the environment and deletes
`XDG_RUNTIME_DIR` specifically, so `-E` leaves both variables blank and
compose refuses to start. Assignments written before the command survive
that; adding yourself to the `docker` group avoids the question entirely,
at the cost of an account that is effectively root on the host.

The compositor hands each client its own socket, so only that one socket
is shared. Expect a warning that `XDG_RUNTIME_DIR` is not mode 0700: the
root filesystem is read-only, so it points at the container's `/tmp`
tmpfs instead. Harmless.

**X11** — works, with a caveat worth reading first:

```bash
sudo pacman -S xorg-xhost           # Arch; xhost is not installed by default
xhost +SI:localuser:$USER           # grant your X server to your own account
docker compose up netplanner        # sudo DISPLAY="$DISPLAY" ... if sudo is needed
xhost -SI:localuser:$USER           # revoke when finished
```

**The `xhost` line is the whole security question, and it is why the
Wayland path is preferred where it applies.** X11 has no
meaningful isolation between clients: anything that can reach your X
server can read your keystrokes and screenshot other windows. Granting
it to a local account is much narrower than the `xhost +local:` you will
find in most tutorials, which grants it to everything on the machine —
but it is still a real grant, and it is why this is not the recommended
way to run the application.

On Wayland this goes through XWayland, which works but adds a layer.
There is no native Wayland path here; Qt would need the compositor
socket forwarded and the isolation story is different again.

Plans and logs live in a named volume (`netplanner-data`) mounted at
`/data`, so they survive the container.

The container is hardened as far as the application allows: non-root
(uid 1000), read-only root filesystem, all capabilities dropped,
`no-new-privileges`, and no network at all — NetPlanner has no listener
and makes no outbound request. A startup warning about `XDG_RUNTIME_DIR`
is expected; Qt creates its own scratch directory under the `/tmp` tmpfs.

### Building directly

```bash
docker build --target runtime -t netplanner .
docker build --target ci      -t netplanner-ci .
```

Both base images are pinned by digest, so a moved tag cannot change what
gets built. Dependabot's `docker` ecosystem moves those digests weekly;
a pin nobody updates is a frozen copy of whatever CVEs it shipped with.

The build is multi-stage. The builder stage installs **runtime
dependencies only** into `/opt/venv`, and that is what the runtime image
copies. The `ci` stage layers `--extra dev` on top for itself, so ruff,
mypy and pytest exist there and nowhere else. No uv, no compilers, no
test tree, no apt lists. Dependencies install in
their own layer keyed on `uv.lock` alone, so editing application code
does not re-resolve anything.

The runtime image carries the xcb display stack; the `ci` image does not,
because it only ever loads the offscreen plugin. Both are checked at
build time — the ci stage constructs a `QApplication`, and the runtime
stage runs `ldd` over `libqxcb.so` and fails on any unresolved library,
which needs no display to do.

`.dockerignore` is an allowlist — everything excluded, build inputs named
back in. A denylist silently ships whatever it has not heard of yet.

## Security

Full policy, threat model and known gaps: [SECURITY.md](SECURITY.md).
Report vulnerabilities through the
[security advisory form](https://github.com/christopherwc/netplanner/security/advisories/new),
not a public issue.

The short version of why any of this applies to a diagramming tool: a
plan stores attached device configs verbatim, and a running-config
contains enable secrets, community strings and PSKs — so the database is
a credential store whether or not it was meant to be one. And `.netplan`
files are made to be mailed to colleagues, so the loader is handling
untrusted input even though nothing about the workflow feels like it.

So:

- **Plans, logs, and preferences are owner-only** (`0700` directories,
  `0600` files). The default umask would leave all three readable by
  every account on the machine. The app reads each mode back. On a
  filesystem that cannot honor a mode, a file other accounts can still
  read is logged and listed in a notice at startup, and the app carries
  on rather than refusing to start.
- **Project files are bounded on load** — 64 MiB, and nesting more
  than 100 deep is refused before parsing, as a malformed file, rather
  than crashing the app. Attached configs are capped at 16 MiB, and a
  file that isn't text is refused at import: one that opens with an image, archive, PDF,
  executable or database signature, or where over 40 % of the characters
  are control characters or don't decode as UTF-8 (trailing padding
  aside). UTF-16 and UTF-32 files with a byte-order mark are decoded. Any object in a plan
  (a device, port, link, config, VLAN, subnet, site, text box, underlay
  or server component) with a field of the wrong type or out of range
  (a coordinate written as text, a color that isn't `#rrggbb`, a VLAN
  ID of 5000, a 400-digit quantity) is reported the same way, instead
  of loading and then crashing the canvas, a card or an export. So is a
  key repeated within one JSON object, which other parsers could read
  as a different plan.
- **Exports don't carry your filesystem.** A config remembers where it
  was imported from; that path is kept locally and stripped from
  `.netplan` exports, because `/home/you/clients/acme-bank/core-sw.cfg`
  describes your client list rather than the network you documented.

**Exporting a project asks first.** A `.netplan` carries attached configs
verbatim — that is the point of it — so the export names the devices
holding one and warns before writing. The question comes before the file
dialog, so declining costs nothing.

None of it encrypts anything. NetPlanner holds no secrets of its own; the
exposure is whatever is in the configs you attach, and a running-config
routinely carries enable secrets and community strings. If a config is
too sensitive to sit in plaintext under your home directory, don't attach
it.

## Environment variables

| Variable | Purpose |
| --- | --- |
| `XDG_DATA_HOME` | Base directory for the plans database and (unless overridden) logs. Default `~/.local/share`. |
| `NETPLANNER_LOG_DIR` | Overrides the log directory. Default `$XDG_DATA_HOME/netplanner/logs`; mainly for tests. |
| `NETPLANNER_LOG_LEVEL` | Console log verbosity: `DEBUG`, `INFO`, `WARNING` (default), `ERROR`. The log *file* always captures `DEBUG` and up regardless. |
| `NETPLANNER_SETTINGS_PATH` | Overrides the preferences file (theme, recent projects). Default `~/.config/NetPlanner/NetPlanner.conf`; mainly for tests. |

## Project files

- Database: `~/.local/share/netplanner/plans.db` (respects `XDG_DATA_HOME`)
  (File → Save / Open saved plan…)
- JSON projects: any path you choose, `.netplan` extension by convention
  (File → Export project… / Open project…)
  - The format is published as a JSON Schema,
    [`netplanner/schemas/netplan-v1.schema.json`](netplanner/schemas/netplan-v1.schema.json)
    (draft 2020-12), for other tools that read or write plans. It ships
    in the package, and the tests check it against what the app writes
    and opens.
  - The equipment catalog's files have schemas of their own in the same
    folder: `catalog-v1.schema.json` (a vendor's templates),
    `catalog-parts-v1.schema.json` (`parts.json`) and
    `catalog-optics-v1.schema.json` (`optics.json`), checked against the
    catalog loader the same way.
- Preferences: `~/.config/NetPlanner/NetPlanner.conf` — theme choice and
  the Open Recent list (see above to override the path). Restricted to
  the owner (`0700`/`0600`) after every write, like the database and log
  directory — see [SECURITY.md](SECURITY.md).
- `uv.lock`: the resolved dependency set with hashes — committed, and
  updated together with `pyproject.toml`
