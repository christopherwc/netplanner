# NetPlanner Roadmap

This is where NetPlanner is going and in what order. There are four
phases, and each one builds on the one before:

| Phase | Theme | In one sentence |
|---|---|---|
| **1** | [Solid foundation](#phase-1--solid-foundation) | Make the current program reliable, complete and safe enough to build on. |
| **2** | [Comprehensive vendor catalog](#phase-2--comprehensive-vendor-catalog) | Cover as many kinds of equipment, makes and models as possible: networking, radios, IoT, access control, security, fire, servers and more. |
| **3** | [Virtualization & compute](#phase-3--virtualization--compute) | Show the VMs, containers, clusters and virtual networks inside servers, and keep their configurations. |
| **4** | [Agentic AI assistant](#phase-4--agentic-ai-assistant) | An AI assistant built into the app that reads and understands plans, edits them, answers questions, and pulls or pushes configurations on real networks. |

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

- **Desktop app**: PyQt6 GUI with a Packet Tracer-style canvas, undo and
  redo for every change, auto-layout, zoom, light and dark themes, and
  recent files.
- **17 device types**: 9 network types (router, switch, firewall,
  server, access point, dish radio, AP radio, workstation, other) and 8
  security and life-safety types (access control panel, card reader,
  keypad, REX sensor, door contact, camera, intrusion panel, fire alarm
  panel). The types are a hardcoded `DeviceType` enum with built-in
  default interface sets.
- **Equipment templates** (`netplanner/domain/catalog/`): 390 current
  models (Cisco 205, Meraki 52, MikroTik 133). Each has its real port
  layout transcribed from the vendor datasheet, with the source and the
  date it was checked. End-of-sale models are excluded. Work in
  progress: model gaps (#55), uplink network modules (#56), modular
  chassis with slot kinds (#57: Catalyst 9400/9600, firewall and router
  modules), and
  server hardware components (CPUs, memory, drives, NICs, PSUs; seeded
  with the Lenovo SR630 V4).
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
- **Validation**: duplicate IPs, duplicate MACs, overlapping subnets,
  isolated devices and empty trunks.
- **Persistence and export**: SQLite (created with `create_all`, with
  no migration path), portable `.netplan` JSON (`FORMAT_VERSION = 1`),
  and PDF and PNG exports that match the canvas.
- **Engineering**: 1,000+ tests, ruff, blocking mypy, CI on Python
  3.12–3.15, CodeQL, pinned and hashed dependencies, and a Docker image.

---

## Phase 1 — Solid foundation

**Goal:** everything NetPlanner already claims to do works every time,
on every supported platform, with the plans people already have. The
data model, file format and security posture must also be ready for
Phases 2–4 to build on.

### 1.1 Correctness & reliability

- [ ] End-to-end audit of every feature in the README. Each one needs a
      test that drives it the way a user would, through the controller,
      not only unit tests of its helpers.
- [ ] Round-trip guarantee: *create → save to SQLite → export `.netplan`
      → import → export PDF/PNG* gives an identical plan, for a large
      generated corpus of plans (property-based tests with Hypothesis).
- [ ] Undo/redo invariants. Any sequence of commands, undone completely,
      returns the plan to its starting state (fuzzed command sequences).
- [ ] Crash safety: **autosave** and **crash recovery** offering to
      restore unsaved work on the next launch.
- [ ] Clear error reporting. Every failure path explains what happened
      and nothing fails silently (builds on `netplanner/errors.py` and
      `log.py`).
- [ ] Regression guard for the PyQt6 GC/segfault class of bugs (#23):
      a stress test that repeatedly builds and tears down the window in
      CI.

### 1.2 Data model & file-format readiness *(prerequisite for Phases 2–3)*

- [ ] **Database migrations.** Add versioned schema migrations (e.g.
      Alembic) in place of the bare `create_all`, so a new build never
      strands an existing `plans.db`.
- [ ] **`.netplan` format versioning.** Explicit upgrade steps from
      `FORMAT_VERSION` 1 onward, with a fixture file per version kept in
      the test suite forever. A file from a *newer* build is refused
      with a clear message, never half-loaded.
- [ ] Extensible entity attributes. A typed, validated way to attach
      vendor- and type-specific properties to devices, interfaces and
      links (needed for the Phase 2 catalog and Phase 3 compute
      objects).
- [ ] Stable IDs and a documented JSON schema for `.netplan`, published
      so other tools (and the Phase 4 agent) can read and write plans.

### 1.3 Missing core features

- [ ] **IPv6** on interfaces, loopbacks and subnets, with validation
      (duplicates, overlaps, link-local) and display.
- [ ] Multiple IPs per interface (secondary addresses, IPv4 and IPv6
      together).
- [ ] **Copy / paste / duplicate** of devices and groups, including
      links between them, with automatic renaming.
- [ ] **Search / find**: jump to a device, IP, MAC, VLAN or config text.
- [ ] Multi-select editing (set status, VLAN or site on many devices at
      once).
- [ ] A subnet / IPAM view: subnets, utilization, and the next free
      address.
- [ ] Better validation: IP outside its subnet, gateway not in subnet,
      VLAN mismatch across a link (access ↔ trunk, native VLAN mismatch),
      a link speed that the ports can't negotiate, and duplicate device
      names.
- [ ] Bulk import and export of devices and interfaces as CSV.
- [ ] Printing and multi-page or tiled PDF for large diagrams.

### 1.4 Security hardening *(prerequisite for Phase 4)*

These address the **Known gaps** in [SECURITY.md](SECURITY.md).

- [ ] **Encrypt attached configs at rest**. Use a key held in the OS
      keyring (Secret Service / KWallet), or a passphrase, so
      `plans.db` stops being a plaintext credential store.
- [ ] **Redaction**: detect secrets in configs (enable secrets, SNMP
      communities, PSKs, RADIUS/TACACS keys, type-7 passwords). Offer
      *export with secrets redacted* as the default for `.netplan`
      sharing.
- [ ] **Signed `.netplan` files** (optional): sign on export and verify
      on import, so a recipient can tell who produced a plan and that it
      hasn't been altered.
- [ ] Fuzz the `.netplan` and config parsers in CI.

### 1.5 Performance & UX

- [ ] Benchmarks in CI for 1,000- and 5,000-device plans: load, render,
      pan and zoom, validate, export. Phase 2 will make plans much
      larger.
- [ ] Canvas level of detail. Collapse cards to glyphs automatically
      when zoomed out, and cull off-screen items.
- [ ] Keyboard-first workflows and a shortcut reference.
- [ ] Accessibility pass: contrast in both themes, screen-reader
      labels, focus order.
- [ ] Layers / visibility toggles: physical, security, annotations.

### 1.6 Packaging & distribution

- [ ] Release artifacts for **AppImage**, **Flatpak** (Flathub) and
      **.deb / .rpm**, built and smoke-tested by `release.yml`.
- [ ] Arch Linux (AUR) package.
- [ ] Signed releases with checksums, plus SBOM publication.
- [ ] User guide (separate from the README): tutorials, an FAQ, and a
      sample plan library.

### Phase 1 exit criteria

1. Every README feature has a user-level test, and the round-trip and
   undo-invariant suites pass.
2. A plan saved by any earlier release opens in the current release,
   for both SQLite and `.netplan`, with fixture tests to prove it.
3. IPv6, copy/paste and search have shipped.
4. Attached configs are encrypted at rest, and `.netplan` export
   redacts secrets by default.
5. A 1,000-device plan loads, renders and validates within published
   performance budgets.
6. At least one installable package format (AppImage or Flatpak) is
   published per release.

---

## Phase 2 — Comprehensive vendor catalog

**Goal:** if it has a port, a terminal or a radio and it lives in a
building or on a tower, NetPlanner can represent it accurately. That
means its real make and model, real port layout, and real config
format.

"Vendor support" covers three separate things, and they are tracked
separately:

| Layer | What it is | Today |
|---|---|---|
| **A. Device categories** | *Kinds* of equipment: router, PDU, smoke detector… | 17 types, hardcoded enum |
| **B. Model library** | Specific make + model with its real port template, modules, form factor, power draw, and so on | 390 Cisco, Meraki and MikroTik templates with datasheet-sourced ports; modules, chassis and server components in progress |
| **C. Config support** | Detecting, viewing, syntax-highlighting and parsing a vendor's config files | Cisco IOS, MikroTik, Ubiquiti/VyOS |

### 2.1 Catalog architecture

- [ ] Move device categories out of the `DeviceType` enum into a
      **data-driven catalog** (versioned YAML/JSON shipped with the app
      and validated against a schema). Each category defines its glyph,
      color, name prefix, default interfaces/terminals, and palette
      group.
- [x] **Model library foundation**: per-vendor JSON templates
      (`netplanner/domain/catalog/`) with port groups, roles
      (data/management/console), and the source and check date of each
      family. 390 models from Cisco, Meraki and MikroTik (#54).
- [ ] Land the in-progress template work: end-of-sale cleanup and gaps
      (#55), uplink network modules (#56), modular chassis and slot kinds
      (#57), and server hardware components.
- [ ] Extend template fields to terminals (OSDP, SLC, NAC, dry
      contacts), PoE budget, rack units, power draw and weight, so
      non-network categories and the §2.4 checks can use them.
- [ ] Keep the sourcing rule for every new vendor: **transcribed from
      the vendor's datasheet, cited and dated in the entry**, never
      guessed. Add a periodic re-check for models that reach end of
      sale.
- [ ] Changing a device's model offers to remap its interfaces, keeping
      IPs, VLANs and links on ports that still exist.
- [x] Template picker with model/family/spec search and a manufacturer
      filter.
- [ ] Scale the palette and picker for a 2,000+ model catalog: filter
      by category, favorites and recently used, and collapsible groups.
- [ ] User and organization catalogs: local additions and overrides,
      importable and shareable, so nobody waits on a release for a
      missing model.
- [ ] A contribution workflow: a documented schema, a validation script,
      CI checks, and a `catalog` label for model requests.
- [ ] Migration: existing plans map old enum types onto catalog
      categories without losing anything (uses the Phase 1 migrations).

### 2.2 Device categories & target vendors

Vendors are listed as **targets**. Each one is checked off once it has
model-library entries, and config support where that applies. Cisco,
Meraki and MikroTik already have templates. Cisco and MikroTik also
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

### 2.3 Config support (Layer C)

Delivered in tiers, so a vendor can be useful before it is complete:

| Tier | Meaning |
|---|---|
| **Detect** | Format recognised automatically on import |
| **View** | Vendor-aware syntax highlighting in the viewer |
| **Sync** | Interfaces, IPs and VLANs parsed into the plan (like today's Cisco/MikroTik sync) |
| **Model** | Wider parse: hostname, routing (static/OSPF/BGP neighbors), LAG/port-channels, LLDP/CDP neighbors to draw links automatically, ACL/zone summary |

- [ ] A pluggable parser interface, one module per vendor and OS, with
      a shared conformance test suite of anonymized sample configs.
- [ ] Evaluate reuse of existing open-source parsers (e.g.
      `ciscoconfparse2`, `ttp`, TextFSM / `ntc-templates`, Batfish
      parsing) before writing new ones.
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

### 2.4 Category-aware validation

- [ ] Security/life-safety rules: reader not wired to a panel, door with
      a reader but no contact/REX, SLC loop device count over the
      panel's limit, NAC circuit without a power source.
- [ ] Power and PoE budgets: PoE draw per switch against the model's
      budget, UPS/PDU load.
- [ ] Wireless: frequency/channel overlap between radios at the same
      site, PtP link pairs with mismatched bands.
- [ ] Rack elevation view (uses model rack units), plus bill of
      materials / equipment list export (CSV/XLSX/PDF).

### Phase 2 exit criteria

1. Device categories are fully data-driven. A new category or model
   needs no code change.
2. Every category group in §2.2 has catalog entries covering its most
   widely deployed vendors (top 5 per group at minimum), each with a
   cited port template.
3. At least 10 network operating systems reach **Sync** tier, and the
   top 3 reach **Model** tier, including automatic link drawing from
   LLDP/CDP.
4. Device/point-list import works for at least one major ACS, VMS and
   fire alarm platform.
5. Users can add and share their own models without a release.

---

## Phase 3 — Virtualization & compute

**Goal:** a server is no longer a box with ports. NetPlanner can show
what runs inside it (hypervisors, clusters, VMs, containers) and how
traffic moves through the virtual network, and it stores those
configurations just as it stores device configs today.

*Depends on Phase 1.2 (migrations, extensible attributes). Benefits from
Phase 2's server model library.*

### 3.1 Compute data model

A containment hierarchy, each level a first-class entity with its own
properties, interfaces and attached configs:

```
Site
 └─ Cluster (Proxmox, vSphere, Hyper-V failover, Nutanix, Kubernetes…)
     └─ Host (physical server, from the Phase 2 catalog)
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
- [ ] Migration of existing plans: current servers become hosts with no
      guests, with no change to how they display.

### 3.2 Virtual networking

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

### 3.3 Configuration storage & import

- [ ] Attach and version configurations at every level, reusing the
      existing `ConfigFile` mechanism (encrypted per Phase 1.4).
- [ ] Recognised formats, detected automatically with **View** and
      **Sync** tiers as in Phase 2:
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
      offline first. Live connection is Phase 4.
- [ ] Config history: keep previous versions of an attached config and
      diff between them.

### 3.4 Visualization

- [ ] **Drill-down**: double-click a host or cluster to open its inner
      view (VMs, vSwitches, containers). The outer view keeps a compact
      card with guest counts.
- [ ] Expand/collapse inline, with an optional "show virtual layer"
      toggle on the main canvas.
- [ ] A cluster drawn as a group box spanning its hosts (like Sites,
      but logical), with shared virtual networks drawn once.
- [ ] Exports include a page per expanded host/cluster.

### Phase 3 exit criteria

1. VMs, containers, virtual switches and overlays are first-class,
   validated, and saved/loaded/exported losslessly.
2. Proxmox, libvirt, VMware, Docker/Compose and Kubernetes
   configurations can be attached, viewed, and synced into the model.
3. A full inventory can be imported from at least Proxmox and one other
   platform.
4. Path tracing works from container to physical uplink, and
   cross-layer VLAN/MTU validation is in place.

---

## Phase 4 — Agentic AI assistant

**Goal:** an assistant inside NetPlanner, like the ones in Notion or
Slack, that understands the plan in front of you. It answers questions
about it, makes edits when asked, explains problems, and (with explicit
permission) pulls and pushes configurations on the real network the
plan describes.

### 4.0 Security model first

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
      any content leaves the machine, using the Phase 1.4 redaction
      engine.
- [ ] **Prompt-injection defence**: plan notes, configs, device
      banners and command output are *untrusted data*. They can never
      grant the agent new permissions or trigger actions on their own.
- [ ] **Data residency choice**: a cloud model provider, a self-hosted
      or local model, or AI disabled entirely. Users are told plainly
      what leaves the machine.

### 4.1 Plan understanding (read)

- [ ] A structured, documented representation of the plan for the
      model: devices, interfaces, links, VLANs, subnets, sites,
      compute hierarchy and validation results (built on the Phase 1.2
      JSON schema).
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

### 4.2 Plan editing (write to the plan)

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

### 4.3 Live network integration (pull / push)

- [ ] **Pull**: fetch running configs and operational state (interfaces,
      LLDP/CDP neighbors, ARP/MAC tables, VM inventory) and compare it
      with the plan. Drift is shown on the canvas.
- [ ] **Push**: render intended configuration from the plan (templates
      per vendor), diff it against the device, and apply it through the
      approval workflow in §4.0.
- [ ] Transports and libraries to evaluate: SSH CLI (Netmiko, Scrapli),
      NAPALM, Nornir, NETCONF/RESTCONF (ncclient), gNMI/OpenConfig,
      vendor REST APIs (Meraki, UniFi, FortiOS, PAN-OS, Mist),
      hypervisor APIs (Proxmox, vCenter, Hyper-V), the Kubernetes API,
      and SNMP for read-only discovery.
- [ ] Security, life-safety and BMS systems are **read-only**: import
      and compare only. NetPlanner will not push to fire alarm or
      access control systems. Changes there carry life-safety and code
      implications and belong in the vendor's certified tooling.
- [ ] Scheduled drift checks and notifications (opt-in).

### 4.4 Agent architecture

- [ ] A **tool layer** that is the only way the agent touches anything:
      `read_plan`, `query`, `validate`, `propose_change`,
      `pull_config`, `diff_config`, `request_push`, and so on. Each tool
      declares whether it reads or writes and what permission it needs.
- [ ] An **MCP server** exposing the same tools, so external AI
      clients and IDE agents can work with NetPlanner plans under the
      same permission rules.
- [ ] Provider abstraction: support at least one hosted LLM API and one
      local/self-hosted option. No provider-specific logic in the
      domain layer.
- [ ] Evaluation suite: a set of plans and questions with expected
      answers and expected change sets, run in CI against recorded
      responses, so regressions in agent quality are caught.
- [ ] Cost and usage controls: token/usage display, per-plan limits,
      caching of plan context.

### Phase 4 exit criteria

1. Every security item in §4.0 is implemented and documented in
   SECURITY.md, with a revised threat model.
2. The assistant answers the §4.1 question set correctly on the
   evaluation plans.
3. Agent edits are proposed, reviewable, undoable, and pass validation.
4. Pull and drift detection work for at least 5 network platforms and
   one hypervisor. Push with diff, approval and rollback works for at
   least 3.
5. The MCP server is published and documented.

---

## Cross-phase dependencies

```
Phase 1.2 migrations & extensible attributes ──┬──▶ Phase 2 catalog
                                               └──▶ Phase 3 compute model
Phase 1.4 encryption & redaction ──────────────────▶ Phase 4 (AI + live push)
Phase 1.5 large-plan performance ──────────────────▶ Phase 2 & 3 (bigger plans)
Phase 2 parsers (Sync / Model tiers) ──────────────▶ Phase 4 pull & drift
Phase 2 server models ─────────────────────────────▶ Phase 3 hosts
Phase 3 hypervisor/k8s formats ────────────────────▶ Phase 4 compute pull/push
```

## Principles that hold across all phases

- **The plan documents reality.** Nothing overwrites measured or
  imported data without the user's say-so (as with today's read-only
  config viewer and hand-typed link speeds).
- **Everything is undoable.** Every feature, including AI edits, works
  through the command/undo system.
- **Old plans keep opening.** Every format change ships with a migration
  and a fixture test.
- **Offline first.** Every feature that doesn't intrinsically need a
  network works without one. AI and live integration are opt-in.
- **Canvas and exports match.** Anything drawn on screen renders the
  same in PDF and PNG.
- **Secure by default.** Read-only first, secrets redacted, untrusted
  input treated as untrusted.
