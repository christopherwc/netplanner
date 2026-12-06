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

- Rates are in Mbps. `None` means "unknown" and is never the same as
  `0`. A port's or link's rate may be fractional (a T1 is 1.544, an E1
  2.048): the editors keep a typed rate to the kilobit and store a
  whole figure as an int, so whole-rate plans save unchanged
  (`normalize_mbps` in `netplanner/domain/entities.py`, since #272 and
  #275). A port rate nobody typed in is given back exactly, so OK in
  the interfaces editor leaves a stored `0` or a figure finer than a
  kilobit as it was (since #291). The loader accepts any number from 0 to 1,000,000,000 for a
  port's `max_speed_mbps` and a link's `bandwidth_mbps`, while a
  transceiver's `rate_mbps` must be an integer in that range
  (`netplanner/persistence/repository.py`).
- Coordinates are canvas units held as Python floats (IEEE 754 double).
- String operations are Python's: `str.strip()` and `str.lower()` are
  Unicode-aware, and `str.splitlines()` breaks at every boundary listed
  in `LINE_BREAK` in `netplanner/domain/entities.py`, not only at `\n`.
  `str.lower()` is full Unicode case mapping: `'İ'.lower()` is two code
  points.
- The config parsers' regexes run in Python's Unicode mode, so `\d`,
  `\s`, `\S` and `\w` match non-ASCII characters. Go's RE2 classes are
  ASCII-only.
- The parts of a config VLAN list (see [4.3](#43-names-the-parsers-produce))
  go through Python's `int()`, which accepts surrounding whitespace, a
  sign, `_` between digits and non-ASCII decimal digits. So `10 - 12`
  is a valid range and `1_0` is VLAN 10. Go's `strconv.Atoi` rejects
  all of these. Single VLAN numbers are gated first: Cisco's
  `switchport access vlan` by the regex `\d+` (Unicode decimal digits),
  MikroTik's `pvid` and `vlan-id` by `str.isdigit()`. A digit-like
  character that passes the gate but that `int()` rejects is ignored.
- "Link order" is the order `NetworkPlan.links` returns, defined in
  [1.6](#16-link-order).
- Tests are cited as `file::test_name` under `tests/`.

## 1. Speed negotiation

Decides the rate a port offers, the rate a link between two ports runs
at, when a link's stored rate follows its ports, and what the
interfaces editor shows as each port's negotiated rate.

### 1.1 A port's own rate

`Interface.speed_mbps` in `netplanner/domain/entities.py`. Inputs are
the port's `max_speed_mbps` (a number or `None`, default `1000`) and
the `rate_mbps` of its fitted `transceiver` (absent or an int).

| `transceiver` | `max_speed_mbps` | `speed_mbps` |
|---|---|---|
| none | any value, including `None` | `max_speed_mbps` |
| fitted | `None` | `transceiver.rate_mbps` |
| fitted | a number | `min(max_speed_mbps, transceiver.rate_mbps)` |

A plan written before the rate was a field of its own has no
`max_speed_mbps` key. The loader (`_interface_from_dict`) then takes
`speed_mbps_override` when it is present and not `None`, and otherwise
maps the old `interface_type` (default `1g`):

| `interface_type` | `max_speed_mbps` |
|---|---|
| `wireless` | `None` |
| `1g` | 1000 |
| `10g` | 10000 |
| `25g` | 25000 |
| `100g` | 100000 |
| anything else | 1000 |

A plan that has `max_speed_mbps` keeps it, even beside an
`interface_type` (one build, 0737e92, wrote both); the old keys are
dropped.

Pinned by `test_interface_speed.py::test_plans_written_before_the_rate_was_a_field_keep_their_speeds`,
`test_format_history.py::test_the_media_class_file_keeps_each_ports_rate` and
`test_format_history.py::test_a_stated_rate_beside_a_media_class_wins`.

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

Rates of `0` are reachable, because the loader accepts them (see the
conventions above).

Pinned by `test_interface_speed.py::test_a_link_runs_at_the_slower_end`
and `test_optics.py::test_a_link_negotiates_over_the_capped_rate`.
No test pins the `0` case.

### 1.3 A link's derived speed

`NetworkPlan.derived_link_speed(link)` in `netplanner/domain/model.py`
(and `AppController.derived_link_speed` in
`netplanner/app/controller.py`, which takes the four ids directly and
resolves them with the same `NetworkPlan.interface_for`).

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

A link stores `bandwidth_mbps` (a number or `None`) and `bandwidth_auto`
(bool). The stored figure is what is saved and what the link dialog
shows; the derived speed is only computed at the moments below.

| Event | Effect on `bandwidth_mbps` | Effect on `bandwidth_auto` | Code |
|---|---|---|---|
| Link created through the controller | set to the derived speed | `True` (the `Link` default) | `AppController.add_link` |
| Device properties dialog accepted | every link with `bandwidth_auto` true, anywhere in the plan, is set to its derived speed if that differs | unchanged | `EditDevicePropertiesCommand.execute` calls `NetworkPlan.recompute_auto_link_speeds` |
| That properties edit undone | each link the edit changed gets back the exact figure it had before, not a re-derived one | unchanged | `EditDevicePropertiesCommand.undo` |
| Properties edit on a device that no longer exists | nothing changes | unchanged | `EditDevicePropertiesCommand.execute` |
| Interface list replaced with `edit_interfaces` | as for a properties edit: every auto link in the plan is set to its derived speed if that differs, and undo restores the exact figures (since #183). An auto link whose port was removed takes the far end's rate alone, as with a properties edit. | unchanged | `EditInterfacesCommand` |
| Link dialog accepted | see below | see below | `LinkPropertiesDialog`, `EditLinkCommand` |
| Plan loaded | kept as stored | if the key is absent: `True` when `bandwidth_mbps` is `None`, else `False` | `_link_from_dict` |

`recompute_auto_link_speeds` visits links in link order, skips those
with `bandwidth_auto` false, and returns the ids of the links whose
figure changed, in link order.

The link dialog (`LinkPropertiesDialog` in `netplanner/gui/dialogs.py`)
is opened with the link's current derived speed:

- The "Track interface speeds" box is enabled when the derived speed
  is not `None`, or when the link is tracking (`bandwidth_auto` true),
  has a port at either end, and has no figure of its own (#197). It
  starts ticked when `bandwidth_auto` is true and the box is enabled.
  Its label names the derived speed (`0` included), or says "not
  available" when that speed is `None`.
- The figure field opens on the stored `bandwidth_mbps` (`None` shows
  as "not set"). When the box starts ticked, the field shows the
  derived speed instead (`None` as "not set"). A figure of 1000 or
  more is shown in Gbps with 6 decimals, anything less in Mbps with 3,
  trailing zeros dropped, so any figure kept to the kilobit shows
  exactly (a T1 reads `1.544 Mbps`). The field's range is
  the loader's, up to 1,000,000,000 Mbps (#182).
- `bandwidth_auto` on OK is whether the box is ticked.
- `bandwidth_mbps` on OK is the derived speed when the box is ticked,
  as the model's recompute would store it. Otherwise, when the box
  started unticked and neither it nor the field has been touched, it
  is the stored figure, kept exactly, `0` or a fraction included
  (#182); switching the unit doesn't count as touching the field.
  Otherwise it is the field's figure converted to Mbps and kept to
  the kilobit (`normalize_mbps`), with a figure rounding to `0` stored
  as `None`.

So OK with nothing changed keeps a figure of the link's own exactly.
A tracking link is a different case: OK stores what tracking would.
When the box opens ticked, OK stores the derived speed, which can
differ from a stale stored figure, or `None`. When a tracking link
with a stored figure has no derived speed, the box opens greyed and
unticked (#197), so OK keeps the figure and turns tracking off.

Pinned by `test_interface_speed.py::test_auto_tracking_links_follow_a_rate_change`,
`test_interface_speed.py::test_a_hand_entered_link_speed_still_wins`,
`test_entities.py::test_auto_speed_survives_undo_of_link_creation`,
`test_undo_invariants.py::test_undoing_a_properties_edit_restores_link_speeds_exactly`
(the exact restore on undo),
`test_undo_invariants.py::test_a_properties_edit_on_a_missing_device_moves_no_link_speed`
and `test_user_flows.py::test_a_port_speed_edit_carries_its_cable_and_undoes_once`.
`test_entities.py::test_recomputed_speed_undoes_with_the_interface_edit`
checks that undo reverts the speed, in a case where the restored figure
and a re-derived one are the same. The link dialog's rules are pinned by the
`test_link_dialog_*` tests in `test_coverage_dialogs.py`, among them
`test_link_dialog_ok_keeps_a_hand_entered_figure`.
`test_interface_speed.py::test_edit_interfaces_moves_auto_link_speeds_and_undo_restores_them`
pins `edit_interfaces` recomputing, and restoring the exact figure on
undo.

### 1.5 Peer speeds in the interfaces editor

`NetworkPlan.peer_speeds_for(device)` in `netplanner/domain/model.py`
gives, for each of the device's ports, the rate of the port it faces.
The properties dialog reads it once, when it opens.

1. Start with every port id of the device mapped to `None`.
2. For each link in link order, consider both directions
   (a→b, then b→a). Only a direction whose far id is not `None`
   counts. If the near end's device is this device **and** the near id
   is one of its port ids, set the near port's entry to the far port's
   `speed_mbps`, or to `None` if the far end resolves to nothing. A far
   id of `""` resolves to nothing, so it resets an entry an earlier
   link set.
3. The far end is resolved with `NetworkPlan.interface_for(far device
   id, far interface id)`, as a link's derived speed resolves it in
   [1.3](#13-a-links-derived-speed): only a port on the link's own far
   device counts (since #184). The entry can still differ from a
   link's derived speed: a port on several links takes the last one,
   and the near end's own rate isn't part of it.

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
`test_interface_speed.py::test_an_unpatched_port_negotiates_to_its_own_rate`,
`test_interface_speed.py::test_a_port_with_no_rate_at_either_end_shows_nothing`,
`test_interface_speed.py::test_peer_speeds_and_derived_speed_find_the_far_port_the_same_way`
and `test_interface_speed.py::test_a_port_linked_to_its_own_device_sees_the_other_port`.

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
| Editor result on OK | built from the cells; a rate cell nobody typed in gives back its stored figure exactly | rebuilt as `Interface(name, max_speed_mbps=None, terminal=True)` keeping only its name and id; any IP, MAC, VLAN, cage or module is discarded | `result_interfaces` |
| Unticking the box | n/a | IP, MAC and VLAN cells reset to `""`, the zero MAC and `1` | `_set_terminal_cells` |
| Template re-apply | a matching old port keeps its id, IP, MAC and VLAN settings; see below for cage and module | a matching old terminal keeps only its id | `merge_template_interfaces` |

A device's `on_network` property is `True` when it has no interfaces
at all, or at least one non-terminal interface. When it is `False` (a
card reader, a door contact), its native VLAN is left off the card,
out of the legend, and out of `device_vlans`.

Template re-apply matches an old port to a new one only when their
[match keys](#41-the-match-key) are equal **and** both have the same
`terminal` value. A network port and a terminal of the same name
don't match, and the old one is dropped. The rest of
`merge_template_interfaces` (`netplanner/domain/catalog/__init__.py`),
for a matched network port:

- The template port's rate always wins.
- The old cage is kept whenever the template leaves the cage unstated
  (`None`), whatever the old cage was.
- The old module is kept only when the template port has no built-in
  optic and the resulting cage fits the module's form
  (`optics.fits`).
- `subnet_id` is not carried over: every port the merge returns has
  none.
- Each old port is used up by the template port that takes it (since
  #185). Where old ports share a match key, the last one in the list is
  offered first, then the one before it, and so on, so a second
  template port with that key takes the next old port, or a fresh id
  once none is left. It never takes an id already given out. No catalog
  template has two ports with one key, and
  `test_templates.py::test_no_template_has_two_ports_with_one_match_key`
  keeps it that way.
- Old ports with no matching template port are dropped.

Pinned by `test_security_devices.py::test_vlan_filter_dims_field_wired_devices_and_terminals`,
`test_security_devices.py::test_cards_draw_terminals_as_a_name_line_only`,
`test_coverage_canvas.py::test_port_picker_shows_no_rate_for_terminals`,
`test_coverage_dialogs.py::test_terminal_rows_are_locked_and_keep_their_flag`,
`test_coverage_dialogs.py::test_terminal_checkbox_locks_and_reopens_a_row`,
`test_templates.py::test_merging_keeps_same_named_ports_and_their_cables`,
`test_templates.py::test_two_template_ports_with_one_match_key_take_one_old_id`,
`test_templates.py::test_two_old_ports_on_one_key_go_to_two_template_ports_on_it`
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
  any port, so a terminal is never added again as a new port, but it
  writes no IP or VLAN onto one (#193), and the dialog's sync message
  names the terminals it left unchanged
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
No test asserts the non-exclusive case directly;
`test_coverage_logic.py::test_a_nested_site_stays_inside_the_one_holding_it`
exercises it, since a device in a rack inside a hall is counted in
both.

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
   first**. The first variant that `lowered` starts with, and that is
   not followed by a letter, is replaced by its canonical code; spaces
   right after it are dropped and the rest of the string is kept as is
   (#186).
3. If no variant matches, the key is `lowered`.

The order among variants of equal length doesn't matter: two
different strings of the same length can't both be a prefix of one
name.

| Canonical | Variants |
|---|---|
| `gi` | `gigabitethernet`, `gige`, `gig`, `gi` |
| `tw` | `twogigabitethernet`, `twogige`, `twogig`, `tw` |
| `fi` | `fivegigabitethernet`, `fivegige`, `fivegig`, `fi` |
| `fif` | `fiftygigabitethernet`, `fiftygige`, `fiftygig`, `fif` |
| `twe` | `twentyfivegige`, `twentyfivegigabitethernet`, `twentyfivegig`, `twe`, `tf` |
| `te` | `tengigabitethernet`, `tengige`, `tengig`, `ten`, `te` |
| `fo` | `fortygigabitethernet`, `fortygige`, `fortygig`, `forty`, `fo` |
| `hu` | `hundredgigabitethernet`, `hundredgige`, `hundredgig`, `hundred`, `hu` |
| `th` | `twohundredgigabitethernet`, `twohundredgige`, `twohundredgig`, `twohundred`, `th` |
| `fou` | `fourhundredgigabitethernet`, `fourhundredgige`, `fourhundredgig`, `fou`, `fh` |
| `fa` | `fastethernet`, `fast`, `fa` |
| `eth` | `ethernet`, `eth` |
| `se` | `serial`, `se` |
| `lo` | `loopback`, `lo` |
| `po` | `port-channel`, `po` |
| `be` | `bundle-ether`, `be` |
| `mg` | `mgmteth`, `mg` |
| `tu` | `tunnel`, `tu` |
| `vl` | `vlan`, `vl` |

A variant must end where the name's type ends: the character after
it is a digit, a punctuation mark, a space or nothing, never a letter
(#186). A short variant equal to its canonical code leaves the name
unchanged.

IOS-XR's own short names `TF`, `TH`, `FH`, `BE` and `Mg`, as its help
text lists them, are variants (#280). Its `Fi` (FiftyGigE) is not: on
IOS-XE `Fi` is FiveGigabitEthernet, and the key can't tell the two
apart, so an IOS-XR port named `Fi0/0/0/1` doesn't match a config's
`FiftyGigE0/0/0/1` (`fif0/0/0/1`).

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
| `TenGigE0/0/0/1`, `Te0/0/0/1` | `te0/0/0/1` |
| `GigE0/1`, `Gi 0/1` | `gi0/1` |
| `FortyGigE1/1`, `FortyGig1/1`, `Fo1/1` | `fo1/1` |
| `FiveGigE1/0/1`, `Fi1/0/1` | `fi1/0/1` |
| `HundredGig1/0/1`, `Hu1/0/1` | `hu1/0/1` |
| `TwentyFiveGigE0/0/0/1`, `TF0/0/0/1` | `twe0/0/0/1` |
| `TwoHundredGigE0/0/0/1`, `TH0/0/0/1` | `th0/0/0/1` |
| `FourHundredGigE0/0/0/1`, `FourHundredGig0/0/0/1`, `FH0/0/0/1` | `fou0/0/0/1` |
| `Bundle-Ether10`, `BE10` | `be10` |
| `MgmtEth0/RP0/CPU0/0`, `Mg0/RP0/CPU0/0` | `mg0/rp0/cpu0/0` |
| `Fi0/0/0/1`; `FiftyGigE0/0/0/1` | `fi0/0/0/1`; `fif0/0/0/1` (IOS-XR's `Fi` doesn't match) |
| `mgmt0` (NX-OS) | `mgmt0` |
| `ether1` (MikroTik), `tenant1`, `Gigabit0/1` | unchanged but lowercased: a letter follows `eth`, `ten` and `gig` |

Pinned by `test_config_interfaces.py::test_interface_match_key_unifies_cisco_name_variants`,
`test_config_interfaces.py::test_interface_match_key_unifies_ten_gig_variants`,
`test_config_interfaces.py::test_interface_match_key_distinguishes_different_ports`,
`test_config_interfaces.py::test_interface_match_key_is_case_insensitive_for_non_cisco_names`,
`test_config_interfaces.py::test_interface_match_key_strips_surrounding_whitespace`,
`test_config_interfaces.py::test_interface_match_key_falls_through_unchanged_for_unrecognized_prefixes`,
`test_config_interfaces.py::test_interface_match_key_unifies_gige_spellings`,
`test_config_interfaces.py::test_interface_match_key_needs_the_type_to_end`,
`test_config_interfaces.py::test_interface_match_key_reads_ios_xr_short_names`,
`test_config_interfaces.py::test_interface_match_key_ios_xr_keys`
and `test_templates.py::test_template_port_names_match_how_a_running_config_names_them`.

### 4.2 Merging parsed interfaces onto existing ports

`mirror_interfaces(existing, parsed)`:

1. Copy every existing interface (same id, own copy of `trunk_vlans`).
   The inputs are not mutated.
2. Group the ports by match key.
3. For each parsed interface, in parsed order:
   - If one port has its key, apply it to that port.
   - If several do, apply it to the one whose name equals the parsed
     name ignoring case and surrounding spaces. Failing that, take the
     ports that count: the exactly named ones when two or more are, or
     else all the ports with the key. Apply it to the only one of those
     that isn't a terminal. When every one of those is a terminal, it is
     a terminal match on the first of them, which changes nothing; a
     port the config doesn't name never takes its values (#315).
     Otherwise the match is ambiguous: the entry is left out and no
     port changes, and `sync_outcome` lists it with the ports it could
     mean (#187).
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
| any, on a port flagged `terminal` | nothing: a terminal carries no IP or VLAN (#193) |
| `ip_address` not `None` | replaces the port's IP |
| `vlan_mode` is `None` | VLAN fields untouched |
| `vlan_mode` ACCESS, `access_vlan` set | mode ACCESS and that access VLAN; trunk list kept |
| `vlan_mode` ACCESS, `access_vlan` `None` | mode ACCESS; access VLAN and trunk list kept |
| `vlan_mode` TRUNK, list stated | mode TRUNK; trunk list **replaced** by the parsed list, even when it is empty (`none`); access VLAN kept |
| `vlan_mode` TRUNK, no list stated (`trunk_vlans_stated` False) | mode TRUNK; trunk list and access VLAN kept (#189) |

Name, MAC, rate, cage, module, `subnet_id` and the `terminal` flag are
never changed on a matched port by the merge itself. The properties
dialog doesn't carry `subnet_id` either; instead, when a device's ports
are committed (`AppController.edit_device_properties` or
`edit_interfaces`), each port's assignment (the one it comes with, or
else the one it had, matched by interface id) is kept while it has no
IP or its address lies inside the subnet, and dropped when the address
lies elsewhere or fails to parse, the subnet is gone, or the port is a
terminal (#188). Only the address is compared, not the prefix length; a
subnet whose CIDR doesn't parse can't be checked, so its ports keep it.
A port that had no subnet isn't given one.

Every unmatched parsed name becomes a port, including Cisco
`Loopback0`, `Vlan10` and `Tunnel0`, and Ubiquiti `eth1.10`.

Pinned by the `test_mirror_*` tests in `test_config_interfaces.py`,
`test_config_interfaces.py::test_end_to_end_cisco_config_mirrors_onto_default_router_ports`
and `test_config_interfaces.py::test_syncing_through_the_real_controller_is_a_single_undoable_step`.
The conformance cases `config_sync/cisco_shared_keys` (ports that
share a match key), `config_sync/cisco_exact_names_all_terminals`
(exactly named ports that are all terminals, #315) and
`config_sync/cisco_new_ports` (a name the config gives twice) pin the
duplicate-key cases, as does
`test_config_interfaces.py::test_exactly_named_terminals_leave_a_port_the_config_doesnt_name_alone`.

### 4.3 Names the parsers produce

The name a parser emits is what gets matched. `parse_interfaces`
dispatches on the config's format. Plain text yields `[]`.

All three parsers read the config as the lines `str.splitlines()` gives
(`_lines` produces exactly those, a slice at a time).

**Limits.** A config's output is bounded, all interfaces of one parse
together:

| Limit | Value | Effect when reached |
|---|---|---|
| `MAX_INTERFACES` | 1024 | no further interface names are taken (per parser below) |
| `MAX_TRUNK_MEMBERSHIPS` | 256 × 4094 = 1,048,064 | trunk VLAN memberships past it are not taken; what counts differs per parser (below) |
| `MAX_EXPANDED_VLANS` | 1024 × 4094 = 4,192,256 | VLAN IDs the lists may expand to; a list that would go past it yields nothing, and so does every later list, even an empty or missing one |
| Ubiquiti block depth | 64 | deeper blocks are counted, not stored |

**VLAN lists** (`_parse_vlan_ranges`, used for Cisco `allowed vlan`
and MikroTik `vlan-ids`):

- Split at `,`. Each part is stripped; an empty part is skipped.
- A part containing `-` is a range: split at the first `-`, and both
  sides go through `int()`. If either fails, the part is skipped. The
  range is clipped to 1–4094; a range that is empty after clipping
  (`15-11`, `5000-6000`) adds nothing.
- Any other part goes through `int()`; it is skipped if that fails or
  the ID is outside 1–4094. So `all` and `none` give no IDs.
- The result lists each ID once, in the order it first appears:
  `30,10,20,10,15-11` gives `30, 10, 20`.
- Each ID added costs one unit of the `MAX_EXPANDED_VLANS` budget,
  which is shared by every list in one parse. An ID repeated within one
  list costs nothing more, but the same IDs on a later line (each Cisco
  `add` line included) count again. If the budget runs out part-way
  through a list, the whole list yields nothing rather than a shortened
  list.
- Once the budget is spent, every later call yields nothing (rather
  than an empty list), even for an empty or missing list. The effects
  are given per parser below.

**Cisco IOS** (`_parse_cisco`):

- A block starts at a line opening with `interface`, or any
  abbreviation of it down to `int` (case-insensitive, no leading
  whitespace). The name is the next token, after IOS-XR's
  `preconfigure` keyword (abbreviated down to `pre`) when one stands
  first with a name after it (`interface preconfigure TenGigE0/0/0/5`
  is `TenGigE0/0/0/5`, #282); when that is a bare type
  (letters and `-` only) and a number follows after a space, the two
  are joined, so `interface Vlan 10` is `Vlan10`. A block that names
  several ports, `interface range ...` (the keyword abbreviated down to
  `ra`), a list such as `Ethernet1/1, Ethernet1/3` or a dash range such
  as `Ethernet1/1-4`, is skipped, lines and all: IOS and NX-OS expand
  these in a saved config, so they only turn up in hand-written
  snippets.
- A block ends at the next `interface` line, at a line that is `!` at
  column 0 (trailing spaces allowed), or at the end of the file. An
  indented `!`, which closes an IOS-XR sub-mode such as `ethernet cfm`,
  doesn't end it (#282). A sub-interface (`Bundle-Ether10.100`,
  `Gi0/1.10`) is a block of its own, so a sync adds it as a port when
  the device has none by that name. Lines outside a block are
  ignored. Two blocks with the same name give two parsed entries,
  applied in order.
- Keyword phrases are matched with single spaces between their words,
  case-insensitive, after optional leading whitespace. `ip  address`
  or `switchport  mode trunk` (two spaces) is ignored.
- Within a block, the last matching line wins for each field:
  - `ip address A M`, or IOS-XR's `ipv4 address A M` or `A/N` (#282;
    `A/N` gives `A/N` when it passes the host-address rule below), where
    `A` and `M` are each four groups of 1 to 3
    digits, each ending at whitespace or the line's end: the result is
    `A/prefix`, from Python's
    `ipaddress.IPv4Network("A/M", strict=False)`. `M` must be a
    netmask, leading 1 bits then 0 bits (`/1` to `/32`), and `A/prefix`
    a host address an interface can carry, by the same rule as for
    Ubiquiti (not a network or broadcast address of a prefix shorter
    than /31, and not in 0.0.0.0/8, loopback, multicast, reserved or
    255.255.255.255). A line whose
    mask is a wildcard (host) mask such as `0.0.0.255`, or `0.0.0.0`,
    or whose address or mask Python rejects (leading zeros, as in
    `010.0.0.2`), or whose `A/prefix` isn't a host address, is skipped
    and leaves the address read so far, and so
    is a line with the word `secondary` after the mask. A later valid
    primary line replaces the address.
  - `switchport mode trunk` sets TRUNK.
  - `switchport trunk allowed vlan` followed by whitespace, an
    optional keyword (`add`, `remove` or `except`, as a whole word)
    and a list, always sets TRUNK. Then:
    - The block starts with no list stated (`trunk_vlans_stated`
      False): IOS's default is every VLAN, which no list here
      represents, and sync then leaves the port's own list (#189).
    - A bare list naming at least one VLAN replaces the trunk list, in
      its written order (de-duplicated, not sorted), and states it. A
      bare list naming none (a typo, or only spaces) changes nothing.
    - `none` states an empty list; `all` and `except` (every VLAN, or
      all but some) clear it and leave none stated.
    - `add` and `remove` merge with a stated list; from then on the
      block's list is sorted when the block ends. With no list stated
      they change nothing (every VLAN plus or minus a few is still no
      finite list). An empty `add` or `remove` changes no IDs, but
      still switches a stated list to sorted.
    - A list past the expansion budget, or any list once the budget
      is spent, changes nothing, but the line still sets TRUNK; `all`,
      `none` and `except` are read before the budget is consulted.
    - `switchport trunk allowed vlan` with nothing after it, not even
      a space, is not recognised.
  - `switchport access vlan N` (`N` matched by `\d+`) sets ACCESS, and
    sets the access VLAN when `int(N)` is 1 to 4094.
  - `switchport mode access` on its own is not recognised.
- Limits: when an `interface` line arrives and 1024 interfaces are
  already parsed, parsing stops. Each block adds its trunk list's
  length to a running total when it ends; the block that takes the
  total past `MAX_TRUNK_MEMBERSHIPS` is dropped, and parsing stops at
  the next `interface` line.

**MikroTik RouterOS** (`_parse_mikrotik`):

- Each line is stripped. Blank lines and lines starting `#` are
  skipped.
- A line matching `^/(\S.*)$` sets the current path to the rest of the
  line, lowercased, with each `/` read as a space and runs of spaces
  collapsed, so RouterOS v7's `/ip/address` is the same path as
  `/ip address`. Only a path line that starts at column 0 counts: an
  indented one is the text of a script body and is skipped. A path
  line whose menu words are followed by a command word (`add`, `set`,
  `remove`, `print`, `enable`, `disable` and the like, after a space,
  tab or v7's `/`) is a one-line command, as in
  `/ip address add interface=ether1 address=...` or
  `/ip/address/add ...`. It leaves the current path as it was, as on
  the router; an `add` or `set` is read as that command in that menu,
  unless the line chains another command with `;`.
- Every other line is read only if it starts with `add` or `set`. This
  is a plain prefix test, so `addx ...` is read too.
- Fields are `key=value` pairs, where a key starts where a word does;
  a quoted value runs to its closing `"`, past any `\` escape, so
  `comment="say \"hi\" disabled=yes"` is one field (#316); any
  leading or trailing double quotes are stripped from a value, paired
  or not, and an unquoted value stops at `]`, so
  `[find interface=ether1]` reads `ether1`. A line ending in `\` is
  joined with the next one (and so on while each ends in `\`), as
  `/export` wraps long commands after a `key=` or inside a quoted
  string: the `\` and the next line's indent are dropped and nothing is
  put in their place. Only an odd run of trailing backslashes
  continues; a comment never continues; a blank line, a comment or a
  `/path` line at column 0 ends a run; and a joined line stops growing at 64 KiB.
- On every path but `interface bridge port`, a line whose `disabled=`
  field is `yes` or `true`, after the quotes are stripped and compared
  exactly, adds nothing: no address (#249), and no name or VLAN
  membership either (#316), as a disabled entry isn't in effect on the
  router. When a line has several `disabled=` fields, the last one
  counts, one inside a `[ find ... ]` selector included. Each such line
  is read on its own: a later `set`, `enable` or `disable` of it isn't
  followed, and `enable` and `disable` lines on these paths are ignored.
- On `interface bridge port`, each port has at most one entry, and the
  script's last word on it counts (#322). `add`, `set`, `enable`,
  `disable` and `remove` are read, and a line that doesn't fit the
  rules below changes nothing:
  - A line holding a `;` outside quoted values and `[ ... ]` groups
    chains another command and is left alone. A line's own fields are
    read with its `[ ... ]` groups taken out, so the
    `place-before=[ find ... ]` of an `add` isn't the add's own.
  - `add` puts a fresh entry on its `interface=` (the last on the
    line): enabled unless the line's `disabled=` is `yes` or `true`,
    with the line's `bridge=` and `pvid`. If the parser still has an
    entry on that port, it is replaced: the router refuses a second
    entry for a port, so that one was removed or moved away, perhaps by
    a line the parser had to leave alone (`remove [ find ]`); an
    `/export` never adds a port twice.
  - A positional `set` (`set 0 ...`) is left alone: the parser can't
    tell which entry its number means.
  - Any other `set`, and every `enable`, `disable` and `remove`, needs a
    selector: `[ ... ]` or `numbers=[ ... ]` right after the command
    word, ending at the first `]` outside a quoted value (a `\"` in a
    value doesn't end it). The selector must be `find`, an optional
    `where`, then `key=value` fields joined by an optional `and`. It
    must hold exactly one `interface=`, naming a port whose entry
    exists, and at most one `disabled=` (`yes` or `true` matching a
    disabled entry, `no` or `false` an enabled one) and one `bridge=`
    (matching the entry's `bridge=`, as last set), and no other field.
    After it, a `set` may hold only `key=value` fields, and an `enable`,
    `disable` or `remove` nothing. Any other selector (an `or`, `||` or
    `!`, a bare flag such as `disabled`, a dangling `and`, one that
    never closes) may choose entries the parser can't tell apart, or
    isn't a command the router runs, so the line changes nothing.
  - Then `enable` and `disable` set the state, and `remove` takes the
    entry away. A `set` changes the state only through a `disabled=`
    after the selector. If it gives another `interface=`, the entry
    moves there with its state, `bridge` and `pvid`, and as for an
    `add`, replaces any entry the parser still has on that port.
  - A `pvid` on an `add` or `set` is kept with the entry whatever its
    state, so an entry added disabled and enabled later takes it.
  - At most 1024 ports have entries, removed or disabled ones included;
    an `add` or move that would need another changes nothing.
  - A port whose entry ends disabled, removed or moved away isn't in
    the bridge: it takes no `pvid` and none of the `bridge vlan` lines'
    tagged or untagged VLANs, and is left out unless `ip address` or
    `interface vlan` names it. A port that never had an entry keeps its
    `bridge vlan` memberships, as before. A port left out still holds
    the slot and the VLAN budget its earlier lines took.
  - Sync merges only the ports the parse gives, so a port left out
    keeps whatever it already had in the plan.
- Names are emitted once each, case kept, in the order first noted:
  - `ip address`: `interface=`, only when `address=` is present too
    and is a host address an interface can carry, by the same rule as
    for Ubiquiti below: `A.B.C.D` or `A.B.C.D/N` with `N` from 1 to 32
    written plainly, read by `ipaddress`, not the network or broadcast
    address of a prefix shorter than /31, and not in 0.0.0.0/8,
    loopback, multicast, reserved or 255.255.255.255. A skipped value
    doesn't add the name, use up an interface slot or set its position.
    The IP is the first kept `address=` added for that name, kept as
    written; a later `add` for it is ignored, as for Ubiquiti. Only `add`
    lines are read on this path: a `set` edits entries chosen by
    position or filter, which can't be resolved without the router's
    table, and an `/export` lists every address as an `add`.
    `remove` lines aren't read either.
  - `interface bridge port`: `interface=`, with or without a `pvid`,
    noted when a line leaves its entry in the bridge. A port is then
    emitted only if its entry ends in the bridge, or `ip address` or
    `interface vlan` names it.
  - `interface bridge vlan`: each entry of `tagged=`, then each entry
    of `untagged=` (comma lists, empty entries skipped). If the line's
    `vlan-ids` list is past the expansion budget, or the budget is
    already spent (even when the line has no `vlan-ids`), the line
    adds nothing, names included.
  - `interface vlan`: the parent `interface=`, only when `vlan-id=` is
    a valid ID (below). The sub-interface's own `name=` is never
    emitted.
- `pvid` and `vlan-id` count only when `str.isdigit()` is true and
  `int()` gives 1 to 4094; any other value is ignored.
- Mode, in order of precedence:
  1. TRUNK, when the port's set of tagged VLANs is non-empty: from
     `tagged=` lines (with their `vlan-ids`, unless the port's bridge
     port entry ends disabled) and from being the parent of an
     `/interface vlan` with a valid `vlan-id`. The list is that set,
     sorted.
  2. ACCESS, unless the port's bridge port entry ends disabled, when
     the port was listed `untagged=` on a line whose
     `vlan-ids` gives at least one valid ID. The access VLAN is the
     first of those IDs in written order, from the last such line.
  3. ACCESS with the `pvid`, when one counted and the port's bridge
     port entry ends enabled.
  4. Otherwise no mode.

  A TRUNK result's access VLAN is `None`, even when the port has a
  `pvid`; a Cisco block keeps its access VLAN on a trunk.
- Limits: once 1024 distinct names are noted, a line about a new name
  is skipped (lines about names already noted still apply). The
  membership total counts only `tagged=` entries: each adds its line's
  `vlan-ids` count, already-held VLANs included. A `tagged=` entry
  that would take the total past `MAX_TRUNK_MEMBERSHIPS` is noted as a
  name but adds no VLANs. VLANs a port gets as the parent of an
  `/interface vlan` are not counted and not capped.

**Ubiquiti EdgeOS/VyOS** (`_parse_ubiquiti`), IP addresses only:

- The interface types are `bonding`, `bridge`, `dummy`, `ethernet`,
  `geneve`, `ipv6-tunnel`, `l2tpv3`, `loopback`, `macsec`, `openvpn`,
  `pseudo-ethernet`, `switch`, `tunnel`, `virtual-ethernet`, `vti`,
  `vxlan`, `wireguard` and `wireless`. Not `pppoe` (EdgeOS nests it
  inside an ethernet block) or `wwan`, whose addresses are dynamic.
- An `openvpn` interface's address is its `local-address` (#225), not
  an `address`: `set interfaces openvpn NAME local-address A`, with an
  optional `subnet-mask M` on the same line, or, in brace form, a
  `local-address A` line or a `local-address A {` block holding a
  `subnet-mask M` line, directly in the interface's block. A mask must
  be a netmask, and `A/prefix` a host address, by the Cisco rule; with
  one the address is `A/prefix`, without one `A`, and with one that
  fails or is malformed, nothing. A bare entry followed by a masked one
  for the same address gives the masked form; a later rejected mask
  leaves what was kept. A local-address block still open when the
  fragment ends, or at an `interfaces {` reset, gives its bare address.
  An `address` line inside an OpenVPN block isn't read.
  `remote-address` is the far end's and isn't read, and a server- or
  client-mode interface (whose address comes from `server subnet` or
  the server) syncs nothing.
- Both forms are read in one pass, line by line in file order.
- Flat form: a stripped line matching
  `^set interfaces TYPE NAME [vif N] address A`, with `TYPE` one of
  the interface types, case-sensitive, gives `NAME` or `NAME.N` with
  address `A`. `A` may sit in a matching pair of single or double
  quotes (VyOS quotes it, EdgeOS doesn't); an unmatched quote makes the
  line not match. After `A` (and its closing quote) the line must end
  or go on with whitespace.
- Brace form, line by line after stripping:
  - A line ending in `{` opens a block. Its first word, lowercased, is
    the keyword, and its second word is the identifier. A block names
    an interface only when it is: an interface block, whose keyword is
    one of the interface types (any case), named by its identifier, and
    which sits directly inside a top-level `interfaces {` block or at
    the top level itself (a fragment); or a `vif` block directly inside
    such an interface block, named by the interface plus `.identifier`.
    Every other block names nothing, including an interface-type block
    nested elsewhere (a `tunnel 1 {` under an IPsec peer, an `ethernet`
    block under `service`), a `vif` inside a `vif`, and blocks such as
    `dhcpv6-options`, `pd`, `vif-s` and `vif-c`; a block with no
    identifier names nothing either.
  - A line that is exactly `}` closes the innermost block; an extra
    one is ignored. An `interfaces {` line at column 0 (no leading space
    or tab) starts again from the top level, closing any blocks left
    open, so a stray unclosed `{` can't hide the interfaces after it.
  - A line matching `^address\s+(['"]?)([\d./]+)\1;?$` (the address
    bare or in a matching pair of quotes) directly inside a block that
    names an interface gives that name with the address. Anywhere else
    (at the top level, or in a block nested inside the interface's) it
    is ignored.
  - Blocks opened when 64 are already open are counted, not stored:
    no `address` inside them is credited, and each `}` closes a counted
    block before a stored one.
- `A` is digits, dots and slashes only, so IPv6 addresses and
  `address dhcp` are ignored. It is kept only when it is `A.B.C.D` or
  `A.B.C.D/N` with `N` from 1 to 32 written plainly (no netmask,
  hostmask or zero-padded prefix), `ipaddress` reads it, and it is a
  host address: not the network or broadcast address of a prefix
  shorter than /31, and not in 0.0.0.0/8, loopback, multicast, reserved
  or 255.255.255.255. A skipped value doesn't replace an address
  already kept.
- Results are kept by name: the first address in the file for a name
  is kept and later ones for it are ignored, whichever form each is in,
  so an interface with several addresses syncs the first one listed.
  VyOS has no primary address, so this is a fixed rule, not a guess at
  one. A skipped value doesn't block a later valid one. Once 1024 names
  are kept, new names are ignored.
- Names are listed in the order each first keeps an address, not the
  order each first appears.

Pinned by the `test_cisco_*`, `test_mikrotik_*` and `test_ubiquiti_*`
tests in `test_config_interfaces.py`, and there by
`test_numbers_that_do_not_convert_are_ignored_like_other_bad_values`,
`test_a_vlan_list_lists_each_id_once_in_first_seen_order`,
`test_a_config_yields_at_most_max_interfaces`,
`test_trunk_memberships_stop_at_the_budget`,
`test_vlan_lists_stop_expanding_once_a_config_has_spent_its_budget`,
`test_an_empty_trunk_list_keeps_its_meaning`,
`test_config_lines_split_exactly_as_splitlines` and
`test_ubiquiti_blocks_past_the_depth_limit_are_counted_not_kept`.

### 4.4 The sync flow in the app

`DevicePropertiesDialog._sync_interfaces_from_config` in
`netplanner/gui/dialogs.py`:

1. Parse the chosen config. If the parser raises, show "The interfaces
   in '<filename>' couldn't be read, so nothing was changed." and stop.
   If nothing is parsed, say no interface configuration was recognised
   and stop.
2. Otherwise take the editor's current rows (`result_interfaces`), run
   `mirror_interfaces` on them, and reload the table.
3. Report "Synced N interface(s) from '<filename>'.", with
   "interface" for N = 1 and "interfaces" otherwise. N is the number of
   parsed entries applied, whether they matched a port or were added;
   an entry matching a terminal isn't counted, and the message goes on
   "Left K terminal(s) unchanged: <names>." when there are any. An
   ambiguous entry isn't counted either, and the message goes on
   "Skipped K interface(s), each matching more than one port:", one
   "  <name>: <port>, <port>" line per entry, then "Rename one of each
   set of ports exactly as the config names it, or remove the extra
   port, then sync again." (#187).
   The counts and names come from `sync_outcome`, which resolves
   matches exactly as `mirror_interfaces` does.

The change lives only in the dialog until OK, so it is part of the
dialog's single undo step, and Cancel discards it. Sync writes no IP or
VLAN onto a terminal, and OK rebuilds terminal rows from their name and
id alone in any case.

## 5. Known quirks

These are current behaviours that may be unintended. They are
described above as they are, and the Go rewrite should match them
unless a decision is made to change them in both.

| # | Behaviour | Section |
|---|---|---|
| 1 | Fixed (#197): accepting the link dialog on a link whose derived speed is `None` used to store `bandwidth_auto = False`, so the link stops tracking even if its ports gain rates later. | [1.4](#14-when-a-links-stored-speed-changes) |
| 2 | Fixed (#182): accepting the link dialog used to change a hand-entered figure: 1000 Mbps or more was held to 2 decimals of a Gbps (1234 became 1230), and the field capped at 400,000 Mbps. | [1.4](#14-when-a-links-stored-speed-changes) |
| 3 | Fixed (#197): with a derived speed of `0`, the link dialog used to tick "Track interface speeds" but labels it "not available", and OK stores the field's figure with tracking on; the next recompute sets `0`. | [1.4](#14-when-a-links-stored-speed-changes) |
| 4 | Fixed (#183): `edit_interfaces` / `EditInterfacesCommand` used not to recompute auto link speeds; only the properties command did. | [1.4](#14-when-a-links-stored-speed-changes) |
| 5 | Fixed (#183): `AppController.add_link`'s docstring said the speed is derived "when both are known" (one known end is enough) and that nothing recomputes it behind the user's back, but `recompute_auto_link_speeds` does for auto links. | [1.4](#14-when-a-links-stored-speed-changes) |
| 6 | Fixed (#184): `peer_speeds_for` used to resolve the far port plan-wide, `derived_link_speed` only on the link's device. Both now use `interface_for`. | [1.5](#15-peer-speeds-in-the-interfaces-editor) |
| 7 | Fixed (#185): template re-apply used to give two template ports with the same match key the same old port's id; the second now takes the next old port with that key, or a fresh id. No catalog template has such a pair. | [2.2](#22-what-the-flag-changes) |
| 8 | Fixed (#186): the match key had no word boundary, so `TenGigE`, `GigE`, `FortyGigE` and `FiveGigE` names didn't match their short forms; those spellings and the `-Gig` abbreviations are now variants, a variant must end where the name's type ends, and a space after the type is dropped. | [4.1](#41-the-match-key) |
| 9 | Fixed (#187): of two existing ports with the same match key, only the later one used to be synced. Now the one named exactly as the config writes it (ignoring case), or else the only one that isn't a terminal, is synced; otherwise the entry is skipped and the Sync message names it with its ports. | [4.2](#42-merging-parsed-interfaces-onto-existing-ports) |
| 10 | Fixed (#188): a device edit used to drop every port's `subnet_id` (the dialog doesn't carry it), and sync could leave one naming a subnet its new IP isn't in; a port now keeps its subnet exactly while its IP fits. | [4.2](#42-merging-parsed-interfaces-onto-existing-ports) |
| 11 | Fixed (#189): a Cisco TRUNK result with no finite list (`switchport mode trunk` alone, `allowed vlan all` or `except`, `add`/`remove` with no list stated, or a list past the expansion budget) used to clear the port's trunk VLANs on sync; it now leaves them. `allowed vlan none` still clears them, and a list naming no VLAN changes nothing. | [4.2](#42-merging-parsed-interfaces-onto-existing-ports), [4.3](#43-names-the-parsers-produce) |
| 12 | Fixed (#190): `interface range ...` used to yield a port named `range`; its block is skipped. | [4.3](#43-names-the-parsers-produce) |
| 13 | Fixed (#191, #242): a Cisco `secondary` address, or an address or mask rejected later in a block, used to replace the primary; such lines are now skipped. | [4.3](#43-names-the-parsers-produce) |
| 14 | Fixed (#255, #256): the MikroTik one-line form `/path add ...` used to lose that entry and the `add` lines after it, and continuation lines weren't joined. | [4.3](#43-names-the-parsers-produce) |
| 15 | Fixed (#193): `mirror_interfaces` used to write an IP or VLAN onto a terminal, which only the dialog's OK step dropped; a matched terminal is now left as it is. | [2.3](#23-what-the-flag-does-not-change) |
| 16 | Fixed (#312): `plan_vlan_usage` used to list each device *name* once in a VLAN's `device_names` but append to `native_on` once per device, so two devices that share a name counted as one device with the native VLAN on two. Both now list each device once, so they count as two. The conformance case `vlan_legend/same_name_devices` records it. | [2.2](#22-what-the-flag-changes) |
| 17 | Fixed (#315): of ports sharing a match key, when two or more were named exactly as the config writes it (ignoring case) and those were all terminals, `mirror_interfaces` used to apply the entry to the first port with that key, which could be a network port the config doesn't name; it is now a terminal match that changes nothing. Pinned by the conformance case `config_sync/cisco_exact_names_all_terminals`. | [4.2](#42-merging-parsed-interfaces-onto-existing-ports) |
| 18 | Fixed (#316): the MikroTik parser used to skip a disabled `/ip address` entry (#249) but read disabled `/interface bridge port`, `/interface bridge vlan` and `/interface vlan` entries as if enabled. A disabled entry on any path now adds nothing. The conformance case `config_sync/mikrotik_disabled_entries` records it. | [4.3](#43-names-the-parsers-produce) |
