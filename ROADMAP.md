# NetPlanner Roadmap

This is where NetPlanner is going and in what order. There are six
phases, and each one builds on the one before:

| Phase | Theme | In one sentence |
|---|---|---|
| **1** | [Solid foundation](#phase-1--solid-foundation) | Make the current program work correctly, and record exactly how it behaves so a rewrite can be checked against it. |
| **2** | [Go rewrite & database](#phase-2--go-rewrite--database) | Rebuild NetPlanner in Go on a real database that holds both plans and an equipment catalog users can add to. |
| **3** | [GUI rehaul](#phase-3--gui-rehaul) | Make the user interface cleaner: less clutter, consistent controls and wording, and the common tasks in fewer steps. |
| **4** | [Comprehensive vendor catalog](#phase-4--comprehensive-vendor-catalog) | Cover as many kinds of equipment, makes and models as possible: networking, radios, IoT, access control, security, fire, servers and more. |
| **5** | [Virtualization & compute](#phase-5--virtualization--compute) | Show the VMs, containers, clusters and virtual networks inside servers, and keep their configurations. |
| **6** | [Agentic AI assistant](#phase-6--agentic-ai-assistant) | An AI assistant built into the app that reads and understands plans, edits them, answers questions, and pulls or pushes configurations on real networks. |

### Why the Go rewrite is Phase 2

The rewrite comes **after** the foundation and **before** everything
that grows the program:

- **Phase 1 first.** A rewrite needs a fixed target. Phase 1 makes the
  Python app correct and turns its behaviour into a test corpus, the
  *conformance corpus*. The Go app must pass that corpus before it
  replaces the Python one.
- **Then Go, before anything grows.** Phases 4–6 add thousands of
  catalog entries, a virtualization model, live-network code and an AI
  tool layer. Doing any of that in Python first means writing it twice.
- **The database comes with the rewrite.** Phase 4 needs a catalog that
  users can extend without waiting for a release. That is the same
  database work as moving the shipped JSON catalog files and the plans
  onto one versioned schema, so it belongs in Phase 2.
- **Then a cleaner interface, before the big additions.** Phase 2
  rebuilds today's interface feature for feature, so parity can be
  measured. Phase 3 then cleans it up while the feature set is still
  small. Phases 4–6 add a much larger palette, drill-down views and a
  chat panel, and they can be built on the new layout and components
  instead of being reworked later.

Features that would otherwise have been built in Python and then ported
(migrations, encryption, IPv6, copy/paste, packaging, and others) are
scheduled in Phase 2 and built once, in Go. From the start of Phase 2
until the Go app reaches parity, **the Python app gets bug fixes and
data-safety fixes only.**

Phases end on **exit criteria**, not dates. A phase is finished when
every item marked as a criterion is met, released and documented. Work
on a later phase can start early as long as it doesn't depend on
something unfinished. The [Dependencies](#cross-phase-dependencies)
section lists the dependencies that matter.

Progress is tracked on GitHub:

- **Milestones**: one per phase. Issues and PRs are assigned to them.
- **Tracking issues**: one per phase, labelled `roadmap`, with the
  checklist below. They are kept in step with this file.

Suggestions are welcome. Open an issue and say which phase it belongs
to.

---

## Where we are today

To keep the roadmap honest, here is the baseline it starts from:

- **Desktop app**: Python with a PyQt6 GUI. Packet Tracer-style canvas,
  undo and redo for every change, auto-layout (networkx), zoom, light
  and dark themes, and recent files.
- **17 device types**: 9 network types (router, switch, firewall,
  server, access point, dish radio, AP radio, workstation, other) and 8
  security and life-safety types (access control panel, card reader,
  keypad, REX sensor, door contact, camera, intrusion panel, fire alarm
  panel). The types are a hardcoded `DeviceType` enum with built-in
  default interface sets.
- **Equipment templates** (`netplanner/domain/catalog/`): 510 current
  networking and radio models (Cisco 231, MikroTik 135, Ubiquiti 63,
  Meraki 58, Aviat 12, Siklu 11) in one JSON
  file per vendor. Each family records its real port layout as
  transcribed from the vendor datasheet, plus the source and the date
  it was checked.
  End-of-sale models are excluded. Uplink network modules and modular
  chassis with slot kinds are merged (#55–#57). Server hardware
  components (CPUs, memory, drives, NICs, PSUs) are merged (#63).
- **Interfaces**: each has a name, an IPv4 address in CIDR notation, a
  MAC, VLANs in access or trunk mode, a stated maximum rate, the rate it
  negotiates with the far end, and a terminal/port distinction.
- **Links**: five media types, speed taken from the two ports or typed
  in, labels, and parallel links that fan out.
- **Annotations**: sites, text boxes, and floor plans or site maps
  (PDF or image) as underlays.
- **Configs**: files attached to a device and stored in the plan. The
  vendor is detected automatically and the viewer is read-only.
  Interfaces can be synced from a config for **Cisco IOS**, **MikroTik
  RouterOS** and **Ubiquiti/VyOS**.
- **Validation**: duplicate device names, duplicate IPs (loopbacks included,
  [#302](https://github.com/christopherwc/netplanner/pull/302)), unreadable IPs and
  loopbacks, duplicate and unreadable MACs
  ([#311](https://github.com/christopherwc/netplanner/pull/311)),
  overlapping subnets, isolated devices and empty trunks.
- **Persistence and export**: plans in SQLite through SQLAlchemy
  (created with `create_all`, with no migration path), the equipment
  catalog in shipped JSON files that users can't extend, portable
  `.netplan` JSON (`FORMAT_VERSION = 1`), and PDF and PNG exports that
  match the canvas.
- **Engineering**: 1,000+ tests, ruff, blocking mypy, CI on Python
  3.12–3.15, bandit-style security lint (ruff `S`), semgrep and `pip-audit`,
  pinned and hashed dependencies, and a Docker image.

---

## Similar products

Two web surveys on 2026-11-27, a first pass (#121) and a deeper one,
looked for tools that overlap with NetPlanner. Nothing found combines
what it does today. **Phase 6 is no longer unique, though**: there is
now AI that edits a network design (Cisco Network Sketcher), and a
design tool that advertises drift detection and config push (Netforge,
going by its pricing page). The survey, with its sources, is on the
wiki page
[Competitive Landscape](https://github.com/christopherwc/netplanner/wiki/Competitive-Landscape).
Most feature claims are the vendors' own, so recheck them before relying
on them. "NetBox" here is NetBox Labs' network source of truth, not the
LenelS2 access-control product of the same name in §4.2.

### Closest competitors

1. **Netforge.ai** (web; free, $29 per user per month, or custom) is the
   closest overall. It has catalog devices with real ports, an A/Z-end
   cable schedule, a BOM, validation (IP, VLAN, BGP, STP), configs for
   about ten vendors, and a Claude-based design review. Its pricing page
   lists drift detection and config push, but how push works isn't
   documented. Its pages mention no offline mode, no MCP server, no
   MikroTik or VyOS output and no security or fire layer.
2. **Cisco Network Sketcher** (free, Apache-2.0): an L1/L2/L3 design
   tool whose Local MCP edition lets an LLM edit the design, port names
   included. Its offline desktop edition has no AI. No validation,
   drift or push.
3. **NetBox Copilot with NetBox Assurance**: Copilot (GA February 2026)
   can change NetBox records on the paid tiers, and Assurance detects
   drift between NetBox and the live network, as a paid Cloud add-on.
   Server-based, with no design canvas.
4. **Containerlab's GUI (TopoViewer)**: a Linux canvas kept in sync
   with the topology YAML, for emulated labs rather than real hardware.
5. **Axis Site Designer** (free, web; saves work in the browser while
   offline): cameras, audio, access control and radar on floor plans,
   with a BOM. Axis gear only, and no switch ports or VLANs.
6. **Stardraw Design** and **Vectorworks ConnectCAD**: socket-level
   wiring, racks and cable schedules for AV. Windows or Vectorworks
   only, and no access-control terminals.

### Everything else, by kind

| Kind | Examples | What it lacks next to NetPlanner |
|---|---|---|
| Vendor floor-plan and Wi-Fi designers | UniFi Design Center, TP-Link Omada Design Hub, Meraki, Catalyst Center, Mist and Aruba floor maps, Ekahau, Hamina, iBwave | One vendor's gear, or RF only. Controller floor maps place access points only. The desktop Wi-Fi tools are Windows or macOS; the rest are web apps |
| PtP link planners | LINKPlanner (Airspan since September 2026), UISP Design Center, Aviat Design, Siklu WiNDE, Pathloss, SPLAT! | Deep on terrain and link budgets. The vendor tools cover their own radios (except Aviat Design), Pathloss and SPLAT! are generic RF tools, and none models the wired LAN |
| Security and life-safety designers | System Surveyor, D-Tools, IPVM, Hikvision, Dahua and Avigilon tools, Alarm.com, FireCAD, Honeywell CLSS | Device placement, coverage, wiring schematics (Alarm.com) and calculators; no network model behind the devices |
| Fabric intent platforms | Cisco Nexus Hyperfabric, Juniper Apstra, Arista AVD, Nokia EDA | Real ports and cabling plans, but one vendor and data-centre fabrics only |
| Discovery and monitoring maps | Auvik, NetBrain, SolarWinds NTM, Domotz, LibreNMS, Netdisco, PRTG, Zabbix | Draw networks that already exist; no design-first catalog |
| Source of truth, DCIM and cable plant | NetBox, Nautobot, Infrahub, netTerrain, Sunbird dcTrack, Device42, PATCH MANAGER, FNT | Inventory and plant records on a server, not a design canvas |
| Network assurance | IP Fabric, Forward Networks, Batfish | Enterprise-scale checks against snapshots; Batfish has no RouterOS or VyOS support |
| Diagramming and emulators | draw.io, Visio, Lucidchart, Packet Tracer, GNS3, EVE-NG, CML, netlab | Shapes or labs: no catalog of current hardware for planning a real site |

### What still sets NetPlanner apart

- a local plan file and a whole app that works offline, not a web app
  that caches; the survey found no native Linux GUI among the commercial
  design tools
- catalog templates placed straight onto the canvas, each family with
  its datasheet source and check date, and end-of-sale models left out
- one canvas for switches, radios, door hardware and fire panels, with
  real terminals and per-port IP, VLAN and rate
- running-config sync for IOS, RouterOS and VyOS onto the planned ports
- for Phase 6: every AI edit going through the undo stack, and drift
  between the port-level plan and running configs checked offline,
  including for RouterOS and VyOS

### Lessons for the roadmap

None of these is scheduled yet; they are candidates for the items named.

- **§2.3 catalog database:** NetBox's community devicetype-library
  (CC0) could cross-check the vendor JSON. Entries still come from the
  datasheet as §4.1 requires, and its schema hasn't been checked.
- **§6.3 pull and drift:** Oxidized's supported list covers all three of
  NetPlanner's dialects, so reading an Oxidized git repo is a cheap pull
  path. Offline validation of RouterOS and VyOS configs is an open
  niche, since Batfish doesn't cover them.
- **§6.0 and §6.3 push:** Fortinet's approval gates and NetBrain's
  human-in-the-loop modes are reference designs for approval and
  rollback.
- **§6.4 MCP server:** the other network MCP servers expose a live
  network or an inventory; Network Sketcher's is the only other one
  found that works on a design. NetPlanner's tools follow §6.0's
  redaction and §6.4's permission rules, and writes arrive as §6.2
  change sets.
- **§2.2 Go CLI:** export plans to containerlab and netlab YAML, and
  write Markdown docs plus a links CSV the way Arista AVD does.
- **Bulk port-to-port cabling** (connect port 1 to port 1 across two
  devices, and so on): NetBox users ask for it and netTerrain
  advertises it. Not on the roadmap yet; it belongs in the Go app.
- **§4.4 radios:** a free-space link budget and first-Fresnel check for
  each dish radio pair, and KMZ export for terrain checks elsewhere,
  would match most of what the free vendor calculators show.
- **§4.4 bill of materials:** standard in the vendor and security tools.
  A BOM export is also the hand-off to proposal and estimating tools
  such as Jetbuilt and D-Tools.
- **Floor-plan coverage** (Wi-Fi heatmaps, camera field of view): not on
  the roadmap yet. The catalog already has cameras and access points,
  but not the antenna and lens data coverage would need.
- **Offline is a selling point:** cloud tools can go away (Cambium's
  cnHeat users had to export their projects before a cloud cutoff on
  2026-10-01), draw.io leaves AI out of its desktop app, and Unimus
  keeps air-gapped mode for its Enterprise tier.
- **Priority:** Netforge and Network Sketcher are closing in from the
  cloud and design-tool sides, so the parts nobody combines (offline
  plan-level MCP, and plan-versus-running-config drift for RouterOS and
  VyOS) are worth shipping early in Phase 6.

---

## Phase 1 — Solid foundation

**Goal:** everything NetPlanner already claims to do works every time,
with the plans people already have. The way it behaves is written down
as tests and data files that don't depend on Python, so Phase 2 has a
precise target.

### 1.1 Correctness & reliability

- [x] End-to-end audit of every feature in the README. Each one needs a
      test that drives it the way a user would, through the controller,
      not only unit tests of its helpers.
      ([PR #113](https://github.com/christopherwc/netplanner/pull/113))
- [x] Round-trip guarantee: *create → save to SQLite → export `.netplan`
      → import → export PDF/PNG* gives an identical plan, for a large
      generated corpus of plans (property-based tests with Hypothesis).
      ([PR #120](https://github.com/christopherwc/netplanner/pull/120))

- [x] Undo/redo invariants. Any sequence of commands, undone completely,
      returns the plan to its starting state (fuzzed command sequences).
      ([PR #147](https://github.com/christopherwc/netplanner/pull/147))
- [x] Clear error reporting. Every failure path explains what happened
      and nothing fails silently (builds on `netplanner/errors.py` and
      `log.py`; the audit is #202).
      ([#284](https://github.com/christopherwc/netplanner/pull/284), [#292](https://github.com/christopherwc/netplanner/pull/292), [#293](https://github.com/christopherwc/netplanner/pull/293), [#295](https://github.com/christopherwc/netplanner/pull/295), [#297](https://github.com/christopherwc/netplanner/pull/297), [#298](https://github.com/christopherwc/netplanner/pull/298), [#306](https://github.com/christopherwc/netplanner/pull/306))
- [x] Regression guard for the PyQt6 GC/segfault class of bugs (#23):
      a stress test that repeatedly builds and tears down the window in
      CI.
      ([PR #149](https://github.com/christopherwc/netplanner/pull/149))
- [ ] Triage every open bug. Each one is either fixed or recorded in
      the corpus as a known difference that Phase 2 must not reproduce.

### 1.2 Behaviour specification & conformance corpus *(the Phase 2 target)*

- [x] **Published `.netplan` JSON Schema** for `FORMAT_VERSION` 1, with
      stable IDs, so other tools (the Go app, the Phase 6 agent) can
      read and write plans: `netplanner/schemas/netplan-v1.schema.json`, checked
      against the loader by the tests
      ([#245](https://github.com/christopherwc/netplanner/pull/245))
- [x] **Published catalog schema** for the equipment template files
      (families, models, port groups, roles, modules, slots, source and
      checked date): `netplanner/schemas/catalog-v1.schema.json`, with
      `catalog-parts-v1` and `catalog-optics-v1` for `parts.json` and
      `optics.json`, checked against the catalog loader by the tests
      ([#287](https://github.com/christopherwc/netplanner/pull/287))
- [x] **Conformance corpus**: a directory of language-neutral fixtures
      (input `.netplan` files and the expected result for each).
      Coverage:
  - validation issues
  - negotiated link speeds
  - config-sync results per vendor (with anonymized configs)
  - VLAN legends
  - golden PNG/PDF exports, with an image-diff tolerance

  All five are in, under `tests/conformance/`, whose README specifies
  the files: validation issues, negotiated link speeds and VLAN legends
  ([#314](https://github.com/christopherwc/netplanner/pull/314)),
  config sync for each vendor format, with synthetic configs
  ([#317](https://github.com/christopherwc/netplanner/pull/317)), and
  golden PNG and PDF exports. The PNGs are compared pixel by pixel with
  a measured tolerance, the PDFs by their pages' drawing operators ([#324](https://github.com/christopherwc/netplanner/pull/324)).
- [x] A fixture per `.netplan` version and a sample `plans.db` from each
      on-disk format the code has written (there are no tagged releases),
      kept in the test suite forever: `tests/fixtures/history/`, with a
      file for each shape the `.netplan` format has had, a database from
      before and after `plans.saved_at`, and a digest manifest the tests
      check ([#327](https://github.com/christopherwc/netplanner/pull/327))
- [ ] Fuzz the `.netplan` and config parsers in CI. Crashing inputs join
      the corpus.
- [x] A written behaviour reference for the rules that tests can't make
      obvious: speed negotiation, terminal vs port, positional site
      membership, config-sync name matching.
      ([PR #150](https://github.com/christopherwc/netplanner/pull/150))

### Phase 1 exit criteria

1. Every README feature has a user-level test, and the round-trip and
   undo-invariant suites pass.
2. Every open bug is fixed or recorded as a known difference.
3. The `.netplan` and catalog schemas are published, and the
   conformance corpus covers validation, speed negotiation, config
   sync and exports.
4. Parser fuzzing runs in CI.

---

## Phase 2 — Go rewrite & database

**Goal:** NetPlanner is a Go application that ships as a single
self-contained binary. Plans and the equipment catalog live in one
properly versioned database. Users can add their own equipment to that
catalog, and edit and share it, without waiting for a release. Every
plan made with the Python app opens in the Go app unchanged.

### 2.1 Technology decisions (timeboxed spikes first)

Each choice below is made by a short spike measured against the stated
criteria. The spike's result is recorded as an architecture decision
record (ADR) in `docs/adr/`.

- [ ] **GUI toolkit.** Candidates: Fyne, Gio, Wails (Go backend with a
      web-rendered frontend), and Qt bindings for Go. Criteria:
  - a canvas that stays smooth at 5,000 devices
  - drawing that can be shared with PDF/PNG export, so screen and
    export keep matching
  - native file dialogs and theming
  - Wayland and X11 support
  - Linux packaging (AppImage, Flatpak)
  - accessibility support
  - room for the Phase 6 chat panel
- [ ] **SQLite driver.** A pure-Go driver (no cgo, simpler
      cross-compiling and packaging) against a cgo driver (speed,
      maturity).
- [ ] **Migrations.** A Go migration tool (e.g. goose, golang-migrate,
      Atlas), with migrations embedded in the binary.
- [ ] **PDF/PNG export and PDF underlay import.** A PDF writer for
      export, and a PDF rasterizer for underlays. Check licences: some
      PDF renderers are AGPL.
- [ ] **Graph layout.** Spring, circular and Kamada-Kawai layouts to
      replace networkx (e.g. built on gonum/graph).
- [ ] **OS keyring** access for the encryption key (§2.6).

### 2.2 Architecture

- [ ] Keep today's five layers as Go packages with the same strictly
      downward dependencies:
  - `internal/domain`: no GUI or database imports
  - `internal/app`: controller, undo/redo commands, validation
  - `internal/export`
  - `internal/store`
  - `internal/gui`
- [ ] A **headless CLI** (`netplanner validate | export | import |
      catalog …`) on the same `app` layer, for CI, scripting, the
      conformance runner and Phase 6.
- [ ] Repository layout: Go module at the repo root, with the Python
      app moved to `legacy/` until it is retired.

### 2.3 Database: plans and a user-extensible catalog

The new home for everything that is a JSON file or an
`SQLAlchemy create_all` table today.

- [ ] **One versioned schema** (SQLite, embedded migrations) holding
      plans, devices, interfaces, links, VLANs, subnets, sites,
      annotations, attached configs and the equipment catalog. Every
      schema change ships with an up-migration and a test that runs it
      against the Phase 1 sample databases.
- [ ] **Device categories as data.** The hardcoded `DeviceType` enum
      becomes a categories table holding each category's glyph, color,
      name prefix, default interfaces and terminals, and palette group.
      New categories need no code change (the foundation for Phase 4).
- [ ] **Extensible attributes.** Typed, validated, category-specific
      properties on devices, interfaces and links, for the Phase 4
      catalog and the Phase 5 compute objects.
- [ ] **Layered catalog**:
  - *System* layer: the shipped catalog, seeded from the existing JSON
    files and read-only, so updates can replace it safely.
  - *Organization* layer: imported catalog packs shared across a team.
  - *User* layer: the user's own additions and overrides.

  Every entry keeps its provenance: source URL, date checked, and who
  added it.
- [ ] **Catalog editor in the app**: add, edit, clone and delete models,
      families, modules and categories. Validation keeps port groups,
      slot kinds and roles consistent. Clone a shipped model as the
      starting point for a variant.
- [ ] **Catalog import/export** as versioned catalog packs (the Phase 1
      catalog schema), so users can share equipment definitions and
      contribute them back upstream.
- [ ] **`.netplan` stays the interchange format.** The Go app imports
      `FORMAT_VERSION` 1 and writes version 2 (adding whatever the new
      schema needs). A file from a newer build is refused with a clear
      message, never half-loaded.
- [ ] **Python data migration.** On first start the Go app finds an
      existing `~/.local/share/netplanner/plans.db` and imports it after
      making a backup. There is also a CLI command for doing this
      deliberately.
- [ ] *Stretch:* an optional **shared server database** (e.g.
      PostgreSQL) so a team can work from one catalog and one set of
      plans. This changes the threat model: it adds network access,
      accounts and permissions. It needs its own security review and
      a SECURITY.md update before it ships.

### 2.4 Feature parity

- [ ] Every feature in the README is reimplemented: canvas, palette,
      templates and modules, interfaces, links, sites, underlays, text
      boxes, VLAN dock and highlighting, configs and config sync,
      validation, auto-layout, zoom, themes, recent files, undo/redo,
      PDF/PNG export.
- [ ] The **conformance corpus from Phase 1 runs against the Go app in
      CI**, and it is the definition of "done" for parity.
- [ ] Config parsers ported (Cisco IOS, MikroTik, Ubiquiti/VyOS), with
      the Phase 1 fuzz corpus as regression input.

### 2.5 New core features (built once, in Go)

- [ ] **IPv6** on interfaces, loopbacks and subnets, with validation
      (duplicates, overlaps, link-local) and display.
- [ ] Multiple IPs per interface (secondary addresses, IPv4 and IPv6
      together).
- [ ] **Copy / paste / duplicate** of devices and groups, including
      links between them, with automatic renaming.
- [ ] **Search / find**: jump to a device, IP, MAC, VLAN or config text.
- [ ] Multi-select editing (set status, VLAN or site on many devices at
      once).
- [ ] **Autosave** and **crash recovery** offering to restore unsaved
      work on the next launch.
- [ ] A subnet / IPAM view: subnets, utilization, and the next free
      address.
- [ ] Better validation: IP outside its subnet, gateway not in subnet,
      VLAN mismatch across a link (access ↔ trunk, native VLAN mismatch),
      and a link speed that the ports can't negotiate.
- [x] Duplicate device names: refused on rename and on a new device, and
      reported by Validate ([#208](https://github.com/christopherwc/netplanner/pull/208)).
- [ ] Bulk import and export of devices and interfaces as CSV.
- [ ] Printing and multi-page or tiled PDF for large diagrams.
- [ ] Layers / visibility toggles: physical, security, annotations.

### 2.6 Security *(prerequisite for Phase 6)*

These address the **Known gaps** in [SECURITY.md](SECURITY.md), and
carry its threat model over to the new codebase.

- [ ] **Encrypt attached configs at rest**. Use a key held in the OS
      keyring (Secret Service / KWallet), or a passphrase, so the
      database stops being a plaintext credential store.
- [ ] **Redaction**: detect secrets in configs (enable secrets, SNMP
      communities, PSKs, RADIUS/TACACS keys, type-7 passwords). Offer
      *export with secrets redacted* as the default for `.netplan`
      sharing.
- [ ] **Signed `.netplan` files and catalog packs** (optional): sign on
      export and verify on import, so a recipient can tell who produced
      a file and that it hasn't been altered.
- [ ] Bounded parsing of every external input (`.netplan`, catalog
      packs, configs, underlays), plus Go native fuzzing in CI.

### 2.7 Performance & UX

- [ ] Benchmarks in CI for 1,000- and 5,000-device plans: load, render,
      pan and zoom, validate, export. Phase 4 will make plans much
      larger.
- [ ] Canvas level of detail. Collapse cards to glyphs automatically
      when zoomed out, and cull off-screen items.
- [ ] Keyboard-first workflows and a shortcut reference.
- [ ] Accessibility pass: contrast in both themes, screen-reader
      labels, focus order.

### 2.8 Engineering, packaging & distribution

- [ ] CI parity with the Python pipeline:
  - `go vet` and a linter (e.g. golangci-lint)
  - tests with the race detector
  - `govulncheck`
  - a Go security linter (`gosec`, through golangci-lint). CodeQL needs a
    public repository or a Code Security license.
  - pinned `go.sum` and pinned actions
  - Dependabot for Go modules
- [ ] Release artifacts for **AppImage**, **Flatpak** (Flathub),
      **.deb / .rpm** and the AUR, built and smoke-tested by
      `release.yml`. Signed, with checksums and an SBOM.
- [ ] Docker image rebuilt on the Go binary, keeping today's Wayland
      and X11 services.
- [ ] User guide (separate from the README): tutorials, an FAQ, and a
      sample plan library.

### 2.9 Cut-over

- [ ] Beta releases of the Go app run side by side with the Python
      app, using its own database and importing the Python one.
- [ ] Once the exit criteria are met, the Go app becomes the default
      release. The Python app gets one final release that points users
      to it, and then moves to `legacy/` as read-only history.

### Phase 2 exit criteria

1. The Go app passes the entire Phase 1 conformance corpus, golden
   exports included.
2. It opens every `.netplan` v1 fixture, and imports a Python-era
   `plans.db` from every release without loss.
3. Plans and the catalog live in one migrated database. Users can add,
   edit, import and export their own equipment and categories in the
   app.
4. IPv6, copy/paste, search and autosave have shipped.
5. Attached configs are encrypted at rest, and `.netplan` export
   redacts secrets by default.
6. A 1,000-device plan loads, renders and validates within published
   performance budgets.
7. CI and supply-chain checks are at parity, and at least one
   installable package format (AppImage or Flatpak) is published per
   release.

---

## Phase 3 — GUI rehaul

**Goal:** a cleaner user interface. Phase 2 rebuilds today's interface
feature for feature so the Go app can be checked against the Python
one. This phase then cleans it up: less clutter, controls and wording
that work the same way everywhere, and the common tasks in fewer steps.
Nothing NetPlanner can do is removed, only made easier to find and use.

*Depends on Phase 2 (the GUI toolkit chosen in 2.1 and feature parity
from 2.4).*

### 3.1 Audit & design direction

- [ ] **Interface inventory** of the parity app: every window, dock,
      toolbar, menu, context menu and dialog. Record duplicated
      controls, inconsistent labels, dead ends and settings buried in
      dialogs.
- [ ] **Baseline task measurements**: steps and time for a fixed set of
      common tasks (add and cable a device, apply a template, set VLANs
      on many ports, attach and sync a config, fix a validation issue,
      export). These are the numbers the rehaul has to beat.
- [ ] Short usability sessions with a few real users on those tasks.
- [ ] Written **design principles** and before/after mockups for the
      main window and the busiest dialogs, recorded as an ADR in
      `docs/adr/`.

### 3.2 Design system

- [ ] **Design tokens** for spacing, type scale, color, borders and
      elevation, defined once for both themes and used everywhere.
- [ ] **One icon set** with consistent size and stroke, covering
      toolbar actions and device categories.
- [ ] A **shared component library** (buttons, fields, lists, tables,
      property rows, empty states, inline messages) that every window
      and dialog is built from. New UI uses the library and does not add
      one-off widgets.
- [ ] Refreshed **device cards and glyphs** with a consistent visual
      language across all categories (network, security, life safety),
      readable at every zoom level.

### 3.3 Layout & navigation

- [ ] A decluttered main window: fewer toolbars, panels that collapse
      and dock, and a saved window layout.
- [ ] Menus regrouped by task and renamed in plain language. Context
      menus show only the actions that apply to the selection.
- [ ] A **command palette** that searches every action and shows its
      shortcut.
- [ ] A status bar for zoom level, selection count and a live
      validation summary.

### 3.4 Editing & dialogs

- [ ] A docked **inspector** for device, interface, link and site
      properties instead of modal dialogs wherever possible, so editing
      doesn't hide the canvas.
- [ ] A cleaner interface table: inline editing, chosen columns, and
      bulk actions on selected rows.
- [ ] Advanced fields hidden behind a disclosure until they're needed.
- [ ] Validation problems shown inline next to the field or item they
      concern, worded the same way throughout.

### 3.5 Canvas clarity

- [ ] Cleaner link drawing and labels: less overlap, clearer parallel
      links, and labels that move out of each other's way.
- [ ] Distinct hover, selection and highlight states, and a VLAN
      highlight legend that is easy to read in both themes.
- [ ] Consistent styling for sites, text boxes and underlays.
- [ ] PDF/PNG exports follow the new style, so the canvas and exports
      still match. The golden exports in the conformance corpus are
      regenerated in one reviewed change, not drifted into.

### 3.6 Onboarding & help

- [ ] First-run empty state with a sample plan and the three or four
      actions a new user needs.
- [ ] Tooltips on every control, and the shortcut reference from 2.7
      updated to match.
- [ ] User guide screenshots and tutorials updated for the new
      interface.

### 3.7 Quality gates

- [ ] **Visual regression tests** in CI: screenshots of key windows and
      dialogs in both themes, compared on every change.
- [ ] The 2.7 accessibility pass repeated on the new interface, with no
      regressions.
- [ ] The conformance corpus still passes (apart from the reviewed
      golden-export update) and the 2.7 performance budgets still hold.

### Phase 3 exit criteria

1. Every window, dialog and panel is built from the design system
   components and tokens, in both themes.
2. Each baseline task from §3.1 takes fewer steps than it did in the
   parity app.
3. Every feature that existed at the end of Phase 2 can still be
   reached, and the conformance corpus passes.
4. Visual regression tests run in CI, and the accessibility pass shows
   no regressions.
5. The user guide and its screenshots match the new interface.

---

## Phase 4 — Comprehensive vendor catalog

**Goal:** if it has a port, a terminal or a radio and it lives in a
building or on a tower, NetPlanner can represent it accurately. That
means its real make and model, real port layout, and real config
format.

*Depends on Phase 2.3 (categories as data, the layered catalog and its
editor).*

"Vendor support" covers three separate things, and they are tracked
separately:

| Layer | What it is | Today |
|---|---|---|
| **A. Device categories** | *Kinds* of equipment: router, PDU, smoke detector… | 17 types (data-driven after Phase 2) |
| **B. Model library** | Specific make + model with its real port template, modules, form factor, power draw, and so on | 510 Cisco, Meraki, MikroTik, Ubiquiti, Siklu and Aviat templates with datasheet-sourced ports, modules and chassis; server components for Dell, HPE, Lenovo, Supermicro and IEIT (#63) |
| **C. Config support** | Detecting, viewing, syntax-highlighting and parsing a vendor's config files | Cisco IOS, MikroTik, Ubiquiti/VyOS |

### 4.1 Catalog content & workflow

- [x] **Model library foundation**
      ([PR #54](https://github.com/christopherwc/netplanner/pull/54)):
      added one JSON template file per vendor (390 Cisco, Meraki and
      MikroTik models at merge). Each records port groups with roles
      (data/management/console) and vendor-native port names. Every
      family also records its datasheet source and check date.
- [x] **Template picker**
      ([PR #54](https://github.com/christopherwc/netplanner/pull/54)):
      added *Palette → From template…*, a searchable Manufacturer ›
      Family › Model picker that shows each model's port count and
      spec. *Apply template…* gives an existing device a model and keeps
      its cables and IP/VLAN settings on same-named ports.
- [x] **End-of-sale cleanup and gaps**
      ([PR #55](https://github.com/christopherwc/netplanner/pull/55)):
      removed the ISR 1100/1101/1109/1111 models that are past their
      last order date. Added their replacements and other missing current
      models (C1121/C1121X, Catalyst 9200 modular-uplink, Catalyst 9100
      and industrial APs, Meraki MG41/MG52). Filled in console and
      management ports from the hardware installation guides.
- [x] **Uplink network modules**
      ([PR #56](https://github.com/christopherwc/netplanner/pull/56)):
      added *Edit properties → Interfaces → Add module…*. It lists a
      device's free slots and the modules that fit its model, then adds
      the module's ports with slot-correct names, such as C9300-NM-8X →
      `TenGigabitEthernet1/1/1…8`.
- [x] **Modular chassis and slot kinds**
      ([PR #57](https://github.com/christopherwc/netplanner/pull/57)):
      slots now have kinds (supervisor, line card, NIM, PIM, module), so
      *Add module…* offers only modules that fit a free slot of the
      right kind. Added Secure Firewall network modules, Catalyst
      8200/8300 NIMs and cellular PIMs, and the Catalyst
      9404R/9407R/9410R and 9606R chassis with their slot maps.
- [x] **Server hardware components and the top enterprise server
      vendors**
      ([PR #63](https://github.com/christopherwc/netplanner/pull/63)):
      added CPUs, memory, drives, controllers, NICs, GPUs and PSUs as
      device components. Added a Hardware tab that counts parts against
      chassis capacity (sockets, DIMM slots, drive bays, PCIe/OCP slots).
      Added server templates for Dell, HPE, Lenovo, Supermicro and
      IEIT.
- [x] **Server compatibility warnings and more server models**
      ([PR #67](https://github.com/christopherwc/netplanner/pull/67)):
      added server compatibility checks to *Plan → Validate*, using
      only data the catalog states. They flag CPU TDP over the cooling
      limit, mixed parts, uneven memory channels, DIMMs with no CPU, and
      2DPC slowdown. Server templates grew from 23 to 73 (13 families),
      including AMD EPYC 9005 systems.
- [x] **Blade/modular enclosures and tower servers**
      ([PR #69](https://github.com/christopherwc/netplanner/pull/69)):
      added an enclosure device type with named bays. Compute nodes are
      ordinary servers seated in a bay through *Add node…*, and
      interconnect modules use *Add module…*. Covers HPE Synergy, Dell
      MX7000, Lenovo D3, Supermicro SuperBlade and IEIT i24G7, plus
      tower servers.
- [x] **Lenovo server drives by part number**
      ([PR #102](https://github.com/christopherwc/netplanner/pull/102)):
      Lenovo servers list their drives by part number from each
      server's Lenovo Press product guide. Cards name a drive by type,
      and *Plan → Validate* flags a drive that fits no bay.
- [x] **HPE server drives by part number**
      ([PR #104](https://github.com/christopherwc/netplanner/pull/104)):
      the six HPE server families list their drives by part number
      from each server's QuickSpecs.
- [x] **Ubiquiti UniFi, EdgeRouter and Protect**
      ([PR #70](https://github.com/christopherwc/netplanner/pull/70)):
      added 23 Ubiquiti models (UniFi gateways, switches and APs,
      EdgeRouters, Protect cameras) from techspecs.ui.com. EdgeRouter
      ports use EdgeOS names (`eth0`…), so *Configs → Sync* matches
      them.
- [x] **Fixed-wireless radios**
      ([PR #71](https://github.com/christopherwc/netplanner/pull/71)):
      added radio templates for Ubiquiti (airMAX, LTU, airFiber, Wave),
      Siklu (EtherHaul, MultiHaul), Aviat (WTM, CTR, Pasolink) and
      MikroTik 60 GHz. Every radio has an air side and a rated wired
      side, which a new test enforces.
- [ ] Extend template fields to terminals (OSDP, SLC, NAC, dry
      contacts), PoE budget, rack units, power draw and weight, so
      non-network categories and the §4.4 checks can use them.
- [ ] Keep the sourcing rule for every new vendor: **transcribed from
      the vendor's datasheet, cited and dated in the entry**, never
      guessed. Add a periodic re-check for models that reach end of
      sale.
- [ ] Changing a device's model offers to remap its interfaces, keeping
      IPs, VLANs and links on ports that still exist.
- [ ] Scale the palette and picker for a 2,000+ model catalog: filter
      by category, favorites and recently used, and collapsible groups.
- [ ] Contribution workflow: users export entries from their user layer
      (Phase 2.3) as a catalog pack and submit them upstream. A
      validation command and CI checks enforce the schema, and a
      `catalog` label marks model requests.

### 4.2 Device categories & target vendors

Vendors are listed as **targets**. Each one is checked off once it has
model-library entries, and config support where that applies. Cisco,
Meraki, MikroTik, Ubiquiti, Siklu and Aviat already have templates.
Cisco, MikroTik and Ubiquiti (EdgeOS/VyOS, IP addressing only) also
have config sync.

#### Networking — routing, switching, security
- **Categories:** router, L2/L3 switch, firewall/NGFW, load balancer,
  WAN optimizer / SD-WAN edge, wireless LAN controller, access point,
  modem/ONT/CPE, media converter, patch panel, fiber enclosure.
- **Vendors:** Cisco (IOS, IOS-XE, IOS-XR, NX-OS, ASA, Meraki), Juniper
  (Junos, Mist), Arista (EOS), HPE Aruba (AOS-CX, AOS-S, Instant), Fortinet
  (FortiOS), Palo Alto Networks (PAN-OS), Check Point, Sophos,
  SonicWall, WatchGuard, MikroTik (RouterOS / SwOS), Ubiquiti (UniFi,
  EdgeOS), VyOS, pfSense / OPNsense, Netgear, TP-Link (Omada), Dell
  (OS10), Extreme Networks, Nokia (SR OS), Huawei (VRP), Ruckus
  (Commscope), Cambium (cnMatrix), Allied Telesis, Zyxel, F5, Citrix
  NetScaler, Cumulus / SONiC.

#### Radios & wireless transport
- **Categories:** PtP and PtMP radios (licensed and unlicensed),
  sector/base station, CPE/subscriber module, microwave backhaul,
  60 GHz / mmWave, private LTE/5G (CBRS) core and radios, LoRaWAN
  gateway, two-way / land-mobile radio (LMR) repeaters, consoles and
  gateways (P25, DMR, TETRA), cellular routers/gateways, satellite
  terminals.
- **Vendors:** Ubiquiti (airMAX, airFiber, UISP), Cambium Networks
  (ePMP, PMP, PTP, cnWave), Mimosa, Siklu, Ceragon, Aviat, SAF
  Tehnika, Radwin, Siae Microelettronica, Baicells, Nokia, Ericsson,
  Motorola Solutions (ASTRO, MOTOTRBO), L3Harris, Kenwood, Icom, Cradlepoint
  (Ericsson), Sierra Wireless / Semtech, Peplink, Digi, Teltonika,
  Starlink, Kerlink, MultiTech.

#### IoT, building automation & OT
- **Categories:** BMS/BAS controllers, HVAC controllers, lighting
  control, energy meters, environmental sensors, IoT gateways, PLCs,
  RTUs, HMIs, industrial switches, protocol gateways, smart-building
  hubs.
- **Protocols/terminals to model:** BACnet/IP and BACnet MS/TP, Modbus
  TCP/RTU, KNX, DALI, LonWorks, Zigbee, Z-Wave, Thread/Matter, M-Bus,
  4–20 mA and 0–10 V analog I/O, dry contacts, RS-485.
- **Vendors:** Johnson Controls (Metasys), Honeywell (Niagara/WEBs),
  Siemens (Desigo, SIMATIC), Schneider Electric (EcoStruxure,
  Modicon), Tridium Niagara, Distech Controls, Automated Logic, Trane,
  Carrier, Lutron, Crestron, Rockwell / Allen-Bradley, ABB, Phoenix
  Contact, Moxa, Red Lion, Advantech, Hirschmann (Belden), Siemens
  RUGGEDCOM.

#### Access control
- **Categories:** controllers/panels, door/reader interface modules,
  readers (prox, smart card, mobile, biometric), keypads, REX devices,
  door contacts, electric strikes / maglocks, power supplies,
  intercoms, turnstiles, elevator control interfaces, ACS servers.
- **Terminals to model:** OSDP (RS-485), Wiegand, supervised inputs
  (end-of-line resistor configurations), relay outputs, lock power.
- **Vendors:** HID Global (VertX, Aero, Signo, iCLASS), Mercury
  Security, LenelS2 (OnGuard, NetBox), Software House (C•CURE /
  iSTAR), Genetec (Synergis), Gallagher, Honeywell (Pro-Watch),
  Brivo, Verkada, Openpath / Avigilon Alta, AMAG, Paxton, Keri,
  Axis (A1001/A1601), Allegion (Schlage), ASSA ABLOY, dormakaba,
  2N, Aiphone.

#### Video surveillance & intrusion
- **Categories:** IP cameras (fixed, PTZ, multisensor, thermal),
  encoders, NVR/DVR, VMS servers, video walls; intrusion panels,
  keypads, zone expanders, motion/glass-break/shock sensors,
  sirens/strobes, communicators.
- **Vendors (video):** Axis, Hanwha Vision, Bosch, Avigilon (Motorola),
  Hikvision, Dahua, Uniview, i-PRO (Panasonic), Vivotek, Mobotix,
  Verkada, Milestone, Genetec (Security Center), Exacq, Eagle Eye
  Networks, Ubiquiti (UniFi Protect).
- **Vendors (intrusion):** DSC (Johnson Controls), Bosch (B/G series),
  Honeywell / Resideo (Vista, ProSeries), DMP, Napco, Qolsys, Ajax
  Systems, Texecom, Inner Range, Paradox, Alarm.com and Resideo
  communicators.
- **Notes:** mark NDAA / FCC-covered-equipment status where relevant,
  since many customers must flag or exclude certain vendors.

#### Fire alarm & life safety
- **Categories:** fire alarm control panels (addressable and
  conventional), annunciators, SLC devices (smoke, heat, multi-criteria
  detectors, pull stations, modules), NAC devices (horns, strobes,
  speakers), NAC extenders / power boosters, mass notification /
  emergency voice evacuation, aspirating smoke detection, emergency
  responder radio (BDA/DAS), elevator recall and HVAC shutdown
  interfaces.
- **Terminals to model:** SLC loops (Class A/B), NACs, auxiliary
  relays, supervised inputs, network/peer cards, dialer/communicator
  outputs.
- **Vendors:** Notifier, Honeywell (Silent Knight, Fire-Lite, Gamewell-FCI),
  Edwards (EST), Simplex (Johnson Controls), Siemens (Cerberus PRO,
  Desigo Fire), Bosch, Mircom, Potter, Kidde, Hochiki, System Sensor,
  Xtralis (VESDA), Apollo.

#### Servers, storage & data center
- **Categories:** rack and tower servers, blade chassis, hyperconverged
  nodes, storage arrays / NAS / SAN switches, tape libraries, out-of-band
  management (iDRAC, iLO, XClarity, IPMI/BMC), KVM, console servers.
- **Vendors:** Dell (PowerEdge, PowerStore), HPE (ProLiant, Synergy,
  Nimble/Alletra), Lenovo (ThinkSystem), Supermicro, Cisco UCS, Nutanix,
  NetApp, Pure Storage, Synology, QNAP, TrueNAS (iXsystems), Brocade
  (Broadcom), Opengear, Lantronix, Raritan, Avocent (Vertiv).

#### Power & environment *(appropriate extras)*
- **Categories:** UPS, PDU (basic, metered, switched), ATS, generators
  and their controllers, environmental monitors, rack cooling.
- **Vendors:** APC / Schneider Electric, Eaton, Vertiv (Liebert,
  Geist), CyberPower, Tripp Lite, Raritan, ServerTech, AKCP, Generac.

#### Voice, AV & endpoints *(appropriate extras)*
- **Categories:** IP-PBX / call manager, SIP trunks and gateways, IP
  phones, paging systems, conference room systems, digital signage,
  AV-over-IP encoders/decoders, printers, POS terminals, workstations,
  thin clients, mobile devices.
- **Vendors:** Cisco (CUCM, Webex), Avaya, Mitel, Poly (HP), Yealink,
  Grandstream, 3CX, FreePBX / Sangoma, Algo, Crestron, Extron, AMX,
  Q-SYS (QSC), Biamp, Zoom Rooms hardware.

#### Cloud & WAN *(appropriate extras)*
- **Categories:** ISP / carrier handoff, MPLS / Metro-E circuit, SASE /
  SSE edge, cloud VPC/VNet, cloud gateway (VPN gateway,
  Transit Gateway, ExpressRoute / Direct Connect), internet.
- **Providers:** AWS, Azure, Google Cloud, Oracle Cloud, Cloudflare,
  Zscaler, Netskope.

### 4.3 Config support (Layer C)

Delivered in tiers, so a vendor can be useful before it is complete:

| Tier | Meaning |
|---|---|
| **Detect** | Format recognised automatically on import |
| **View** | Vendor-aware syntax highlighting in the viewer |
| **Sync** | Interfaces, IPs and VLANs parsed into the plan (like today's Cisco/MikroTik sync) |
| **Model** | Wider parse: hostname, routing (static/OSPF/BGP neighbors), LAG/port-channels, LLDP/CDP neighbors to draw links automatically, ACL/zone summary |

- [ ] A pluggable parser interface in Go, one package per vendor and OS,
      with a shared conformance test suite of anonymized sample
      configs.
- [ ] Reuse existing community parsing work before writing new parsers
      from scratch. For example, the ntc-templates TextFSM templates
      through a Go TextFSM implementation, and Batfish as an optional
      external cross-check.
- [ ] Priority order for **Sync**: Cisco IOS-XE / NX-OS, Juniper Junos,
      Arista EOS, FortiOS, PAN-OS, Aruba AOS-CX, OPNsense/pfSense
      (XML), Ubiquiti UniFi (JSON), MikroTik VLAN completeness,
      Cambium/Ubiquiti radio configs.
- [ ] Non-network systems (ACS, VMS, fire panels) are mostly exports
      from vendor software, not CLI configs. Support importing **device
      and point lists** (CSV/XML exports from e.g. C•CURE, Genetec,
      Notifier VeriFire, Milestone) to populate devices and terminals.
- [ ] **Discovery imports**: LLDP/CDP neighbor tables, ARP/MAC tables,
      and NetBox / Nautobot / LibreNMS exports, used to generate or
      verify a plan.

### 4.4 Category-aware validation

- [ ] Security/life-safety rules: reader not wired to a panel, door with
      a reader but no contact/REX, SLC loop device count over the
      panel's limit, NAC circuit without a power source.
- [ ] Power and PoE budgets: PoE draw per switch against the model's
      budget, UPS/PDU load.
- [ ] Wireless: frequency/channel overlap between radios at the same
      site, PtP link pairs with mismatched bands.
- [ ] Rack elevation view (uses model rack units), plus bill of
      materials / equipment list export (CSV/XLSX/PDF).

### Phase 4 exit criteria

1. Every category group in §4.2 has catalog entries covering its most
   widely deployed vendors (top 5 per group at minimum), each with a
   cited port template.
2. At least 10 network operating systems reach **Sync** tier, and the
   top 3 reach **Model** tier, including automatic link drawing from
   LLDP/CDP.
3. Device/point-list import works for at least one major ACS, VMS and
   fire alarm platform.
4. User-contributed catalog packs can be validated and merged upstream
   through a documented workflow.

---

## Phase 5 — Virtualization & compute

**Goal:** a server is no longer a box with ports. NetPlanner can show
what runs inside it (hypervisors, clusters, VMs, containers) and how
traffic moves through the virtual network, and it stores those
configurations just as it stores device configs today.

*Depends on Phase 2.3 (database migrations, extensible attributes).
Benefits from Phase 4's server model library.*

### 5.1 Compute data model

A containment hierarchy, each level a first-class entity with its own
properties, interfaces and attached configs:

```
Site
 └─ Cluster (Proxmox, vSphere, Hyper-V failover, Nutanix, Kubernetes…)
     └─ Host (physical server, from the Phase 4 catalog)
         ├─ Physical NICs ─── bonds / LAGs ─── uplinks to physical switches
         ├─ Virtual switches / bridges / port groups
         ├─ Virtual machines
         │   └─ vNICs → port group / bridge (VLAN tag, MAC)
         │   └─ Guest: OS, installed services, nested containers
         └─ Container runtimes (Docker, Podman, containerd, LXC)
             └─ Containers / pods
                 └─ Container interfaces → container networks / CNI
```

- [ ] Entities: `Cluster`, `Hypervisor` (host role), `VirtualMachine`,
      `Container` / `Pod`, `VirtualNIC`, `VirtualSwitch` / `Bridge`,
      `PortGroup`, `VirtualNetwork` (overlay or container network),
      `Volume` / datastore (optional).
- [ ] Properties: vCPU, memory, disks/datastore, OS, image/template,
      power state, host affinity / HA placement, tags, owner, plus the
      existing Active/Planned/Broken status.
- [ ] VMs and containers take part in IP/MAC/VLAN validation exactly
      like physical devices (duplicate IP across a physical device and a
      VM is still a duplicate).
- [ ] Database migration for existing plans: current servers become
      hosts with no guests, with no change to how they display.

### 5.2 Virtual networking

- [ ] Linux bridges, VLAN-aware bridges, Open vSwitch, VMware vSwitch /
      distributed switch (port groups, VLAN/trunk/PVLAN), Hyper-V
      virtual switches (external/internal/private), SR-IOV virtual
      functions, macvlan/ipvlan.
- [ ] Bonding / LAG on the host side, mapped to port-channels on the
      physical switch, with validation that both ends agree.
- [ ] Overlays: VXLAN (VNIs, VTEPs), EVPN, Geneve, NSX segments, SDN
      zones (Proxmox SDN), WireGuard/IPsec tunnels between hosts.
- [ ] Container networking: Docker bridge / host / overlay / macvlan
      networks and published ports. Kubernetes: CNI (Calico, Cilium,
      Flannel), pod/service CIDRs, Services, Ingress, NetworkPolicies
      as a summary.
- [ ] End-to-end path tracing: from a container through its VM, the
      host bridge, the bond and the physical switch to the router,
      highlighting every VLAN tag change along the way.
- [ ] Cross-layer validation: VM VLAN not allowed on the host uplink's
      trunk, port group VLAN not on the physical switch port, MTU
      mismatch across an overlay, duplicate MACs across vNICs.

### 5.3 Configuration storage & import

- [ ] Attach and version configurations at every level, reusing the
      existing attached-config mechanism (encrypted per Phase 2.6).
- [ ] Recognised formats, detected automatically with **View** and
      **Sync** tiers as in Phase 4:
  - Proxmox VE: `/etc/pve/qemu-server/*.conf`, `lxc/*.conf`,
    `/etc/network/interfaces`, SDN config.
  - libvirt / KVM: domain XML, network XML.
  - VMware vSphere: VM `.vmx`, exported inventory (PowerCLI / govc JSON).
  - Hyper-V: VM configuration exports, PowerShell inventory output.
  - Nutanix AHV: Prism API exports.
  - Docker / Podman: `docker inspect` output, Compose files.
  - Kubernetes: manifests / Helm-rendered YAML, `kubectl get -o yaml`
    exports.
  - Linux hosts: netplan YAML, NetworkManager keyfiles, systemd-networkd,
    `ip -j addr/link` output.
- [ ] **Inventory import**: build the VM/container tree from an export
      or API snapshot (Proxmox API, vCenter, Hyper-V, Docker, k8s),
      offline first. Live connection is Phase 6.
- [ ] Config history: keep previous versions of an attached config and
      diff between them.

### 5.4 Visualization

- [ ] **Drill-down**: double-click a host or cluster to open its inner
      view (VMs, vSwitches, containers). The outer view keeps a compact
      card with guest counts.
- [ ] Expand/collapse inline, with an optional "show virtual layer"
      toggle on the main canvas.
- [ ] A cluster drawn as a group box spanning its hosts (like Sites,
      but logical), with shared virtual networks drawn once.
- [ ] Exports include a page per expanded host/cluster.

### Phase 5 exit criteria

1. VMs, containers, virtual switches and overlays are first-class,
   validated, and saved/loaded/exported losslessly.
2. Proxmox, libvirt, VMware, Docker/Compose and Kubernetes
   configurations can be attached, viewed, and synced into the model.
3. A full inventory can be imported from at least Proxmox and one other
   platform.
4. Path tracing works from container to physical uplink, and
   cross-layer VLAN/MTU validation is in place.

---

## Phase 6 — Agentic AI assistant

**Goal:** an assistant inside NetPlanner, like the ones in Notion or
Slack, that understands the plan in front of you. It answers questions
about it, makes edits when asked, explains problems, and (with explicit
permission) pulls and pushes configurations on the real network the
plan describes.

### 6.0 Security model first

NetPlanner is a single-user desktop app with **no network listener and
no credentials of its own** ([SECURITY.md](SECURITY.md)). Talking to
live devices and to an AI provider **reverses that threat model**. This
phase does not ship any live-network write capability until all of the
following exist:

- [ ] **Credential vault**: device credentials stored in the OS keyring
      or an external vault (e.g. HashiCorp Vault, 1Password CLI), never
      in the plan or in prompts.
- [ ] **Read-only by default**. Pushing changes is a separate, explicit
      permission per plan and per device.
- [ ] **Diff → dry-run → human approval → apply → verify**. Every push
      shows the exact config diff, is validated (and simulated where
      the platform supports it, e.g. commit-check or candidate config),
      and needs a click from a person. The agent can never approve its
      own change.
- [ ] **Rollback**: automatic snapshot before apply, commit-confirmed
      and rollback where the platform supports it.
- [ ] **Audit log**: every agent action, tool call, pull and push is
      recorded with who approved it.
- [ ] **Redaction before AI**: secrets in configs are masked before
      any content leaves the machine, using the Phase 2.6 redaction
      engine.
- [ ] **Prompt-injection defence**: plan notes, configs, device
      banners and command output are *untrusted data*. They can never
      grant the agent new permissions or trigger actions on their own.
- [ ] **Data residency choice**: a cloud model provider, a self-hosted
      or local model, or AI disabled entirely. Users are told plainly
      what leaves the machine.

### 6.1 Plan understanding (read)

- [ ] A structured, documented representation of the plan for the
      model: devices, interfaces, links, VLANs, subnets, sites,
      compute hierarchy and validation results (built on the Phase 1.2
      JSON schema and the Phase 2 database).
- [ ] Chat panel docked in the main window, aware of the current
      selection ("what is this connected to?").
- [ ] Questions it should answer well: *"What's the path from the
      lobby camera to the NVR?"*, *"Which doors are on panel acp2?"*,
      *"Which VLANs reach the third floor?"*, *"What breaks if sw3
      fails?"*, *"Summarize the changes since last week."*
- [ ] Explain validation results in plain language and propose fixes.
- [ ] Understand underlays and annotations (floor plans, notes) as
      context for "where is…" questions.
- [ ] Generate documentation: as-built reports, IP/VLAN tables, door
      schedules, change summaries.
- [ ] Catalog help: draft a new catalog entry from a datasheet the user
      provides. The draft goes into the user layer for review, with
      its source cited.

### 6.2 Plan editing (write to the plan)

- [ ] Agent edits go through the **existing controller and undo
      commands**, so every change is undoable, validated, and
      attributable. The agent can't bypass the model.
- [ ] Changes appear as a **proposed change set** (highlighted on the
      canvas) that the user accepts or rejects, in whole or in part.
- [ ] Natural-language building: *"Add a 48-port PoE switch in IDF-2,
      uplink it to core over fiber, and put ports 1–24 on VLAN 30."*
      *"Wire four doors to acp1 with readers, REX and contacts."*
- [ ] Bulk operations: renumber a subnet, re-VLAN a floor, replace a
      model across the plan.

### 6.3 Live network integration (pull / push)

- [ ] **Pull**: fetch running configs and operational state (interfaces,
      LLDP/CDP neighbors, ARP/MAC tables, VM inventory) and compare it
      with the plan. Drift is shown on the canvas.
- [ ] **Push**: render intended configuration from the plan (templates
      per vendor), diff it against the device, and apply it through the
      approval workflow in §6.0.
- [ ] Transports to support, with Go libraries to evaluate for each:
  - SSH CLI (e.g. scrapligo)
  - NETCONF and RESTCONF (Go NETCONF clients)
  - gNMI/OpenConfig (the openconfig gnmi packages)
  - vendor REST APIs (Meraki, UniFi, FortiOS, PAN-OS, Mist)
  - hypervisor APIs (Proxmox, vCenter via govmomi, Hyper-V)
  - the Kubernetes API (client-go)
  - SNMP, for read-only discovery
- [ ] Security, life-safety and BMS systems are **read-only**: import
      and compare only. NetPlanner will not push to fire alarm or
      access control systems. Changes there carry life-safety and code
      implications and belong in the vendor's certified tooling.
- [ ] Scheduled drift checks and notifications (opt-in).

### 6.4 Agent architecture

- [ ] A **tool layer** that is the only way the agent touches anything:
      `read_plan`, `query`, `validate`, `propose_change`,
      `pull_config`, `diff_config`, `request_push`, and so on. Each tool
      declares whether it reads or writes and what permission it needs.
      Built on the Phase 2 headless `app` layer and CLI.
- [ ] An **MCP server** (e.g. on the official MCP Go SDK) exposing the
      same tools, so external AI clients and IDE agents can work with
      NetPlanner plans under the same permission rules.
- [ ] Provider abstraction: support at least one hosted LLM API and one
      local/self-hosted option. No provider-specific logic in the
      domain layer.
- [ ] Evaluation suite: a set of plans and questions with expected
      answers and expected change sets, run in CI against recorded
      responses, so regressions in agent quality are caught.
- [ ] Cost and usage controls: token/usage display, per-plan limits,
      caching of plan context.

### Phase 6 exit criteria

1. Every security item in §6.0 is implemented and documented in
   SECURITY.md, with a revised threat model.
2. The assistant answers the §6.1 question set correctly on the
   evaluation plans.
3. Agent edits are proposed, reviewable, undoable, and pass validation.
4. Pull and drift detection work for at least 5 network platforms and
   one hypervisor. Push with diff, approval and rollback works for at
   least 3.
5. The MCP server is published and documented.

---

## Cross-phase dependencies

```
Phase 1.2 schemas & conformance corpus ────────────▶ Phase 2 (definition of parity)
Phase 2.3 database, categories-as-data, catalog ───┬──▶ Phase 4 catalog expansion
                                                   └──▶ Phase 5 compute model
Phase 2.2 headless app layer & CLI ────────────────────▶ Phase 6 tool layer / MCP
Phase 2.1 GUI toolkit & 2.4 feature parity ────────────▶ Phase 3 (the interface being rehauled)
Phase 3 design system & layout ────────────────────────▶ Phase 4–6 new UI (picker, drill-down, chat)
Phase 2.6 encryption & redaction ──────────────────────▶ Phase 6 (AI + live push)
Phase 2.7 large-plan performance ──────────────────────▶ Phase 4 & 5 (bigger plans)
Phase 4 parsers (Sync / Model tiers) ──────────────────▶ Phase 6 pull & drift
Phase 4 server models ─────────────────────────────────▶ Phase 5 hosts
Phase 5 hypervisor/k8s formats ────────────────────────▶ Phase 6 compute pull/push
```

## Principles that hold across all phases

- **The plan documents reality.** Nothing overwrites measured or
  imported data without the user's say-so (as with today's read-only
  config viewer and hand-typed link speeds).
- **Everything is undoable.** Every feature, including AI edits, works
  through the command/undo system.
- **Old plans keep opening.** Every format or schema change, including
  the move from Python to Go, ships with a migration and a fixture
  test.
- **One behaviour, written down.** The conformance corpus defines what
  NetPlanner does, independent of the language it is written in.
- **Offline first.** Every feature that doesn't intrinsically need a
  network works without one. AI and live integration are opt-in.
- **Canvas and exports match.** Anything drawn on screen renders the
  same in PDF and PNG.
- **Secure by default.** Read-only first, secrets redacted, untrusted
  input treated as untrusted.
