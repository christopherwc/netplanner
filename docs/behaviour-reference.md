# Behaviour reference

This document states four rules of the Python app exactly as the code
implements them today:

1. [Speed negotiation](#1-speed-negotiation)
2. [Terminal vs port](#2-terminal-vs-port)
3. [Positional site membership](#3-positional-site-membership)
4. [Config-sync name matching](#4-config-sync-name-matching)

The tests pin individual cases. This reference gives the whole rule,
including the edge cases a reimplementation could get wrong. It is the
specification the Phase 2 Go rewrite has to match (see
[ROADMAP.md](../ROADMAP.md)). Where the current behaviour looks
unintended, it is still described as it is and listed under
[Known quirks](#5-known-quirks), so that a change to it is a decision
rather than an accident.

Conventions used below:

- Rates are integers in Mbps. `None` means "unknown" and is never the
  same as `0`.
- Coordinates are canvas units held as Python floats (IEEE 754 double).
- String operations are Python's: `str.strip()` and `str.lower()` are
  Unicode-aware, and `str.splitlines()` breaks at every boundary listed
  in `LINE_BREAK` in `netplanner/domain/entities.py`, not only at `\n`.
  `str.lower()` is full Unicode case mapping: `'İ'.lower()` is two code
  points.
- The config parsers' regexes run in Python's Unicode mode, so `\d`,
  `\s`, `\S` and `\w` match non-ASCII characters. Go's RE2 classes are
  ASCII-only.
- Numbers in configs go through Python's `int()`, which accepts
  surrounding whitespace, a sign, `_` between digits and non-ASCII
  decimal digits. So `10 - 12` is a valid VLAN range and `1_0` is
  VLAN 10. Go's `strconv.Atoi` rejects all of these.
- "Link order" is the order `NetworkPlan.links` returns, defined in
  [1.6](#16-link-order).
- Tests are cited as `file::test_name` under `tests/`.

## 1. Speed negotiation

Decides the rate a port offers, the rate a link between two ports runs
at, when a link's stored rate follows its ports, and what the
interfaces editor shows as each port's negotiated rate.

### 1.1 A port's own rate

`Interface.speed_mbps` in `netplanner/domain/entities.py`. Inputs are
the port's `max_speed_mbps` (int or `None`, default `1000`) and the
`rate_mbps` of its fitted `transceiver` (absent or an int).

| `transceiver` | `max_speed_mbps` | `speed_mbps` |
|---|---|---|
| none | any value, including `None` | `max_speed_mbps` |
| fitted | `None` | `transceiver.rate_mbps` |
| fitted | an int | `min(max_speed_mbps, transceiver.rate_mbps)` |

A faster module never raises the port's rate; a slower one caps it.
The `terminal` flag is not consulted (see [2.3](#23-what-the-flag-does-not-change)).

Pinned by `test_interface_speed.py::test_a_port_states_its_own_maximum`,
`test_interface_speed.py::test_a_blank_rate_means_unknown_not_zero`,
`test_optics.py::test_a_slower_module_caps_the_port`,
`test_optics.py::test_a_faster_module_does_not_raise_the_port` and
`test_optics.py::test_a_port_with_no_rate_takes_the_modules`.

### 1.2 The negotiation rule

`negotiate_rates(a_mbps, b_mbps)` in `netplanner/domain/entities.py`:

1. Drop every input that is `None`.
2. If nothing is left, the result is `None`.
3. Otherwise the result is the minimum of what is left.

| a | b | result |
|---|---|---|
| 10000 | 1000 | 1000 |
| 1000 | 1000 | 1000 |
| `None` | 1000 | 1000 (the unknown end is ignored, not treated as 0) |
| `None` | `None` | `None` |
| 0 | 1000 | 0 (`0` is a rate, not "unset") |

`negotiated_speed_mbps(a, b)` applies the same rule to two `Interface`
objects (either may be `None`), using each one's `speed_mbps`. A
missing interface counts as an unknown rate.

Rates of `0` are reachable: the file loader accepts `max_speed_mbps`
and a transceiver's `rate_mbps` from 0 to 1,000,000,000
(`netplanner/persistence/repository.py`).

Pinned by `test_interface_speed.py::test_a_link_runs_at_the_slower_end`
and `test_optics.py::test_a_link_negotiates_over_the_capped_rate`.
No test pins the `0` case.

### 1.3 A link's derived speed

`NetworkPlan.derived_link_speed(link)` in `netplanner/domain/model.py`
(and the identical `AppController.derived_link_speed` in
`netplanner/app/controller.py`, which takes the four ids directly).

Each end is resolved with `NetworkPlan.interface_for(device_id,
interface_id)`:

- If `interface_id` is falsy (`None` or `""`), the end is `None`.
- If the device id isn't in the plan, the end is `None`.
- Otherwise it is the first interface on **that device** whose `id`
  equals `interface_id`, or `None` if there is none. An id that exists
  on another device does not count.

The two ends then go through `negotiated_speed_mbps`. So a link with
no port assignments, or whose ports were removed (dangling ids), takes
the other end's rate, or `None` if both are unresolved.

### 1.4 When a link's stored speed changes

A link stores `bandwidth_mbps` (int or `None`) and `bandwidth_auto`
(bool). The stored figure is what is saved and what the link dialog
shows; the derived speed is only computed at the moments below.

| Event | Effect on `bandwidth_mbps` | Effect on `bandwidth_auto` | Code |
|---|---|---|---|
| Link created through the controller | set to the derived speed | `True` (the `Link` default) | `AppController.add_link` |
| Device properties dialog accepted | every link with `bandwidth_auto` true, anywhere in the plan, is set to its derived speed if that differs | unchanged | `EditDevicePropertiesCommand.execute` calls `NetworkPlan.recompute_auto_link_speeds` |
| That properties edit undone | each link the edit changed gets back the exact figure it had before, not a re-derived one | unchanged | `EditDevicePropertiesCommand.undo` |
| Properties edit on a device that no longer exists | nothing changes | unchanged | `EditDevicePropertiesCommand.execute` |
| Interface list replaced with `edit_interfaces` | **not** recomputed | unchanged | `EditInterfacesCommand` |
| Link dialog accepted | see below | see below | `LinkPropertiesDialog`, `EditLinkCommand` |
| Plan loaded | kept as stored | if the key is absent: `True` when `bandwidth_mbps` is `None`, else `False` | `_link_from_dict` |

`recompute_auto_link_speeds` visits links in link order, skips those
with `bandwidth_auto` false, and returns the ids of the links whose
figure changed, in link order.

The link dialog (`LinkPropertiesDialog` in `netplanner/gui/dialogs.py`)
is opened with the link's current derived speed:

- The "Track interface speeds" box is enabled only when the derived
  speed is not `None`, and starts ticked only when `bandwidth_auto` is
  true **and** the derived speed is not `None`.
- `bandwidth_auto` on OK is whether the box is ticked. So accepting
  the dialog on a link whose derived speed is `None` always stores
  `bandwidth_auto = False`.
- `bandwidth_mbps` on OK is the derived speed when the box is ticked
  and the derived speed is truthy. Otherwise it is the typed figure in
  Mbps, rounded, with `0` stored as `None`.

Pinned by `test_interface_speed.py::test_auto_tracking_links_follow_a_rate_change`,
`test_interface_speed.py::test_a_hand_entered_link_speed_still_wins`,
`test_entities.py::test_auto_speed_survives_undo_of_link_creation`,
`test_entities.py::test_recomputed_speed_undoes_with_the_interface_edit`,
`test_undo_invariants.py::test_undoing_a_properties_edit_restores_link_speeds_exactly`,
`test_undo_invariants.py::test_a_properties_edit_on_a_missing_device_moves_no_link_speed`
and `test_user_flows.py::test_a_port_speed_edit_carries_its_cable_and_undoes_once`.
No test pins the link dialog clearing `bandwidth_auto` when the derived
speed is `None`, or `edit_interfaces` not recomputing.

### 1.5 Peer speeds in the interfaces editor

`NetworkPlan.peer_speeds_for(device)` in `netplanner/domain/model.py`
gives, for each of the device's ports, the rate of the port it faces.
The properties dialog reads it once, when it opens.

1. Start with every port id of the device mapped to `None`.
2. For each link in link order, consider both directions
   (a→b, then b→a). If the near id is one of this device's port ids
   and the far id is not `None`, set the near port's entry to the far
   port's `speed_mbps`, or `None` if the far id resolves to nothing.
3. The far port is found with `NetworkPlan.interface_by_id`, which
   searches **every** device in device order and takes the first port
   with that id. It is not scoped to the link's far device, unlike
   `interface_for` in [1.3](#13-a-links-derived-speed).
4. The link's device ids are not checked; only the interface ids are.

When a port appears on several links, the last one in link order wins.
A link from a port to another port on the same device updates both
entries.

The editor's Negotiated column (`_InterfacesTab._refresh_negotiated`)
then shows, per row:

- `—` for a terminal row.
- Otherwise `negotiate_rates(own, peer)`, where `own` is the row's
  rate and module run through the [1.1](#11-a-ports-own-rate) table,
  and `peer` is the entry from step 2. `None` shows as `—`.
- The figure is shown in the row's own unit, not the most readable
  one.

Pinned by `test_interface_speed.py::test_peer_speeds_for_maps_each_port_to_its_far_end`,
`test_interface_speed.py::test_peer_lookup_ignores_links_to_ports_that_are_gone`,
`test_interface_speed.py::test_the_negotiated_column_is_capped_by_the_far_end`,
`test_interface_speed.py::test_an_unpatched_port_negotiates_to_its_own_rate`
and `test_interface_speed.py::test_a_port_with_no_rate_at_either_end_shows_nothing`.

### 1.6 Link order

`NetworkPlan.links` lists networkx `MultiGraph.edges()`, which is
**not** the order links were added. It walks devices in node order
(insertion order, as restored exactly by undo). For each device it
walks its neighbours in the order each pair was first connected, and
each pair's links in the order they were added. A link is reported
once, from whichever end is visited first.

Example: devices A, B, C added in that order, then links B–C, A–B,
B–C (a second one) and C–A. `links` returns A–B, C–A, B–C, B–C.

## 2. Terminal vs port

Decides whether an interface is a network port or a terminal: field
wiring (a reader bus, a dry contact, an alarm zone) or a serial
console. It is one boolean, `Interface.terminal`, default `False`.

### 2.1 Where the flag is set

| Source | Result | Code |
|---|---|---|
| Default ports for a device type | the security types' reader, input, SLC, NAC, keypad-bus and zone ports are terminals, with `max_speed_mbps = None`; every other default port is not | `netplanner/domain/interfaces.py` |
| Catalog template port with role `console` | terminal, `max_speed_mbps = None`, `cage = None`, no module | `PortSpec.build` in `netplanner/domain/catalog/__init__.py` |
| Interfaces editor, Terminal checkbox | the user can tick or untick any row | `_InterfacesTab` in `netplanner/gui/dialogs.py` |
| Loading a plan whose port has no `terminal` key | `False` | `_interface_from_dict` |

Pinned by `test_security_devices.py::test_panels_have_a_network_uplink_and_field_terminals`,
`test_security_devices.py::test_field_wiring_ports_are_terminals_and_uplinks_are_not`,
`test_templates.py::test_consoles_become_terminals_and_network_ports_keep_their_rate`
and `test_security_devices.py::test_payloads_written_before_terminals_load_as_network_ports`.

### 2.2 What the flag changes

| Where | Network port | Terminal | Code |
|---|---|---|---|
| VLANs it carries | its access VLAN, or its trunk list | none, whatever its fields hold | `interface_vlans` in `netplanner/export/vlans.py` |
| VLAN legend counts | counted | skipped | `plan_vlan_usage` |
| VLAN filter | matches if it carries a filtered VLAN | never matches while a filter is active | `interface_matches_filter` |
| Card block | name and IP, MAC, VLAN lines | the name line only, 14 units tall | `build_card` in `netplanner/export/nodecard.py` |
| Port picker when cabling | `name  (rate)` | `name` only | `PlanScene._pick_interface` in `netplanner/gui/canvas.py` |
| Interfaces editor row | all cells editable | rate, unit, cage, module and VLAN mode disabled; IP, MAC and VLAN cells read `—` | `_set_terminal_cells` |
| Editor result on OK | built from the cells | rebuilt as `Interface(name, max_speed_mbps=None, terminal=True)` keeping only its name and id; any IP, MAC, VLAN, cage or module is discarded | `result_interfaces` |
| Unticking the box | n/a | IP, MAC and VLAN cells reset to `""`, the zero MAC and `1` | `_set_terminal_cells` |
| Template re-apply | a matching old port keeps its id, IP, MAC, VLAN settings, a hand-set cage, and a module the new cage still fits | a matching old terminal keeps only its id | `merge_template_interfaces` |

A device's `on_network` property is `True` when it has no interfaces
at all, or at least one non-terminal interface. When it is `False` (a
card reader, a door contact), its native VLAN is left off the card,
out of the legend, and out of `device_vlans`.

Template re-apply matches an old port to a new one only when their
[match keys](#41-the-match-key) are equal **and** both have the same
`terminal` value. A network port and a terminal of the same name
don't match, and the old one is dropped.

Pinned by `test_security_devices.py::test_vlan_filter_dims_field_wired_devices_and_terminals`,
`test_security_devices.py::test_cards_draw_terminals_as_a_name_line_only`,
`test_coverage_canvas.py::test_port_picker_shows_no_rate_for_terminals`,
`test_coverage_dialogs.py::test_terminal_rows_are_locked_and_keep_their_flag`,
`test_coverage_dialogs.py::test_terminal_checkbox_locks_and_reopens_a_row`,
`test_templates.py::test_merging_keeps_same_named_ports_and_their_cables`
and `test_user_flows.py::test_security_devices_wire_with_serial_terminals`.

### 2.3 What the flag does not change

- **Speed.** Negotiation reads only `speed_mbps`. A terminal normally
  has `max_speed_mbps = None` and no module, so it is ignored like any
  unknown rate. A terminal loaded with a rate (a file can carry one)
  negotiates with that rate.
- **Cabling.** Terminals are offered in the port picker like any free
  port, and can be cabled to a network port. The link type is whatever
  tool drew the link; nothing forces Serial.
- **Config sync.** `mirror_interfaces` matches terminals by name like
  any port and can write an IP or VLAN onto one. Through the dialog,
  `result_interfaces` then discards those values on OK
  ([4.4](#44-the-sync-flow-in-the-app)).

## 3. Positional site membership

Decides which devices a site contains. Membership is never stored; it
is computed from geometry each time it is asked for.

### 3.1 The containment test

`Site.contains_point(px, py)` in `netplanner/domain/entities.py`, as
written:

```python
self.x <= px <= self.x + self.width and self.y <= py <= self.y + self.height
```

- `(site.x, site.y)` is the box's **top-left** corner. Y grows downward.
- All four edges are **inclusive**. A point exactly on an edge or a
  corner is inside.
- The right and bottom edges are compared against the float sums
  `x + width` and `y + height`. A reimplementation should compute
  those sums the same way, not rearrange to `px - x <= width`, which
  can round differently at the boundary.
- A site of width or height `0` (the loader accepts `0` to its
  coordinate limit) contains only the points on that line.

### 3.2 Devices in a site

`NetworkPlan.devices_in_site(site_id)` in `netplanner/domain/model.py`:

- An unknown site id gives `[]`.
- Otherwise: every device, in device order, for which
  `site.contains_point(device.x, device.y)` holds.
- `(device.x, device.y)` is the **centre** of the device's card
  (renderers draw the card from `x - width / 2`). Only that point is
  tested. A card mostly outside a site whose centre is inside counts,
  and one mostly inside whose centre is outside does not.
- Membership is **not exclusive**. A device inside two overlapping or
  nested sites is in both.
- A compute node seated in an enclosure is tested at its own position,
  like any other device.
- `Device.site_id` is saved and loaded but nothing reads it for
  membership.

Consequences of computing it from position:

- Moving or resizing a site (`SetSiteGeometryCommand`) moves no
  devices, so devices it leaves behind stop being members.
- Deleting a site leaves its devices where they are.
- Dragging a device in or out changes membership with no other step.

The app uses `devices_in_site` for the device count in the site dialog
(`SiteItem._edit` in `netplanner/gui/canvas.py`).

Pinned by `test_entities.py::test_site_defaults_and_containment` (edges
inclusive at `(0, 0)` and `(400, 300)` for a 400×300 site at the
origin), `test_entities.py::test_site_membership_is_positional`,
`test_entities.py::test_devices_in_missing_site_is_empty` and
`test_entities.py::test_deleting_a_site_leaves_its_devices_alone`.
No test pins the non-exclusive case.

### 3.3 The single site auto layout uses

Auto layout (`netplanner/domain/layout.py`) needs one site per device,
so it uses a different, exclusive rule:

- `_site_of(plan, x, y)`: among sites whose `contains_point(x, y)`
  holds, the one with the smallest `(width * height, id)`. Ties in
  area go to the smaller id (string comparison). For an enclosure
  group, the enclosure's own position is tested.
- `_parent_site(plan, site)`: the smallest other site, ranked by
  `(width * height, id)`, that ranks above `site` and holds all of its
  box (edges inclusive). This ranking stops two identical boxes from
  holding each other.

No test pins either tie-break directly.

## 4. Config-sync name matching

Decides which existing port a parsed config interface updates. It is
used by Sync interfaces in the device properties dialog, and the same
match key decides which ports survive a template re-apply.

### 4.1 The match key

`interface_match_key(name)` in `netplanner/domain/config_interfaces.py`:

1. `lowered = name.strip().lower()`.
2. Try every variant in the prefix table below, **longest variant
   first**. The first variant that `lowered` starts with is replaced
   by its canonical code, and the rest of the string is kept as is.
3. If no variant matches, the key is `lowered`.

The order among variants of equal length doesn't matter: two
different strings of the same length can't both be a prefix of one
name.

| Canonical | Variants |
|---|---|
| `gi` | `gigabitethernet`, `gig`, `gi` |
| `tw` | `twogigabitethernet`, `tw` |
| `fi` | `fivegigabitethernet`, `fi` |
| `fif` | `fiftygigabitethernet`, `fiftygige`, `fif` |
| `twe` | `twentyfivegige`, `twentyfivegigabitethernet`, `twe` |
| `te` | `tengigabitethernet`, `tengig`, `ten`, `te` |
| `fo` | `fortygigabitethernet`, `forty`, `fo` |
| `hu` | `hundredgigabitethernet`, `hundredgige`, `hundred`, `hu` |
| `fou` | `fourhundredgigabitethernet`, `fourhundredgige`, `fou` |
| `fa` | `fastethernet`, `fast`, `fa` |
| `eth` | `ethernet`, `eth` |
| `se` | `serial`, `se` |
| `lo` | `loopback`, `lo` |
| `po` | `port-channel`, `po` |
| `tu` | `tunnel`, `tu` |
| `vl` | `vlan`, `vl` |

There is no word boundary. A prefix matches whatever follows it, and
a short variant equal to its canonical code leaves the name unchanged.
Verified outputs:

| Name | Key |
|---|---|
| `GigabitEthernet0/1`, `Gig0/1`, `Gi0/1`, `  GI0/1 ` | `gi0/1` |
| `TenGigabitEthernet1/1`, `Ten1/1`, `Te1/1` | `te1/1` |
| `TwentyFiveGigabitEthernet1/0/1`, `Twe1/0/1` | `twe1/0/1` |
| `Tw1/0/1` | `tw1/0/1` (differs from `twe1/0/1`) |
| `Ethernet1/1`, `eth1/1` | `eth1/1` |
| `Port-channel1` | `po1` |
| `Vlan10` | `vl10` |
| `Loopback0` | `lo0` |
| `ether1` (MikroTik) | `ether1` (`eth` + `er1`) |
| `TenGigE0/0/0/1` | `tee0/0/0/1` (does **not** match `Te0/0/0/1`) |
| `GigE0/1` | `gie0/1` (does not match `Gi0/1`) |
| `FortyGigE1/1` | `fogige1/1` (does not match `Fo1/1`) |
| `FiveGigE1/0/1` | `fivegige1/0/1` (does not match `Fi1/0/1`) |
| `Gigabit0/1` | `giabit0/1` |

Pinned by `test_config_interfaces.py::test_interface_match_key_unifies_cisco_name_variants`,
`test_config_interfaces.py::test_interface_match_key_unifies_ten_gig_variants`,
`test_config_interfaces.py::test_interface_match_key_distinguishes_different_ports`,
`test_config_interfaces.py::test_interface_match_key_is_case_insensitive_for_non_cisco_names`,
`test_config_interfaces.py::test_interface_match_key_strips_surrounding_whitespace`,
`test_config_interfaces.py::test_interface_match_key_falls_through_unchanged_for_unrecognized_prefixes`
and `test_templates.py::test_template_port_names_match_how_a_running_config_names_them`.
The `GigE`-style mismatches have no test.

### 4.2 Merging parsed interfaces onto existing ports

`mirror_interfaces(existing, parsed)`:

1. Copy every existing interface (same id, own copy of `trunk_vlans`).
   The inputs are not mutated.
2. Build a map from match key to index. When two existing ports have
   the same key, the **later** one wins, and the earlier one is never
   updated.
3. For each parsed interface, in parsed order:
   - If its key is in the map, apply it to that port.
   - Otherwise append `Interface(name=parsed.name)`, named exactly as
     the config wrote it, with the `Interface` defaults (1000 Mbps,
     ACCESS, VLAN 1, the zero MAC, a new id, not a terminal). Apply
     the parsed values to it and add its key to the map, so a later
     parsed entry with the same key updates the new port.
4. Existing ports the config doesn't mention are kept unchanged and in
   place. Nothing is renamed or removed.

Applying a parsed interface (`_apply_parsed`):

| Parsed value | Effect |
|---|---|
| `ip_address` not `None` | replaces the port's IP |
| `vlan_mode` is `None` | VLAN fields untouched |
| `vlan_mode` ACCESS, `access_vlan` set | mode ACCESS and that access VLAN; trunk list kept |
| `vlan_mode` ACCESS, `access_vlan` `None` | mode ACCESS; access VLAN and trunk list kept |
| `vlan_mode` TRUNK | mode TRUNK; trunk list **replaced** by the parsed list, even when it is empty; access VLAN kept |

Name, MAC, rate, cage, module and the `terminal` flag are never
changed on a matched port.

Every unmatched parsed name becomes a port, including Cisco
`Loopback0`, `Vlan10` and `Tunnel0`, and Ubiquiti `eth1.10`.

Pinned by the `test_mirror_*` tests in `test_config_interfaces.py`,
`test_config_interfaces.py::test_end_to_end_cisco_config_mirrors_onto_default_router_ports`
and `test_config_interfaces.py::test_syncing_through_the_real_controller_is_a_single_undoable_step`.
No test pins the duplicate-key case.

### 4.3 Names the parsers produce

The name a parser emits is what gets matched. `parse_interfaces`
dispatches on the config's format. Plain text yields `[]`.

**Cisco IOS** (`_parse_cisco`):

- A block starts at a line matching `^interface\s+(\S+)`
  (case-insensitive, no leading whitespace). The name is the first
  token after `interface`, so `interface range Gi0/1 - 4` yields a
  port named `range`.
- A block ends at the next `interface` line, at a line whose stripped
  text is `!`, or at the end of the file. Lines outside a block are
  ignored. Two blocks with the same name give two parsed entries,
  applied in order.
- Within a block, the last matching line wins for each field:
  - `ip address A M`: `A/prefix`, where the prefix comes from parsing
    `M` with Python's `ipaddress` (non-strict). A host mask such as
    `0.0.0.255` reads as `/24`. A mask it rejects gives `None`, which
    also discards an earlier valid address in the block. A trailing
    `secondary` is not checked, so a secondary address replaces the
    primary.
  - `switchport mode trunk` sets TRUNK.
  - `switchport trunk allowed vlan [add|remove|except] LIST` sets
    TRUNK. A bare list replaces the trunk list, `add` and `remove`
    merge with it (result sorted), and `except` leaves the list as it
    is. `all` and `none` parse to an empty list.
  - `switchport access vlan N` sets ACCESS, and sets the access VLAN
    when `N` is 1 to 4094.
  - `switchport mode access` on its own is not recognised.
- VLAN lists accept `10,20` and `10-12`, drop IDs outside 1 to 4094,
  clip ranges to that span, and skip parts that don't parse.

**MikroTik RouterOS** (`_parse_mikrotik`):

- A line starting `/` sets the current path, lowercased. Only lines
  starting with `add` or `set` under a known path are read. Blank
  lines and `#` comments are skipped. A line ending in `\` is not
  joined to the next one, so fields on a continuation line are lost.
- Names are the `interface=` value (under `ip address`,
  `interface bridge port` and `interface vlan`), or entries of the
  `tagged=` and `untagged=` lists (under `interface bridge vlan`),
  unquoted and with their case kept. Output is one entry per distinct
  name in the order first seen.
- Mode, in order of precedence:
  1. Tagged for any VLAN, or the parent of an `/interface vlan` whose
     `vlan-id` is decimal digits from 1 to 4094: TRUNK with the sorted
     VLAN set.
  2. Untagged: ACCESS with the first ID of the last line listing the
     port with a non-empty `vlan-ids`.
  3. A `pvid` of decimal digits from 1 to 4094: ACCESS with it. Any
     other `pvid` is ignored.
  4. Otherwise no mode.
- An IP is the last `address=` for that interface, kept as written.

**Ubiquiti EdgeOS/VyOS** (`_parse_ubiquiti`), IP addresses only:

- Flat form: `set interfaces (ethernet|switch|bridge|loopback|wireless)
  NAME [vif N] address A` (case-sensitive) gives `NAME` or `NAME.N`.
- Brace form: an `address` line inside nested blocks gives the name of
  the innermost interface block, plus `.N` when inside a `vif N`
  block.
- Both forms are read. The flat form runs first, and a later entry for
  the same name replaces an earlier one while keeping its position.

Pinned by the `test_cisco_*`, `test_mikrotik_*` and `test_ubiquiti_*`
tests in `test_config_interfaces.py`.

### 4.4 The sync flow in the app

`DevicePropertiesDialog._sync_interfaces_from_config` in
`netplanner/gui/dialogs.py`:

1. Parse the chosen config. If nothing is parsed, say so and change
   nothing.
2. Otherwise take the editor's current rows (`result_interfaces`), run
   `mirror_interfaces` on them, and reload the table.
3. Report "Synced N interfaces", where N is the number of parsed
   entries, whether they matched a port or were added.

The change lives only in the dialog until OK, so it is part of the
dialog's single undo step, and Cancel discards it. Because OK rebuilds
terminal rows from their name and id alone, an IP or VLAN that sync
wrote onto a terminal does not survive OK.

## 5. Known quirks

These are current behaviours that may be unintended. They are
described above as they are, and the Go rewrite should match them
unless a decision is made to change them in both.

| # | Behaviour | Section |
|---|---|---|
| 1 | Accepting the link dialog on a link whose derived speed is `None` stores `bandwidth_auto = False`, so the link stops tracking even if its ports gain rates later. | [1.4](#14-when-a-links-stored-speed-changes) |
| 2 | `edit_interfaces` / `EditInterfacesCommand` doesn't recompute auto link speeds; only the properties command does. The GUI uses the properties command. | [1.4](#14-when-a-links-stored-speed-changes) |
| 3 | `AppController.add_link`'s docstring says nothing recomputes the speed behind the user's back, but `recompute_auto_link_speeds` does for auto links. | [1.4](#14-when-a-links-stored-speed-changes) |
| 4 | `peer_speeds_for` resolves the far port plan-wide, `derived_link_speed` only on the link's device. | [1.5](#15-peer-speeds-in-the-interfaces-editor) |
| 5 | The match key has no word boundary, so `TenGigE`, `GigE`, `FortyGigE` and `FiveGigE` names don't match their short forms. | [4.1](#41-the-match-key) |
| 6 | Two existing ports with the same match key: only the later one is synced. | [4.2](#42-merging-parsed-interfaces-onto-existing-ports) |
| 7 | A TRUNK result with an empty list clears the port's trunk VLANs. This is what `switchport mode trunk` alone, `allowed vlan all` and `allowed vlan except` (with no earlier list) produce. | [4.2](#42-merging-parsed-interfaces-onto-existing-ports), [4.3](#43-names-the-parsers-produce) |
| 8 | `interface range ...` yields a port named `range`. | [4.3](#43-names-the-parsers-produce) |
| 9 | A Cisco `secondary` address replaces the primary, and a bad mask later in a block discards an earlier good address. | [4.3](#43-names-the-parsers-produce) |
| 10 | MikroTik `\` continuation lines are not joined. | [4.3](#43-names-the-parsers-produce) |
| 11 | `mirror_interfaces` can write an IP or VLAN onto a terminal; only the dialog's OK step drops it. | [2.3](#23-what-the-flag-does-not-change) |
