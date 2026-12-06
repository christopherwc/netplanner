# Conformance corpus

Language-neutral fixtures that pin what NetPlanner computes from a plan.
Each case is an input `.netplan` file and the result the Python app
gives for it. A reimplementation (the Phase 2 Go app, see
[ROADMAP.md](../../ROADMAP.md) 1.2) passes the corpus when it reads
every `input.netplan` and computes every `expected.json`. Reading the
files needs no Python.

The rules behind the results are written out in
[docs/behaviour-reference.md](../../docs/behaviour-reference.md). The
`.netplan` format is specified by
`netplanner/schemas/netplan-v1.schema.json`.

## Layout

```
tests/conformance/
  README.md          this specification
  generate.py        the case definitions; writes every file below
  .gitattributes     keeps every file here at \n line ends
  <area>/<case>/
    input.netplan    the plan
    expected.json    the result for <area>
```

`<area>` is one of the areas below. `<case>` is a lower-case name with
underscores that says what the case is about. Every case directory
holds exactly those two files, and no other directory may appear under
`tests/conformance/`: `tests/test_conformance.py` fails on an unknown
area or a missing file.

Areas in this corpus:

| Area | Result of | Since |
|---|---|---|
| `validation` | `netplanner.app.validation.validate(plan)` | now |
| `speeds` | `NetworkPlan.derived_link_speed` and `recompute_auto_link_speeds` | now |
| `vlan_legend` | `netplanner.export.vlans.plan_vlan_usage(plan)` | now |
| `config_sync` | config import and sync, per vendor | planned |
| `exports` | golden PNG and PDF exports, with an image-diff tolerance | planned |
| `refused` | inputs the loader must refuse (see below) | planned |

A planned area gets its own section here, and its own entry in
`generate.py`'s `AREAS`, when its first cases land.

## Common rules

- **Today's behaviour is the specification.** Each `expected.json`
  records what the Python app gives today, and a port must give the
  same result, quirks included (behaviour reference section 5).
- **JSON.** Files are UTF-8 with `\n` line ends. `expected.json` is
  written with sorted keys, an indent of 2 and a final newline. Compare
  results as parsed JSON, not as text.
- **Comparing values.** Numbers compare by value: `1000` and `1000.0`
  are the same rate. A boolean equals only a boolean: `true` is not
  `1`. Strings compare exactly, and arrays in order.
- **Numbers.** Rates are JSON numbers in Mbps. A whole rate is written
  without a fraction (`1000`), a fractional one in its shortest
  round-trip form (`1.544`, `2.048`, `0.0096`). `null` means unknown,
  never `0`; `0` is a rate.
- **Ids are literal.** Every id in an input (the plan, each device,
  port, link, VLAN, subnet and component) is a fixed, readable string
  such as `dev-a`, `if-a1` or `lnk-1`, and results quote those ids
  exactly. Nothing is generated at random, so the files are identical
  on every run.
- **Link order.** "Plan order" for links is the order
  `NetworkPlan.links` returns (behaviour reference 1.6), which a reader
  computes from the devices' order and the order links were added; it
  is not in general the order of the file's `links` array. A file
  written by `save_project` does list its links in plan order, and the
  runner checks that for every such case. `speeds/link_order` is
  hand-written with its links out of plan order, so only a reader that
  applies 1.6 passes it.
- **Synthetic data only.** Names such as `sw-a` and `rtr-1`,
  documentation-range addresses (192.0.2.0/24, 198.51.100.0/24,
  203.0.113.0/24, 2001:db8::/32) and locally administered MACs
  (`02:00:00:00:00:01`). No real configs, hostnames or credentials.

### The catalog is part of the fixture

Some results depend on the shipped catalog files in
`netplanner/domain/catalog/`, and the expectations hold for those files
at the same commit. A port needs the same catalog entries.

