# NetPlanner User Guide

A hands-on tutorial for designing, documenting and exporting network plans
with NetPlanner. It walks through building a small site from an empty canvas
to a finished, validated, exported diagram, and then covers every feature in
detail.

> All screenshots in this guide were taken from NetPlanner itself, using the
> sample "Head Office" plan that the tutorial builds up. They use the
> **Light** theme (*View → Theme → Light*).

---

## Contents

1. [Installing and launching](#1-installing-and-launching)
2. [A tour of the window](#2-a-tour-of-the-window)
3. [Tutorial: your first plan in ten minutes](#3-tutorial-your-first-plan-in-ten-minutes)
4. [Working with devices](#4-working-with-devices)
5. [Vendor templates, modules and server hardware](#5-vendor-templates-modules-and-server-hardware)
6. [Interfaces, speeds and VLANs](#6-interfaces-speeds-and-vlans)
7. [Cabling: links, media types and bandwidth](#7-cabling-links-media-types-and-bandwidth)
8. [Security and life-safety devices](#8-security-and-life-safety-devices)
9. [Configuration files](#9-configuration-files)
10. [Sites, text boxes and floor-plan underlays](#10-sites-text-boxes-and-floor-plan-underlays)
11. [Exploring a plan: VLAN highlighting, zoom, layout, themes](#11-exploring-a-plan-vlan-highlighting-zoom-layout-themes)
12. [Validating a plan](#12-validating-a-plan)
13. [Saving, opening and sharing](#13-saving-opening-and-sharing)
14. [Exporting PDF and PNG diagrams](#14-exporting-pdf-and-png-diagrams)
15. [Reference: menus, mouse and keyboard](#15-reference-menus-mouse-and-keyboard)
16. [Troubleshooting](#16-troubleshooting)

---

## 1. Installing and launching

NetPlanner is a Linux desktop application written in Python with a PyQt6
interface. It needs **Python 3.12 or newer**, and its dependencies are
managed with [uv](https://docs.astral.sh/uv/).

```bash
# 1. Install uv (once)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. From the repository root, install NetPlanner and its pinned dependencies
uv sync

# 3. Launch
uv run netplanner
```

On a full desktop install, that's all you need. On a minimal system, Qt
needs a few system libraries: see the *Setup* section of
[README.md](README.md) for the exact `apt` / `pacman` package lists. If
the app fails with *"could not load the Qt platform plugin"*, the `libxcb-*`
packages listed there are missing.

Your plans are stored in a local SQLite database at
`~/.local/share/netplanner/plans.db`; **File → Open saved plan…** opens
one again. You can also open and save portable
`.netplan` project files anywhere on disk (see
[section 13](#13-saving-opening-and-sharing)).

NetPlanner makes that folder, the database and its log readable only by
your account. If it can't, it tells you when it starts (see
*Troubleshooting*).

---

## 2. A tour of the window

![The NetPlanner main window with the sample Head Office plan](docs/images/main-window.png)

The window has five areas:

| Area | Where | What it does |
|---|---|---|
| **Menu bar** | Top | *File*, *Edit*, *View* and *Plan* menus. See the [reference](#15-reference-menus-mouse-and-keyboard). |
| **Palette** | Left dock | Every tool: equipment to place, connection types to cable with, and annotations. It scrolls when the window is too short to show them all. |
| **Canvas** | Centre | The diagram itself. You place, move, cable and edit everything here. |
| **Properties** | Right dock, top | Reserved for selection details. For now it says where editing lives: right-click a device → *Edit properties…*; right-click or double-click a cable, site or text box. |
| **VLANs** | Right dock, bottom | A legend of every VLAN in the plan, with checkboxes to highlight one or more. |

The window title shows the current plan name ("NetPlanner — Head Office").
Docks can be dragged to another edge or floated as separate windows.

### The palette

<img src="docs/images/palette.png" alt="The palette dock" align="right" width="200">

The palette is a column of mutually exclusive tool buttons. Exactly one tool is
active at a time:

- **Select / Move**: the default. Click to select, drag to move,
  rubber-band to select several, and double-click to edit.
- **Equipment**: Router, Switch, Firewall, Server, Enclosure, Access Point, Dish
  Radio, AP Radio, Workstation, Other. Click one, then click the canvas to
  place it.
- **⧉ From template…**: opens the vendor model catalog. The chosen model
  becomes the active tool.
- **Security & Life Safety**: Access Control Panel, Card Reader, Keypad,
  REX Sensor, Door Contact, Security Camera, Intrusion Alarm Panel, Fire
  Alarm Panel.
- **Connections**: Copper / Ethernet, Fiber, Wireless, Serial, WAN. Each
  button is coloured like the cable it draws, lightened or darkened as far
  as the theme needs for the label to stay readable.
- **Annotations**: Text box and Site.

A tool **stays armed** after you use it, so you can drop five switches or
run ten cables in a row. Press **Esc** at any time to return to
Select / Move.

<br clear="right">

---

## 3. Tutorial: your first plan in ten minutes

This walkthrough builds a small network from scratch, introducing the core
workflow: place, cable, configure, check and export.

### Step 1: Start a new plan and name it

Choose **File → New plan** (`Ctrl+N`). You get an empty canvas:

![An empty plan](docs/images/empty-window.png)

Choose **File → Rename plan…** and type `Head Office`. The plan name
becomes the window title and the **title printed on every export**.

### Step 2: Place a router and a switch

1. Click **⇄ Router** in the palette.
2. Click anywhere on the canvas. A router card named **`rtr1`** appears,
   with four 1 Gbps ports (`Gig0/0`–`Gig0/3`).
3. Click **⇉ Switch**, then click to the right of the router. You get
   **`sw1`**, with eight 1 Gbps ports and two 10 Gbps uplinks
   (`Ten0/1`, `Ten0/2`).

Devices are **auto-named** from their type: `rtr1`, `rtr2`, `sw1`,
`fw1`, `srv1`, `ap1`, `dish1`, `apr1`, `ws1`, `acp1`, `rdr1`, `cam1`,
and so on. NetPlanner always picks the next free number.

> **Tip:** Double-clicking an *empty* part of the canvas in Select mode
> asks for a name and creates a generic **Other** device. That's handy for
> one-off boxes.

### Step 3: Cable them together

1. Click **— Copper / Ethernet** under *Connections*.
2. Click `rtr1`. A menu pops up listing the router's **free** ports and
   their speeds. Pick `Gig0/0`.
3. Click `sw1` and pick `Gig0/1` from its menu.

![Picking a port when cabling: only free ports are listed](docs/images/port-picker.png)

The cable is drawn with both port names at its ends:

![A router and switch cabled together](docs/images/first-link.png)

Ports that already carry a cable never appear in the picker. In the shot
above, `sw2`'s `Ten0/1` is missing from the list because it's already
patched to the core switch. If you change your mind halfway, click empty
canvas (or the first device again) to cancel the half-made cable.

### Step 4: Describe the devices

Right-click `rtr1` and choose **Edit properties…**. On the **General**
tab, set a device model (for example `ISR 4331`) and a loopback IP. On the
**Interfaces** tab, give `Gig0/0` an address such as `10.10.10.1/24`.
Click **OK** and the card updates immediately. Everything you changed in
that dialog is **one undo step**.

Sections [4](#4-working-with-devices) and
[6](#6-interfaces-speeds-and-vlans) cover both tabs in full.

### Step 5: Add context

- Click **▭ Site**, then click the canvas to drop a box named *Server
  Room* behind your equipment. Drag its bottom-right corner to resize it
  around the devices.
- Click **🗨 Text box** to add a note such as "DMZ not yet cabled".

### Step 6: Check and export

1. **Plan → Validate** checks for duplicate device names, IPs and MACs, overlapping
   subnets and unconnected devices.
2. **File → Save** (`Ctrl+S`) stores the plan in your local database.
   **File → Open saved plan…** (`Ctrl+O`) brings it back next time.
3. **File → Export PDF…** produces a diagram you can hand to anyone.

That's the whole loop. The rest of this guide goes deeper into each part,
using the fuller *Head Office* sample plan shown in the screenshots.

---

## 4. Working with devices

### Device cards

Every device is drawn as a sectioned **card**:

![Close-up of firewall and switch cards](docs/images/card-closeup.png)

From top to bottom:

1. **Header**: type glyph and device name (`fw1`).
2. **Model line**: manufacturer and model, in italics (`Meraki MX68`).
3. **Type band**: the device type in its colour (FIREWALL, SWITCH…).
4. **Native VLAN** line, plus **Loopback** when one is set.
5. **Config indicator**: "1 config file attached" when configs are stored
   on the device (see `sw-core`).
6. **Interface list**: each port's name, IP, MAC and VLAN membership. A
   coloured chip marks each VLAN the port carries. Up to six ports are
   listed, then "+N more…".
7. **Notes**: up to three lines of your free-form notes, ending in "…" if
   longer. The full text is always saved.

For a dense diagram, untick **View → Show device details** to switch to
compact glyph-and-name nodes:

![Compact view with device details hidden](docs/images/compact-view.png)

### Selecting, moving, renaming and deleting

| To… | Do this (in Select / Move mode) |
|---|---|
| Select | Click a device, cable, site or text box. Drag on empty canvas to rubber-band select several items. |
| Move | Drag a device. Cables follow, and site membership updates automatically. |
| Rename | Double-click the device, or right-click → **Rename…**. A name another device already has (in any case) is refused, and so is a blank one; either way you're asked again, with the name to edit. |
| Edit everything else | Right-click → **Edit properties…** |
| Delete | Select and press **Delete** (or **Backspace**), use **Edit → Delete selected**, or right-click → **Delete device**. |

![Right-click menu on a device](docs/images/device-context-menu.png)

Deleting a device **also deletes its cables**. NetPlanner warns you first,
and a single **Ctrl+Z** brings back the device, all its cables and their
port assignments.

### The General tab

Right-click a device → **Edit properties…** opens a tabbed dialog. The
**General** tab holds device-wide settings:

![The General tab of the device properties dialog](docs/images/props-general.png)

| Field | Meaning |
|---|---|
| **Manufacturer / Device model** | Free text, such as `Cisco` / `C9300-48P`. Shown on the card's model line. |
| **Apply template…** | Replaces the ports with a catalog model's real ones. See [section 5](#5-vendor-templates-modules-and-server-hardware). |
| **Loopback IP** | A device-level address in CIDR form (`10.255.0.1/32`), not tied to any port. Highlighted on the card. An address without a prefix reads as a `/32`; text that isn't an address is refused on OK, even when another field was the one edited, until it is fixed or cleared. |
| **Native VLAN** | Device-wide native or management VLAN, 1–4094. Defaults to **1**. |
| **Status** | **Active**, **Planned** or **Broken**. See below. |
| **Notes** | Free text shown at the bottom of the card. |

### Status tags: Active, Planned, Broken

Status changes how the whole card is painted, while keeping the device's
type colours:

![Broken router, planned access point and planned switch](docs/images/status-tags.png)

- **Active** (default): normal colours.
- **Planned**: grey diagonal stripes, for equipment that's designed but not
  yet installed (`ap1` and `sw2` above).
- **Broken**: red and black hazard-tape stripes, for failed equipment
  (`rtr1`, whose note records the RMA).

The stripes are semi-transparent, so the text underneath stays readable.
Status renders the same way on screen, in PDF and in PNG.

### Undo and redo

Every change can be undone: placing, moving, renaming, cabling,
property edits, deletions, sites, text boxes, underlays and
**Plan → Auto layout**. Use **Edit → Undo**
(`Ctrl+Z`) and **Edit → Redo** (`Ctrl+Shift+Z`). An *Edit properties…*
session counts as a single step, however many fields you changed. Each
is greyed out when there is nothing to undo or redo, as in a plan just
opened.

---

## 5. Vendor templates, modules and server hardware

Generic devices get a sensible default port set. When you're documenting real
hardware, start from the **template catalog** instead. It contains hundreds
of models from Cisco, Meraki, MikroTik, Dell, HPE, Lenovo, Supermicro and
others, each with its real port list, console and management ports.
The catalog's files are described by JSON Schemas,
[`netplanner/schemas/catalog-v1.schema.json`](netplanner/schemas/catalog-v1.schema.json)
for each vendor's templates, plus
[`catalog-parts-v1`](netplanner/schemas/catalog-parts-v1.schema.json) and
[`catalog-optics-v1`](netplanner/schemas/catalog-optics-v1.schema.json)
for the shared server parts and the optics, if you want another tool to
read them. A file can name its schema in a `$schema` key, so an editor
checks it as you type.

### Placing a model from the catalog

1. Click **⧉ From template…** in the palette.
2. Search by model, family or spec (for example `48P`, `SFP+`, `PoE`), or
   filter by manufacturer.
3. Select a model and click **OK**, or double-click it.

![The template picker filtered to C9300 48-port switches](docs/images/template-picker.png)

The line under the list shows where each model's port data was
transcribed from, and when it was last checked.

After you click **OK**, the palette button shows the model's name and stays
armed. Click the canvas once per unit to place as many as you need. Each one
is auto-named by type, gets its manufacturer and model filled in, and gets
the model's one-line spec as its notes.

### Applying a template to an existing device

Already placed a generic switch and cabled it? Open **Edit properties… →
General → Apply template…**. The picker is limited to the device's own
type. Ports are merged by name, so cables on matching ports survive. If
the template has no port matching one that's cabled, NetPlanner asks before
dropping it. Like every other edit in the dialog, this can be undone with
**Cancel**, or with **Ctrl+Z** after **OK**.

### Adding modules

On a template-based device with expansion slots (for example a modular
switch's uplink bay), the **Interfaces** tab's **Add module…** button lists
the network modules that fit its free slots. The chosen module's ports
are added as ordinary interface rows.

![The Add a module dialog for a Catalyst 9300, offering its four network modules](docs/images/add-module.png)

### Server hardware

Servers placed from a catalog template get a fourth **Hardware** tab:

![The Hardware tab listing CPUs, memory, drives, PSUs and a NIC](docs/images/props-hardware.png)

- **Add component…** offers only parts that this chassis accepts:
  processors, memory, drives, RAID/HBA controllers, boot devices, network
  cards, GPUs and power supplies. You can set the quantity and, where
  relevant, the slot. Drives are listed by size (*"3.84 TB NVMe SSD"*),
  here and in the Hardware tab's Model column. Lenovo and HPE drives are
  listed by part number with their description (*"800 GB 4XB7B07612 — 2.5in VA Mixed
  Use SAS 24Gb HS SSD"*), and the card names each drive by type
  (*"6x 800 GB SAS SSD MU"*).

  ![The Add a component dialog filtered to memory, with 16 DIMM slots free](docs/images/add-component.png)

- The summary under the table totals what's fitted (*"2x Xeon 6 6503P ·
  256 GB RAM · 4x 960 GB NVMe SSD"*), and shows what's used against the
  chassis capacity (*"sockets 2/2, DIMM slots 16/32, 2.5in bays 4/10,
  PSUs 2/2"*). NetPlanner won't let you fit more than the chassis holds.
  A drive that fits no bay, for example from an edited plan file, is
  counted as *"1 drive in no bay"*, and *Plan → Validate* says how to fix it.
  Bays that take NVMe drives only read *"2.5in NVMe-only bays"*, and
  *Add component…* offers only NVMe drives for them.
- **Network cards bring their ports with them.** Fitting the OCP NIC
  above added `OCP Port 1` and `OCP Port 2` to the server's interfaces,
  ready to cable. Removing the card asks whether to remove its ports too,
  and names any of them that has a cable plugged in (the first five, then
  how many more). **Cancel** keeps the
  card and its ports.
- The hardware summary also appears on the server's card.

### Blade enclosures and compute nodes

A blade frame or multi-node chassis is two kinds of device: an
**Enclosure**, and the compute nodes seated in its bays. Each node is a
server of its own, with its own Hardware tab, ports and cables.

1. Place an enclosure from the catalog (**⧉ From template…**, for example
   a Dell PowerEdge MX7000).
2. Right-click it and choose **Add node…**.
3. Pick a free bay and a node model that fits this enclosure, then click
   **OK**.

![The Add a compute node dialog: a bay and the node models that fit](docs/images/node-picker.png)

Nodes are placed in rows under their enclosure, in bay order. Each node's
card says which bay it's in, and the enclosure's card counts the bays in
use:

![An MX7000 enclosure with three compute nodes in slots 1 to 3](docs/images/enclosure.png)

---

## 6. Interfaces, speeds and VLANs

The **Interfaces** tab lists every port on the device, one per row:

![The Interfaces tab for the core switch](docs/images/props-interfaces.png)

| Column | What to enter |
|---|---|
| **Name** | The port name (`Gig0/1`, `eth0`, `wlan0`). |
| **Terminal** | Tick for field wiring that isn't a network port. See [section 8](#8-security-and-life-safety-devices). |
| **Maximum Interface Speed** | The port's rated speed as a plain number, such as `1`, `2.5`, `10` or `850`. **Leave it blank if unknown.** |
| **Unit** | **Gbps** or **Mbps**, saying what the number means. |
| **Negotiated** | *Read-only.* What the port will actually run at, as explained below. |
| **IP address (CIDR)** | For example `10.10.10.1/24`; a bare address reads as a `/32` host address (`/128` for IPv6). Leave it empty for none. OK refuses text that isn't an address, naming the row; *Sync interfaces* can still replace such a cell. |
| **MAC address** | Starts as `00:00:00:00:00:00`. Paste in real MACs when documenting hardware, as `00:11:22:33:44:55`, `00-11-22-33-44-55`, `0011.2233.4455` or `001122334455`; `0011-2233-4455`, `001122-334455` and space-separated pairs work too. OK refuses text that isn't a MAC address, naming the row. |
| **VLAN mode** | **Access** (one untagged VLAN) or **Trunk** (several tagged VLANs). |
| **VLAN(s)** | Access: a single ID such as `10`. Trunk: a comma-separated list such as `10,20,30`. |

Use **Add interface** and **Remove selected** to change the port list.
**Remove selected** asks first when a port has a cable plugged in: the cable stays in the
plan without a port on this device, and *Plan → Validate* flags it.
**Add module…** is covered in [section 5](#adding-modules).

**OK** checks the table before closing. If a port's name has been
cleared, or a VLAN(s) cell holds something that isn't a VLAN ID from 1
to 4094 (or, for a trunk, a comma-separated list of them), the dialog
stays open, names the row and the problem, and selects the first cell
to fix. Ranges such as `10-20` aren't read: list the IDs. To delete a
port, use
**Remove selected**; clearing its name never deletes it. A row you
added with **Add interface** and never named is simply left out.
**Sync interfaces** and **Apply template…** make the same check first
(the template picker doesn't open until the table passes),
and also refuse a new row that has no name yet, so nothing you're
partway through typing is lost.

### Speeds: maximum vs negotiated

A port's **maximum** is what the hardware is rated for. You type it
exactly, so a 2.5 GbE port or a radio measured at 450 Mbps are just
numbers, with no preset list. Fractions are kept to the kilobit, so a
T1 is `1.544` Mbps, an E1 `2.048` Mbps and a 64 kbps channel `0.064`
Mbps. Switching the **Unit** re-expresses the same speed: `2.5` Gbps
becomes `2500` Mbps.

**Negotiated** is the slower of this port's maximum and the maximum of the
port at the other end of its cable. In the screenshot above, `Gig0/4` is
a 1 Gbps port, but it's cabled to a camera's 100 Mbps PoE port, so it
negotiates **0.1** Gbps. The column updates as you type. A port with no
known speed at either end shows `—`.

### VLANs

Every interface carries its own VLAN configuration:

- **Access** (default): one VLAN, untagged. The default is VLAN 1.
- **Trunk**: several tagged VLANs. `Gig0/1` above is a trunk carrying
  `10,20,30` up to the firewall.

On the card, each port lists its membership (`VLAN 10`, or
`Trunk: 10,20,30`) with a colour chip per VLAN. A VLAN's colour comes from
its ID, so VLAN 20 is the same colour in every plan and every export.
**Plan → Validate** warns about a trunk port that has no VLANs.

---

## 7. Cabling: links, media types and bandwidth

### Media types

Each connection tool draws a distinct line style:

| Tool | Use it for |
|---|---|
| **Copper / Ethernet** | Twisted-pair patch leads. Solid dark grey line. |
| **Fiber** | Fibre runs. Solid orange, slightly heavier. |
| **Wireless** | Point-to-point and sector radio links. Dashed blue. |
| **Serial** | Console cables and security field wiring (readers, inputs). Dotted purple. |
| **WAN** | Carrier circuits. Red, dash-dot. |

Several cables between the same two devices automatically **fan out**, so
none of them is hidden behind another.

### Editing a cable

Double-click a cable, or right-click it → **Edit link…**:

![Right-click menu on a cable](docs/images/link-context-menu.png)

![The Link properties dialog](docs/images/link-dialog.png)

- **Label**: text drawn along the cable, such as a circuit ID, carrier
  reference or capacity note (*"ISP circuit CID-44812"*).
- **Media**: change the cable type after the fact.
- **Bandwidth**: entered in **Gbps** or **Mbps**, fractions included (a
  T1 circuit is `1.544` Mbps). Switching units converts the value.
- **Track interface speeds**: when ticked, the link's bandwidth follows its
  two ports and is always the slower of the two. If you later upgrade a port
  in *Edit properties…*, every attached link recomputes, and a single
  **Ctrl+Z** undoes both. While it's ticked the bandwidth field is locked.
  **Untick** it to type your own figure: once you press OK the link keeps
  whatever the field holds, so a measured or contracted rate is never
  overwritten. Tick it again to resume tracking. When neither port's speed
  is known there's no figure to follow: a link that already tracks, has
  a port and has no bandwidth of its own stays ticked, with the bandwidth
  not set, and fills in once the port gets a type. Otherwise the box is
  greyed out and the link keeps the bandwidth in the field.

Deleting a cable (select it and press **Delete**, or right-click →
**Delete link**) asks first, naming the cable by its two ends
(`sw1 Gig0/1 ↔ rtr1 Gig0/0`), and frees the ports at both ends for reuse.
**Ctrl+Z** brings it back.

---

## 8. Security and life-safety devices

The *Security & Life Safety* section of the palette covers physical-security
systems that often share a network diagram with IT equipment:

![An access control panel wired to a card reader and REX sensor](docs/images/security-devices.png)

These devices come with the **terminals they really have**, not
Ethernet ports:

| Device | Default ports |
|---|---|
| Access Control Panel (`acp`) | `eth0`, reader ports `rdr1`/`rdr2`, inputs `in1`–`in4` |
| Card Reader (`rdr`) / Keypad (`kp`) | `rdr0 (OSDP/Wiegand)` |
| REX Sensor (`rex`) / Door Contact (`dc`) | `in0 (dry contact)` |
| Security Camera (`cam`) | `eth0 (PoE)`, 100 Mbps |
| Intrusion Alarm Panel (`iap`) | `eth0`, keypad bus `kp-bus`, `zone1`–`zone4` |
| Fire Alarm Panel (`facp`) | `eth0`, `slc1`, `nac1`, `nac2` |

**Wire terminals with Serial connections** and cameras with
**Copper / Ethernet**. In the sample plan, `acp1`'s `rdr1` runs to the
door reader (labelled *Door 1*) and `in1` to the REX sensor, while the
panel's own `eth0` and the camera connect to `sw-core`.

Terminals behave differently from network ports:

- Their cards show just the terminal name: no MAC and no VLAN.
- They're left out of the VLAN legend.
- In the Interfaces tab, their speed, IP, MAC and VLAN cells are locked:

![Interfaces tab of an access control panel: rdr and in ports are terminals](docs/images/props-terminals.png)

The **Terminal** checkbox switches any port between the two kinds, so a
port you add by hand can also be a terminal.

---

## 9. Configuration files

You can attach real device configurations to any device. They're stored
**inside the plan**, so a saved plan or exported project file carries them
and they stay readable on another machine.

### Attaching and viewing configs

Open **Edit properties… → Configs**:

![The Configs tab with an attached Cisco running-config](docs/images/props-configs.png)

| Button | Does |
|---|---|
| **Import config…** | Pick one or more files. The format is detected automatically: **Cisco IOS**, **MikroTik RouterOS**, **Ubiquiti** (EdgeOS and VyOS, in `set` commands, a brace-style `config.boot`, or a brace fragment of one that gives an interface a static IPv4 address), or plain text. Save configs as UTF-8 (UTF-16 or UTF-32 with a byte-order mark also work). A file that isn't text (an image or archive picked by mistake) is refused with *Import failed*, and so may text written in another encoding: save it as UTF-8 and import it again. Text that mostly reads but has a few bytes that aren't valid UTF-8 (a Latin-1 accent, say) is imported with each such sequence replaced by `�`, and *Imported with changes* names the file and how many were replaced. |
| **View** (or double-click) | Opens the read-only viewer. |
| **Rename** | Changes the stored file name. A blank name is refused, and the file keeps its name. |
| **Format…** | Changes the format a file is read as, when the guess made at import is wrong. *Sync interfaces* parses by format, so a config stored as plain text syncs nothing until it's set to its vendor. |
| **Save a copy…** | Writes the config back out to disk. |
| **Remove** | Detaches it. |
| **Sync interfaces from this…** | Fills in the Interfaces tab from the config, as described below. |

Every button but **Import config…** acts on the selected file, and is
greyed out while none is selected. After an import, rename or remove, the
file you just worked with (or the one below a removed file) stays selected.

The viewer shows line numbers and vendor-aware highlighting, and has a
find box (press **Enter** for the next match):

![The read-only config viewer](docs/images/config-viewer.png)

The viewer is deliberately **read-only**. A stored config records what the
hardware actually runs, so to update it you import it again.

### Syncing interfaces from a config

Select a config and click **Sync interfaces from this…**. NetPlanner reads
the interface names, IP addresses and, for Cisco and MikroTik, VLAN
access and trunk membership, then applies them to the Interfaces tab:

- Interfaces are matched by name, and full names match NetPlanner's short
  forms: `GigabitEthernet0/1` in the config matches `Gig0/1` on the card.
  If two ports on the card would both match (say `Gi0/1` and `Gig0/1`
  for the config's `GigabitEthernet0/1`), the one named exactly as the
  config writes it, ignoring case, is synced. If neither is, the
  interface is skipped and the message names it and both ports: rename
  one of them as the config does, or remove the extra one, and sync
  again. A terminal never takes the values, so beside a network port
  it doesn't count here. If the ports named as the config names it
  are all terminals, nothing changes and the message lists the
  terminal: a port the config doesn't name never takes its values.
- An interface the config doesn't mention is left alone. One the config
  mentions that the device lacks is added.
- **MAC addresses and speeds are never touched.**
- VLAN IDs outside 1–4094 (0 and 4095 are reserved) are skipped, and a
  range like `4000-4095` stops at 4094.
- The sync edits the dialog's working copy, so **Cancel** discards it and
  **OK** commits it as one undo step.

Support by vendor:

| Format | IPs | VLANs |
|---|---|---|
| Cisco IOS (and IOS-XR's addresses) | `ip address`, or IOS-XR's `ipv4 address` (an IOS-XR running-config is recognised by its `!! IOS XR Configuration` banner, so a copy without it needs **Format…**; an `interface preconfigure` block is read as that port, and a sub-interface such as `Bundle-Ether10.100` is added as a port of its own) | `switchport access vlan`, `switchport mode trunk` and `switchport trunk allowed vlan` (including ranges like `10-12,20` and `add`/`remove` lines; `except` is recognised but not applied). An `interface range`, list or dash-range block (`Gi0/1 - 4`, `Ethernet1/1-4`) is skipped: it names no single port |
| MikroTik RouterOS | `/ip address`. An entry marked `disabled=yes` isn't in use on the router, so it syncs nothing, here or in the VLAN column | Bridge VLAN filtering (`/interface bridge vlan` tagged/untagged lists, or `pvid`), and `/interface vlan` sub-interfaces. A disabled bridge port, bridge VLAN or VLAN interface entry is skipped. For a bridge port, a later `set`, `enable`, `disable` or `remove` that selects it by its one interface is followed and the last one counts; a port out of the bridge takes none of the bridge's VLANs and is left as it is in the plan. Other entries are read as each line states them, as an export writes them |
| Ubiquiti / VyOS | `set interfaces … address` commands (quoted, as VyOS exports them, or bare) and `address` lines in brace blocks, on ethernet, bonding, bridge, switch, wireless, WireGuard, tunnel, VTI, VXLAN and VyOS's other interface types with a static address (not PPPoE or WWAN; for OpenVPN, its `local-address`, with the prefix its `subnet-mask` gives; a server- or client-mode OpenVPN interface syncs nothing), directly inside an interface or its `vif` block (an `address` in any other nested block, such as `dhcpv6-options` or `vif-s`, is ignored, and so is an interface block outside `interfaces {`, such as an IPsec peer's `tunnel`; a fragment with no `interfaces {` wrapper still counts its top-level interface blocks); an interface with several addresses syncs the first one in the file | Not synced |
| Plain text | — | — |

---

## 10. Sites, text boxes and floor-plan underlays

These three annotation types add context to a diagram without changing the
network topology. They have no ports, take no cables, and never affect
validation.

### Sites

A **site** is a coloured box drawn behind everything else, marking where
equipment physically lives: a room, rack, building or closet.

1. Click **▭ Site**, then click the canvas.
2. Enter a **Name**, choose a **Color**, and add **Notes** such as an
   address, rack numbers, access instructions or contacts.

![The Site dialog](docs/images/site-dialog.png)

- Drag a site's body to move it. Drag its **bottom-right corner** to
  resize it.
- Double-click a site (or right-click → **Edit site…**) to edit it.
- **Membership is positional.** A device belongs to whichever site its card
  sits in, so dragging equipment in or out is all it takes. The dialog
  tells you how many devices are currently inside.
- Deleting a site removes only the box. The devices on it stay put.

### Text boxes

Click **🗨 Text box**, then click the canvas to place a free-floating
label. Set its text, font size, bold, colour and wrap width:

![The Text box dialog](docs/images/textbox-dialog.png)

Drag to move it, double-click (or right-click → **Edit text…**) to change
it, and press **Delete** to remove it. A text box with no text (only
spaces, say) isn't placed, and NetPlanner says so. Text boxes paint their
own white panel, so they stay readable on any theme. Use them for region
labels ("DMZ", "Rack 3"), caveats, or planned changes.

### Underlays: floor plans and site maps

**File → Import underlay (PDF or image)…** places a drawing behind the
whole diagram, so you can lay equipment out over the real building. It
accepts PDF (multi-page PDFs ask which page to use), PNG, JPEG, BMP, GIF,
WebP and TIFF. A picture that reads but can't be stored in the plan (as
a PNG) is refused with its size; save it as a PNG or JPEG file and
import that.

![A floor-plan underlay behind the diagram](docs/images/underlay.png)

- An underlay arrives **locked**. Clicks pass straight through it, so
  placing, cabling and selecting all work as if it weren't there.
- **Right-click** it to unlock it, adjust its opacity, or delete it:

  ![Right-click menu on an underlay](docs/images/underlay-context-menu.png)

- Once unlocked, drag to move it and drag the bottom-right corner to
  resize it. The aspect ratio is kept, so a floor plan never distorts.
- **Underlay opacity…** fades the drawing (50% by default) so the cards
  stay readable.
- **Lock** it again once it's in place. If a site box covers the drawing
  and catches your right-clicks, use **Plan → Unlock all underlays** /
  **Lock all underlays**.

The drawing is stored **inside the plan** as a PNG. PDFs are rasterised at
import (up to 4096 px on the longest side). Only the file's name is kept,
never its path, and re-encoding drops metadata such as a phone photo's GPS
location.

---

## 11. Exploring a plan: VLAN highlighting, zoom, layout, themes

### VLAN highlighting

The **VLANs** dock lists every VLAN in the plan with its colour swatch and a
usage summary, such as *"4 device(s) · 4 access, 2 trunk, native on 1"*.

Tick one or more VLANs to **highlight** them. Devices and ports carrying
those VLANs keep full colour, and everything else fades to grey. Here,
VLAN 30 (the security VLAN) is highlighted:

![VLAN 30 highlighted: security devices and their path stay in colour](docs/images/vlan-highlight.png)

**Select all** and **Clear** toggle the whole list. Highlighting only
recolours: nothing moves or resizes. **Exports honour the active
highlight**, which makes it easy to hand someone a "just VLAN 30" diagram.

### Zoom

| Action | Menu | Shortcut |
|---|---|---|
| Zoom in | *View → Zoom In* | `Ctrl+=` (`Ctrl++`) |
| Zoom out | *View → Zoom Out* | `Ctrl+-` |
| Reset to 100% | *View → Reset Zoom* | `Ctrl+0` |

Zoom is limited to 25%–400%. Use the scroll bars to pan.

### Panels

The **Palette**, **Properties** and **VLANs** panels are docks: drag one by its title
bar to move it, drop it on another dock to share its space as a tab, or
close it with its ✕. **View → Panels** lists all three, ticked while open
(a dock tabbed behind another still counts as open); choose one to open or
close it.

### Full screen

**View → Full Screen** (`F11`) fills the screen with the window, and
choosing it again (or pressing `F11`) returns it to its previous size.
The menu entry stays ticked while the window is full screen, however it
got there. On macOS the shortcut is `Ctrl+Cmd+F`, and on Windows
`Alt+Enter` works too.

### Auto layout

**Plan → Auto layout** repositions every device, with one of three
layouts from its submenu:

- **Spring**, a force-directed layout: linked devices pull together.
  It's useful for untangling an imported or hand-sketched plan.
- **Circular**: devices evenly around a circle.
- **Kamada-Kawai**: a force-directed layout that spaces devices by how
  many links apart they are. It is often tidier than Spring for small
  plans.

Devices are placed on a grid sized to the largest card, each as
near as possible to where the layout wants it, so no two cards overlap.

- **Sites keep their devices.** Each site's devices are laid out inside
  it, and the site moves with them as one block. A site too small for its
  devices grows to fit; a site never shrinks. A site inside another (a
  rack in a hall) stays inside it, and an empty site keeps its place
  relative to the rest of the plan.
- **Blade nodes stay with their enclosure**, re-seated in their bays
  under it, and go into whatever site the enclosure is in.
- **Text boxes and underlays don't move.** Sites do, so sites drawn over
  a floor plan won't line up with its rooms afterwards.

![The sample plan after Auto layout: each site keeps its devices](docs/images/auto-layout.png)

Auto layout is one step on the undo stack: **Ctrl+Z** puts every device
and every site back where it was, sizes included.

### Themes

**View → Theme** offers **System** (the default, which follows your
desktop), **Light** and **Dark**. Your choice is remembered between
sessions.

![The Dark theme](docs/images/dark-theme.png)

The canvas background follows the theme, and so do site boxes, because their
fill is a light tint over whatever is behind them. Device cards and text
boxes paint their own panels, so they look the same in every theme.
**Exports are unaffected by the on-screen theme:** PDF and PNG always use a
white page.

---

## 12. Validating a plan

**Plan → Validate** checks the plan for common mistakes:

- **Duplicate device names**, ignoring case and surrounding spaces. Renaming
  or adding a device refuses a name another device has, but a plan saved
  before that, or imported, can still hold two.
- **Duplicate IP addresses**, on ports and loopbacks alike: a loopback that
  is also a port's address on another device is an error. Two routers
  given one loopback get a warning, since an anycast loopback is sometimes
  shared on purpose. A loopback that repeats a port on its own device (a
  `Loopback0` port synced from a config) is fine.
- **IP addresses that can't be read**, on a port or as a device's loopback,
  such as `10.0.0.256/24`. Device properties refuses either on OK, so one
  comes only from a plan file or an older save.
- **Duplicate MAC addresses**, usually a copy-paste error. One address
  written two ways (`00:11:22:33:44:55` and `0011.2233.4455`) still counts.
- **MAC addresses that can't be read** (a warning). Device properties
  refuses one on OK, so one comes only from a plan file or an older save.
- **Overlapping subnets**, from the plan's address list (see below)
- **Devices with no links**
- **Trunk ports with no VLANs assigned**
- **Links plugged into a port that no longer exists**, for example after
  applying a template that dropped a cabled port. Delete the link and
  draw it again to a port.
- **Modules that don't fit their cage**, such as a QSFP module in an SFP
  port (a warning: some platforms take a module their cage wasn't built
  for)
- **A module's ports left in a slot the catalog has since renumbered** (a
  warning). So far this is the 2RU Catalyst 8300: subslot 0/2 was its PIM
  slot and is now its second NIM slot, so one saved with a PIM still has
  `Cellular0/2/0` there. Rename it to `Cellular0/3/0`, which keeps its
  cable, or remove it and fit the PIM again with *Add module…*. A slot
  holding other ports too, such as a cellular NIM's, isn't flagged.
- **Cables and modules that can't work together on a link**: two ends
  that drive different media or use different optical standards, or a
  cable that doesn't suit the module in a port it is plugged into
- **Links drawn in the wrong line style**, an Ethernet line run in fiber
  or the reverse (for information only)
- **Compute nodes that don't sit properly in an enclosure**: a bay the
  enclosure doesn't have, a node that doesn't fit it, or two nodes in one
  bay
- **Server hardware advice**, on servers placed from a catalog template:
  mixed CPU, DIMM or PSU models, memory population and speed, CPU power
  beyond the cooling limit, and a drive that fits no bay of the chassis
  or has no drive form set, or a SAS/SATA drive in NVMe-only bays

In the sample plan, the broken router was given the firewall's LAN address
by mistake, and validation catches it:

![Validation reporting a duplicate IP](docs/images/validation.png)

If nothing is wrong, you'll see *"No issues found."* Run it before every
export.

### The plan's subnets

**Plan → Subnets…** lists the plan's address space: one row per subnet,
written as a network and prefix (`10.0.1.0/24`) with an optional name.

- **Add subnet** adds a row.
- **Remove selected** deletes the selected rows.
- **OK** applies the whole table as one edit, which **Ctrl+Z** undoes.
- **Empty rows are dropped.** A name with no network is refused, so
  clearing a network never deletes a subnet unseen.
- **A network needs its prefix and clear host bits.** `10.0.2.0` alone
  (which would be a single address) and `10.0.1.1/24` are both refused,
  and the dialog stays open, naming the row. A netmask such as
  `10.0.2.0/255.255.255.0` is accepted, and stored as `10.0.2.0/24`.

Validate then flags any two subnets that overlap, such as
`10.0.0.0/16` and `10.0.1.0/24`. Subnets imported with a `.netplan`
file show up here too.

---

## 13. Saving, opening and sharing

![The File menu](docs/images/file-menu.png)

| Command | What it does |
|---|---|
| **New plan** (`Ctrl+N`) | Starts an empty, untitled plan. |
| **Rename plan…** | Sets the plan's name, which is also the export title. |
| **Save** (`Ctrl+S`) | Saves to your local plan database (`~/.local/share/netplanner/plans.db`). |
| **Open saved plan…** (`Ctrl+O`) | Lists the plans saved in your local plan database, the most recently saved first, each with the date and time it was last saved in your local time, and opens the one you pick, replacing the current plan. A plan last saved by a version from before save times were recorded shows no time and is listed last, by name, until you save it again. An older version saving to the same database leaves the time it last showed in place. Plans that share a name also show their id; hover over a row for the full name and save time. With nothing saved yet, it says so. A saved plan that can't be read says why and leaves the current plan as it was. |
| **Open project…** | Opens a `.netplan` file, replacing the current plan. If the file is a plan already saved in your plan database, NetPlanner asks first: **Yes** replaces the saved plan with the file, **No** imports it as a separate copy, **Cancel** leaves everything as it was. When the file is the plan you have open, the question says so: answering **Save** to the unsaved-changes question just before puts your edits in the saved plan, and **Yes** would then replace them with the file. If some of the file's device or link ids are already used by a different saved plan, those are given new ids as the plan is stored, and NetPlanner says so. |
| **Open Recent** | The last five projects you opened, most recent first. Files that have since been moved or deleted drop off the list; click one that went while the menu was open and it drops off too, with a note in the status bar. A file that is still there but won't open (corrupt, unreadable, or not a plan) says why, and offers to remove it from the list. |
| **Export project…** | Writes the plan to a portable `.netplan` (JSON) file, and names it in the status bar when done. |
| **Quit** (`Ctrl+Q`) | Closes the window. |

**Unsaved changes.** If the plan has changes you haven't saved, *New
plan*, *Open saved plan…*, *Open project…*, *Open Recent* and closing
the window ask first:
**Save** saves them and goes on, **Discard** goes on without them, and
**Cancel** leaves everything as it was. Undoing back to the last save
counts as saved. Logging out of the desktop or shutting down asks the
same question when your desktop lets apps ask; **Cancel** then asks the
desktop to stop the logout, though a forced shutdown may go ahead
anyway. When it doesn't let apps ask, NetPlanner saves the plan rather
than lose the changes; so it does when the desktop saves its session
without ending it. Desktops without a session manager, which includes
many Wayland ones, don't tell apps about a logout at all. Pressing OK in a dialog without changing anything, or
pressing and releasing a resize handle in place, is no change: it adds
no undo step and doesn't count as unsaved.

A `.netplan` file contains **everything**: devices, ports, cables,
sites, text boxes, underlays and attached configs.
Its format is described by a JSON Schema,
[`netplanner/schemas/netplan-v1.schema.json`](netplanner/schemas/netplan-v1.schema.json),
if you want another tool to read or write plans.

When it opens a `.netplan` file, NetPlanner also accepts a UTF-8 byte
order mark at the start, which some Windows editors add, and a whole
number written with a decimal point (`10.0` for VLAN 10), which some
tools write; it saves it back as `10`. It refuses a file in which one
JSON object repeats a key, because another program could read it
differently, and the error names the key. Every string in the file must
be valid Unicode text, and a whole number may have at most 4300 digits.

A file written by a newer version of NetPlanner, in a format version
this one doesn't read, is refused: the message names both format
versions and asks you to update NetPlanner; from **Open Recent** it
stays in the list, since it will open after the update. A cable that points at a
device the file doesn't have is refused too, naming the cable and the
missing device ids.

> **Sharing configs safely.** If any device carries an attached config,
> **Export project…** warns you first and names those devices. Exported
> files contain configs **verbatim**, including any enable secrets, SNMP
> community strings or pre-shared keys. *Cancel* is the default answer.
> Only send the file somewhere you would send the configs themselves.

---

## 14. Exporting PDF and PNG diagrams

**File → Export PDF…** and **File → Export PNG…** produce a diagram that
matches the canvas: the same cards, colours, line styles, fan-out, port
labels, status stripes, sites, text boxes and underlay. The plan name
appears as the title, and the page grows to include every annotation. Here
is the sample plan exported to PNG:

![The sample plan exported to PNG](docs/images/export-png.png)

Three tips:

- **Export a filtered view.** Tick VLANs in the VLANs dock first, and the
  export shows exactly that highlight.
- **Exports always use full cards.** Cards show IPs, MACs and VLANs even
  if you've unticked *View → Show device details* on screen.
- **A very large plan exports to a smaller PNG.** Past about 8 million
  output pixels (roughly 2800 × 2800), the PNG is drawn at a smaller
  scale, text included, so it fits in memory. The log file says by how
  much.

If an export fails (a full disk, say), any file already at that path is
left as it was: the PDF or PNG is written to a temporary file beside it
and only moved into place once complete. An underlay picture that can't
be drawn stops the export and is named: delete it from the canvas (and
import the picture again if you still need it), then export.

---

## 15. Reference: menus, mouse and keyboard

### Menus

**File**: New plan · Rename plan… · Save · Open saved plan… ·
Open project… · Open Recent ·
Export project… · Import underlay (PDF or image)… · Export PDF… ·
Export PNG… · Quit

**Edit**: Undo · Redo · Delete selected

<img src="docs/images/edit-menu.png" alt="The Edit menu" width="320">

**View**: Show device details · Zoom In · Zoom Out · Reset Zoom · Theme ▸ ·
Panels ▸ (Palette, Properties, VLANs) · Full Screen

**View** and **Plan**:

<img src="docs/images/view-menu.png" alt="The View menu" width="320"> <img src="docs/images/plan-menu.png" alt="The Plan menu" width="320">

### Mouse

| Gesture | On | Result |
|---|---|---|
| Click | Palette tool, then canvas | Place a device, template model, site or text box (the tool stays armed) |
| Click, click | Connection tool, then two devices | Pick a free port on each and create a cable |
| Double-click | Empty canvas (Select mode) | New generic device, after asking for a name (one no other device has) |
| Double-click | Device | Rename |
| Double-click | Cable | Edit link |
| Double-click | Site / text box | Edit site / text |
| Right-click | Device | Rename… · Edit properties… · Delete device |
| Right-click | Cable | Edit link… · Delete link |
| Right-click | Site | Edit site… · Delete site |
| Right-click | Text box | Edit text… · Delete text box |
| Right-click | Underlay | Lock/Unlock · Underlay opacity… · Delete underlay |
| Drag | Device, text box, site body, unlocked underlay | Move |
| Drag | Site or unlocked underlay bottom-right corner | Resize |
| Drag | Empty canvas | Rubber-band select |

### Keyboard

| Key | Action |
|---|---|
| `Esc` | Return to Select / Move (also cancels a half-made cable) |
| `Delete` / `Backspace` | Delete the selection |
| `Ctrl+Z` / `Ctrl+Shift+Z` | Undo / Redo |
| `Ctrl+N` | New plan |
| `Ctrl+S` | Save |
| `Ctrl+O` | Open saved plan |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+0` | Zoom in / out / reset |
| `F11` | Full screen on / off |
| `Ctrl+Q` | Quit |

---

## 16. Troubleshooting

**"could not load the Qt platform plugin" at launch.**
The `libxcb-*` libraries are missing. Install the packages listed under
*Setup* in [README.md](README.md).

**I can't click a device that sits over a floor plan.**
Clicks pass through *locked* underlays. If the underlay is unlocked, it
catches clicks. Right-click it and lock it, or use **Plan → Lock all
underlays**.

**The port picker says "No free interfaces".**
Every port on that device already has a cable. Delete a cable, or add a
port in **Edit properties… → Interfaces → Add interface**.

**A link's speed didn't change when I upgraded a port.**
That link keeps its own bandwidth: *Track interface speeds* was unticked
when it was last edited. Double-click the link and tick it again.

**"Add component" / "Add module" says the device isn't a catalog model.**
Hardware and modules come from the template catalog. Use **Edit properties…
→ General → Apply template…** to match the device to a catalog model first.

**"NetPlanner couldn't make these files private" at startup.**
NetPlanner sets its data folder, plan database and log so that only
your account can read them. Your plans hold the device configs
you attach, which can include passwords and keys. The dialog lists the
files where that didn't work, so other users on this computer may be
able to read them. This usually means the folder is on a drive without
file permissions, such as a FAT-formatted USB stick or some network
drives. NetPlanner keeps working, and the notice shows once per start.
To fix it, keep the data folder on a drive with file permissions. The
data folder lives under `$XDG_DATA_HOME/netplanner`
(`~/.local/share/netplanner` when it isn't set), so set `XDG_DATA_HOME`
to a folder on such a drive before starting NetPlanner. The log lives in
its `logs` folder unless `NETPLANNER_LOG_DIR` names another; set that to
a folder on such a drive too if you use it. NetPlanner also narrows the
settings file each time it saves a preference; a failure there is
usually only logged. That file lives in your config folder
(`~/.config/NetPlanner` on Linux), which `XDG_DATA_HOME` doesn't move;
`XDG_CONFIG_HOME` does.

**"Preferences not saved".**
NetPlanner couldn't write its settings file, so a theme or recent-files
change will be gone the next time it starts. It says so once per run,
naming the file; later failures are only logged. Check that the folder
holding the file exists and that you can write to it, and that the disk
isn't full. A settings file with lines NetPlanner can't read isn't a
failure: those lines are dropped when it saves, and the log says so.

**Something went wrong and an error dialog appeared.**
NetPlanner keeps running after a failed menu action, and after an
unexpected error anywhere else in the window. The dialog names what
failed (*Export PDF failed:*), then gives the reason. A message
NetPlanner wrote for you is shown as written. An error it didn't foresee
is named by its type, followed by a note that what you were doing may
not have finished: check the plan before you save it. If such an error
happens while NetPlanner is starting or closing, the note says it has to
close instead.

The dialog then names the log file, which holds the full details.
Include that file when reporting an issue. If the log file couldn't be
opened, the dialog says so instead, and the details went only to the
terminal NetPlanner was started from, if there was one.

Closing the window when the plan can't be saved keeps it open and says
why, so you can fix the cause (free some space, say) and close again.

For a failed database operation, the message names the operation, the
plan, the database file and a one-line reason, and the log records the
same reason, where the operation failed and the code it ran through. For
a plan that can't be read back, the message names the field at fault
and quotes at most a short piece of the stored value. The log records
the same short reason and where reading the plan failed. In both cases
the log may quote a short, escaped fragment of the stored text, never
the stored value in full.

The same goes for a PNG or PDF export that fails while drawing, and for
a config whose interfaces can't be synced: the log records a short
reason and where it failed, not the full error text, which could quote
a label or a line of the config. The export's message gives the same
short reason; the sync's message says only that nothing was changed.
An export stopped by an underlay picture that can't be decoded, or one
larger than an import could have made, says so rather than blaming the
file being written.

Names you give things (devices, sites, links, underlays, text boxes,
config files) are quoted the same way wherever they appear in the log,
an undo step, a validation message, a question or a window title: on
one line, and cut in the middle when long, so the start and the end
both show and two long names that differ only at the end still read
differently. Characters that would break up a line, or move, hide or
join text without showing, are shown as escapes such as `\n` for a
line break or `\x1b` for the escape character: control characters,
line and paragraph separators, invisible format characters (the bidi
controls, zero-width spaces, the byte order mark, the soft hyphen),
and private-use or unassigned code points. So do characters that draw
as blank though they are letters (a Hangul filler, blank Braille),
variation selectors other than an emoji's, and an accent that would
draw over the text beside it: one that starts a name, follows a slash,
a quote or an escape, or is the fifth piled on one letter. Everything
else, accents after a letter, emoji, the zero-width joiners in emoji
and Persian names and every kind of space, shows as it is. The Open
Recent and Open saved plan menus show names and paths the same way,
with the whole of a shortened one in its tooltip; entries that would
still read alike are told apart by their id or a number. Where a name is quoted with these
escapes, a quote in it shows as `\'` and a backslash as `\\`, so the
name can't seem to end early. A name that came from an imported file
can't fill the screen or break up a log line.
Ids, which an imported plan can set to anything, are quoted the same way.
A file you pick (a config, a project, an underlay, an export) is named
the same way: a path up to 200 characters shows whole, a longer one is
cut in the middle. A file that can't be read or written is explained by
the system's reason, such as "Permission denied".

---

*The screenshots are generated headlessly from the real application with a
sample plan. To refresh them after UI changes, render them into a scratch
folder and copy them into `docs/images` only if the run exits 0 (it names
any shot it didn't write):*

```bash
QT_QPA_PLATFORM=offscreen uv run python docs/make_screenshots.py /tmp/shots \
  && cp /tmp/shots/*.png docs/images/
```

*Name shots after the folder to render only those (`menus` stands for the
four menu-bar shots).*