| Lookup | Catalog data | Cases |
|---|---|---|
| `find_template("<manufacturer>/<device_model>")` | the server templates' `hardware` (sockets, DIMM slots, drive bays and forms, NVMe-only bays, cooling limit, 1DPC and 2DPC speeds) and the parts in their `options` (CPU TDP, memory channels, 1-socket-only flag, MRDIMM flag) from the vendor files and `parts.json`: Lenovo ThinkSystem SR630 V4 (10x 2.5in) and SR650 V4 (8x 3.5in), Dell PowerEdge T560 (8x 3.5in) and R6725 (4x 3.5in), HPE Synergy 480 Gen12 (4 SFF NVMe) and (drive-less) | `validation/server_*` |
| `find_template` for enclosures and nodes | the enclosure's `label`, `model` and `node_bays`, and each node template's `label` and `fits`: Supermicro SBE-610J and SBI-612B-1C2N, Lenovo ThinkSystem SD535 V3 (Standard Air Cooled) | `validation/enclosure_bays` |
| `optics.fits(cage, form)` | the `cages` table in `optics.json`: which module forms each cage takes | `validation/module_fit` |
| `optics.find_media(cable)` | the `media` table in `optics.json`: each cable key's label, class (copper, mmf, smf, dac, aoc) and line style, and the table's order, which is grade order within a class (a module's reach on a lower grade stands for a higher one) | every validation case with a `cable` |
| `optics.port_phy(port)` | for an `RJ45` port with no module, the built-in BASE-T PHY in `optics.json` whose `rate_mbps` equals the port's `max_speed_mbps`, with its media and reach | `validation/cable_too_long`, `validation/copper_ends_different_rates` |

A fitted module is not looked up: the plan file carries its whole
record (standard, form, rate, media, reach). `generate.py` takes those
records from `optics.json` when it builds an input, but reading the
input needs nothing but the file. The speeds and VLAN legend areas need
no catalog.

### `known_difference` and `issue`

A case may carry two more top-level fields in its `expected.json`:

```json
"known_difference": "<what is odd about the recorded result>",
"issue": 312
```

They mark a result that is a quirk tracked by the GitHub issue named
by `issue`: behaviour that may change, in both implementations at
once, when that issue is decided. Until then the recorded result is
today's, and a port must match it like any other. The two fields always
come together and are not part of the area's result.

| Case | Issue |
|---|---|
| `vlan_legend/same_name_devices` | #312 |

## `validation`

```json
{"issues": [{"severity": "error", "message": "...", "device_id": "dev-a"}]}
```

| Field | Type | Meaning |
|---|---|---|
| `issues` | array | every issue `validate(plan)` returns, in its order |
| `severity` | string | `"error"`, `"warning"` or `"info"` |
| `message` | string | the message, compared exactly |
| `device_id` | string or `null` | the device the issue is about; `null` for a subnet issue |

**Messages are part of the result.** `message` is compared character
for character, and the recorded messages are the specification of the
text. The templates below say what is fixed and what varies; the runner
checks that every recorded message matches one, and that every template
is recorded by some case.

### Order

`validate` runs its twelve rules in this order and lists each rule's
issues in turn:

| Rule | Checks | Order within the rule |
|---|---|---|
| 1 | duplicate device names | grouped by name: groups in the order each name first appears in the plan, then each group's devices in plan order |
| 2 | duplicate and unreadable IPs | devices in plan order; each device's ports in order, then its loopback. An address is reported where it repeats, naming where it was first seen |
| 3 | unreadable loopbacks | devices in plan order |
| 4 | unreadable and duplicate MACs | devices, then ports, in order; for one port the unreadable issue comes before the duplicate one |
| 5 | isolated devices | plan order |
| 6 | invalid and overlapping subnets | **every invalid subnet first**, in plan order; then each overlapping pair of the valid ones, ordered by the earlier subnet's position, then the later's |
| 7 | empty trunks | devices, then ports |
| 8 | module fit | devices, then ports |
| 9 | link ports | links in plan order; the A end, then the B end |
| 10 | link media | **link by link**, in plan order. For each link: the cable problems of each end with a known PHY (A, then B), then the two ends compared (at most one issue), then the drawn line style (at most one) |
| 11 | server hardware | devices in plan order; for one device: mixed CPUs, mixed DIMMs, mixed PSUs, then each CPU row (1-socket-only, then cooling), then each drive row, then the memory rules (at most one population issue) |
| 12 | enclosure bays | **enclosure by enclosure**, in plan order; then that enclosure's nodes in plan order; for one node: shared bay, no such bay, not listed |

### Message templates

Each `{placeholder}` stands for a variable part, written as the table
after this one says. Everything else is literal.

| Rule | Template |
|---|---|
| 1 | `Device name {name} is shared by {count} devices` |
| 2 | `Duplicate IP {ip} on {where} (also on {where})` |
| 2 | `Duplicate IP {ip} on {where} (also on {where}); fine if it is an anycast address shared on purpose` |
| 2 | `Interface {port} on {name} has an unreadable IP address: {value}` |
| 3 | `Loopback IP on {name} is unreadable: {value}` |
| 4 | `Interface {port} on {name} has an unreadable MAC address: {value}` |
| 4 | `Duplicate MAC {mac} on {name} (also on {name})` |
| 5 | `Device {name} has no links` |
| 6 | `Subnet {value} is not a valid network: {error}` |
| 6 | `Subnets {cidr} and {cidr} overlap` |
| 7 | `Interface {port} on {name} is a trunk with no VLANs assigned` |
| 8 | `Interface {port} on {name} is a {cage} port, but has a {form} module fitted ({module})` |
| 9 | `The link between {name} and {name} is plugged into a port {name} no longer has; delete the link and draw it again to a port` |
| 10 | `Interface {port} on {name} is {module}, which needs {media_class}, but the cable is {cable}` |
| 10 | `Interface {port} on {name} is {module}, which is not rated for {cable}` |
| 10 | `Interface {port} on {name} is {module}, rated for {reach} m over {cable}, but the run is {length} m` |
| 10 | `The link between {port} on {name} and {port} on {name} joins a {module} end to a {module} end, which drive different media` |
| 10 | `The link between {port} on {name} and {port} on {name} has {standard} at one end and {standard} at the other, which may not interoperate` |
| 10 | `A link from {name} is drawn as {link_type} but its cable is {cable}` |
| 11 | `Server {name}: processors differ; every socket needs the same CPU model` |
| 11 | `Server {name}: DIMMs differ; mixing memory types or sizes is unsupported or slower` |
| 11 | `Server {name}: power supplies differ; redundant PSUs must be the same model` |
| 11 | `Server {name}: {part} is a 1-socket-only processor; fit just one` |
| 11 | `Server {name}: {part} is {tdp} W; this configuration cools at most {max_tdp} W` |
| 11 | `Server {name}: {part} is a drive; this chassis has no drive bays` |
| 11 | `Server {name}: {part} is a {form} drive; this chassis has no {form} bay` |
| 11 | `Server {name}: {part} isn't an NVMe drive; this chassis's {form} bays take NVMe only` |
| 11 | `Server {name}: {part} has no drive form, so it isn't counted against the {forms} bays; remove it and add the drive from the catalog` |
| 11 | `Server {name}: memory is fitted but no processor; DIMMs need a CPU to work` |
| 11 | `Server {name}: {dimms} DIMMs but only {usable} slots work with {cpus} CPU{plural} fitted` |
| 11 | `Server {name}: {dimms} DIMMs don't divide evenly over {cpus} processors` |
| 11 | `Server {name}: {per_cpu} DIMMs per CPU over {channels} memory channels is unbalanced; fit {channels} or {double} per CPU for full bandwidth` |
| 11 | `Server {name}: MRDIMMs run at one DIMM per channel only; fit at most {channels} per CPU` |
| 11 | `Server {name}: two DIMMs per channel: memory runs slower than with one ({mts_2dpc} MT/s instead of {mts_1dpc})` |
| 11 | `Server {name}: two DIMMs per channel: memory runs slower than with one` |
| 12 | `{node} in {bay} of {enclosure} shares the bay with {node}` |
| 12 | `{node} in {bay} of {enclosure}: the {template} has no such bay` |
| 12 | `{node} in {bay} of {enclosure}: the {template} isn't listed for this enclosure` |

| Placeholder | Written as |
|---|---|
| `{name}`, `{port}`, `{node}`, `{enclosure}` | a device's or port's name, quoted (see Quoting) |
| `{where}` | a quoted device name, or `the loopback of ` and a quoted device name |
| `{value}` | the stored text as typed, quoted, with a 40-character limit; for a subnet, its CIDR |
| `{ip}` | the address as Python's `ipaddress` writes it, without its prefix: IPv6 compressed and lower case (`2001:DB8:0:0::1/64` reads `2001:db8::1`), IPv4 as dotted decimal |
| `{mac}` | the later port's MAC text, stripped of surrounding spaces and upper-cased, unquoted but escaped (see Quoting) and cut to 40 |
| `{cidr}` | the subnet as typed, not normalised, not quoted and not escaped (`198.51.100.0/255.255.255.0`) |
| `{error}` | the text of Python's `ipaddress` error, escaped and cut to 160 (see Python formats) |
| `{count}`, `{dimms}`, `{usable}`, `{cpus}`, `{per_cpu}`, `{channels}`, `{double}`, `{tdp}`, `{max_tdp}`, `{mts_1dpc}`, `{mts_2dpc}` | integers, in decimal; `{double}` is twice `{channels}` |
| `{plural}` | `s` unless the number of CPUs is 1, then nothing |
| `{part}` | the component's model, as stored |
| `{form}` in rule 11, `{forms}` | a drive bay form (`2.5in`); `{forms}` is the chassis's bay forms, sorted, joined with ` or ` |
| `{cage}`, `{form}` in rule 8, `{module}` in rule 8 | the port's cage, the module's form and the module's label, each escaped and cut to 40 |
| `{module}` in rule 10 | the module's label: its model, or `model (standard)` when the model is not the standard itself |
| `{standard}` | the module's standard, escaped and cut to 40 |
| `{media_class}` | `twisted-pair copper`, `multimode fiber`, `singlemode fiber`, `a direct-attach copper cable` or `an active optical cable` |
| `{cable}` | the cable's label from the media table (`OM4 multimode (50/125, laser-optimized)`) |
| `{reach}`, `{length}` | metres, in Python's `{:g}` format (see Python formats) |
| `{link_type}` | the link's line style as stored: `ethernet` or `fiber` |
| `{bay}` | the node's bay as stored, escaped and cut to 40, or `no bay` when it is blank |
| `{template}` | the catalog template's label (`Supermicro SBE-610J`) |

In rule 10's two link-ends messages (`The link between {port} on
{name} and ...`), each name is quoted with a 40-character limit, and
each module label and standard is escaped and cut to 40. In a rule 10
cable problem the whole text after `on {name} `, and in rule 11 the
whole advice after `Server {name}: `, is escaped and cut to 160
characters.

### Quoting

A quoted name is written as Python's `shown()` writes it
(`netplanner/persistence/checks.py`):

- in single quotes;
- a `'` inside written `\'`, and a `\` written `\\`;
- control characters, format characters (such as U+202E, but not the
  joiners U+200C and U+200D), line and paragraph separators,
  surrogates, private-use and unassigned code points, and
  blank-looking fillers written as Python escapes (`\n`, `\x1b`,
  `\u202e`); a combining mark is escaped too when it comes first,
  after `/`, `\` or `'`, after an escaped character, or past the
  fourth in a row;
- when the result would be longer than 80 characters (40 for a stored
  value such as an IP), cut in the middle with `…`, never inside an
  escape, the start and the end kept.

An unquoted value (`{mac}`, `{bay}`, `{cage}` and the like) is escaped
the same way, without the quotes or the `\'` and `\\` escapes, and cut
in the middle to its limit.

Every name and value in this corpus is plain printable ASCII without
quotes or backslashes, and well short of the limits, so its quoted form
is just the text in single quotes. The escapes and cuts are specified
here but not yet pinned by a case.

### Python formats

Some message text comes straight from Python, and a port has to write
the same:

- **`{:g}`** for cable reach and run length: at most six significant
  digits, trailing zeros dropped, and an exponent once the number
  reaches 1e+06. `450.5` stays `450.5`, `123456.7` becomes `123457`,
  `1000000` becomes `1e+06` (`validation/cable_run_lengths`).
- **What `ipaddress` reads.** An interface IP or loopback is read by
  `ip_interface`: an address with or without a prefix length, a
  netmask after the slash (`192.0.2.5/255.255.255.0`), IPv4 or IPv6 in
  any spelling, surrounding spaces stripped first. An IPv4 octet with
  a leading zero (`192.0.2.010`) or past 255 is unreadable
  (`validation/ip_address_forms`, `validation/unreadable_ip`).
- **What `IPv4Network` reads.** A subnet is read strictly: a prefix
  length, a netmask or a hostmask after the slash, or a bare address
  as a /32; host bits set, a leading zero, a bad mask and any IPv6
  subnet are invalid (`validation/subnet_forms`,
  `validation/invalid_subnets`,
  `validation/subnets_invalid_and_overlapping`). Subnets are IPv4 only
  until Phase 2 adds IPv6.
- **`ipaddress` error texts**, carried in `{error}`, for example
  `192.0.2.1/24 has host bits set`, `'33' is not a valid netmask`,
  `Expected 4 octets in '2001:db8::'` and
  `Leading zeros are not permitted in '02' in '192.0.02.0'`.
- **Normalised addresses.** A duplicate IP is named in `ipaddress`'s
  form, so two spellings of one address clash and the message shows
  the normal one (`validation/ip_address_forms`).
- **MACs.** A MAC is compared by its twelve hex digits when it is
  readable in one of the forms `is_mac` accepts (`00:11:22:33:44:55`,
  `00-11-...`, `0011.2233.4455`, `0011-2233-4455`, `001122-334455`,
  space-separated, or bare), and by its stripped, upper-cased text when
  it is not. The all-zero placeholder is skipped in any form. The
  message shows the text upper-cased with Python's `str.upper()`
  (`validation/duplicate_macs`, `validation/unreadable_macs`).

### Cases

`clean` has no issues. Every other case is named after the rule it is
about. Some pin a rule that must not fire, and record no issue for it:
a loopback that repeats its own device's port
(`loopback_repeats_own_port`), copper ends of different rates
(`copper_ends_different_rates`), and a run within a module's reach
(`lnk-1` in `cable_rated_on_a_lower_grade`). `duplicate_device_names`,
`subnets_invalid_and_overlapping`, `link_media_order` and
`enclosure_bays` pin the order within their rule.

## `speeds`

```json
{"links": [{"id": "lnk-1", "derived_mbps": 1000, "bandwidth_mbps": 1000, "bandwidth_auto": true}]}
```

| Field | Type | Meaning |
|---|---|---|
| `links` | array | one entry per link, in plan order |
| `id` | string | the link's id |
| `derived_mbps` | number or `null` | `plan.derived_link_speed(link)` on the plan as loaded |
| `bandwidth_mbps` | number or `null` | the link's stored figure after `plan.recompute_auto_link_speeds()` |
| `bandwidth_auto` | boolean | the link's flag after the recompute (it never changes it) |

`derived_mbps` is taken before the recompute. A link with
`bandwidth_auto` true then stores its derived speed, `null` included;
one with `false` keeps its stored figure, so a hand-set speed shows as
kept.

Cases cover the rules in behaviour reference 1.1 to 1.4 that act on a
loaded plan, and 1.6:

- a port's own rate (1.1): modules capping, not raising and supplying
  a port's rate (`modules`), and the rate of a port written before
  `max_speed_mbps` existed, from `speed_mbps_override` or
  `interface_type` (`legacy_port_rates`, hand-written)
- the negotiation rule (1.2): equal and mismatched rates, fractional
  rates (T1, E1), one or both ends unknown, a `0` rate
- a link's derived speed (1.3): ends with no port id (`null` or `""`),
  a port that is gone, a port of the other device (`unresolved_ends`)
- stored figures (1.4): with and without tracking (`stored_figures`),
  and a link with no `bandwidth_auto` key (`missing_bandwidth_auto`,
  hand-written)
- the `terminal` flag not consulted (2.3, `terminal_with_rate`)
- link order (1.6, `link_order`, hand-written)

The rest of 1.4 (the controller, dialogs and undo) and 1.5 (peer
speeds in the interfaces editor) act on edits in the app, not on a
loaded plan, and are not in this area.

## `vlan_legend`

```json
{"vlans": [{"vlan_id": 10, "name": "Servers", "access_interfaces": 1,
            "trunk_interfaces": 0, "native_on": ["sw-a"], "device_names": ["sw-a"]}]}
```

| Field | Type | Meaning |
|---|---|---|
| `vlans` | array | one entry per VLAN, ascending by `vlan_id` |
| `vlan_id` | integer | the VLAN number |
| `name` | string | its name in the plan's VLAN catalog, or `""` |
| `access_interfaces` | integer | ports carrying it untagged |
| `trunk_interfaces` | integer | trunk ports allowing it |
| `native_on` | array of strings | names of the devices whose native VLAN it is, in plan order, one per device |
| `device_names` | array of strings | names of the devices that touch it, in plan order, each name once |

These are the fields of `VlanUsage`. The legend's colour, label and
summary are derived from them (`netplanner/export/vlans.py`) and are not
recorded.

A VLAN appears when a port carries it, when it is the native VLAN of a
device that is on the network, or when the plan's VLAN catalog names
it (then with zero counts if nothing uses it). Terminals carry no VLAN,
and a device whose ports are all terminals has no native VLAN in the
legend (behaviour reference 2.2). A device with no ports at all is on
the network.

## Hand-written inputs

Most inputs are built from the domain classes and written with
`save_project`. A few are plans `save_project` can't write: a file from
before a field existed, or links listed out of plan order. Those are
literal `.netplan` text in `generate.py`, written to `input.netplan`
as they stand:

- `speeds/link_order`
- `speeds/legacy_port_rates`
- `speeds/missing_bandwidth_auto`

## Planned: refused input

The later fuzzing work (ROADMAP 1.2) adds inputs the loader must
refuse, in an area of their own:

```
refused/<case>/input.netplan   the input, not necessarily valid JSON
refused/<case>/expected.json   {"error": "<kind>", "reason": "<text>"}
```

`error` names the kind of failure with a neutral label that a port
maps its own errors to (`unreadable_plan` for a file that can't be
read as a plan, for example), and `reason` is the loader's explanation
without the file path. `load_project`'s full message names the path the
file was read from, which differs on every machine. No such cases exist
yet.

## Regenerating

```bash
uv run python tests/conformance/generate.py
```

This deletes each area directory and writes every case again from the
definitions in `generate.py`, with `\n` line ends on every platform.
Commit the result, and review the diff of each `expected.json`: a
changed result is a change in behaviour.

To add a case, add a builder function for its plan, or literal
`.netplan` text, and list it in its area in `AREAS`. Give every object
a literal id. To mark a quirk tracked by an issue, list it as
`Known(case, <issue number>, "<note>")`. A new validation message needs
its template in `MESSAGE_TEMPLATES` and in the table above. Then
regenerate.

`tests/test_conformance.py` runs every case, checks the layout, the
message templates and the comparison rules, and runs the generator into
a temporary directory to check that the committed files are byte for
byte what it writes.
