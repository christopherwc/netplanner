# Conformance corpus

Language-neutral fixtures that pin what NetPlanner computes from a plan.
Each case is an input `.netplan` file and the result the Python app
gives for it. A reimplementation (the Phase 2 Go app, see
[ROADMAP.md](../../ROADMAP.md) 1.2) passes the corpus when it reads
every `input.netplan` and computes every `expected.json`, and draws
the exports as the [`exports`](#exports) section says. Reading the
files needs no Python.

The rules behind the speeds, VLAN legend and config sync results are
written out in
[docs/behaviour-reference.md](../../docs/behaviour-reference.md)
(sections 1, 2 and 4). The validation rules are stated in this README's
[`validation`](#validation) section. The `.netplan` format is specified
by `netplanner/schemas/netplan-v1.schema.json`.

## Layout

```
tests/conformance/
  README.md          this specification
  generate.py        the case definitions; writes every file below
  __init__.py        makes generate.py importable by the runner
  .gitattributes     keeps text here at \n line ends; PNG and PDF binary
  <area>/<case>/
    input.netplan    the plan
    expected.json    the result for <area>
  exports/<case>/
    input.netplan    the plan
    expected.json    the export options
    expected.png     the PNG export
    expected.pdf     the PDF export
```

The four root files are required, and no other file may sit beside
them. `<area>` is one of the areas below. `<case>` is a lower-case name
with underscores that says what the case is about. Every case directory
holds exactly those two files, or in `exports` those four, and no other
directory may appear under
`tests/conformance/` except `__pycache__`, which Python creates when
the runner imports `generate.py` and which is ignored.
`tests/test_conformance.py` fails on an unknown area, a missing or
extra file.

Areas in this corpus:

| Area | Result of | Since |
|---|---|---|
| `validation` | `netplanner.app.validation.validate(plan)` | now |
| `speeds` | `NetworkPlan.derived_link_speed` and `recompute_auto_link_speeds` | now |
| `vlan_legend` | `netplanner.export.vlans.plan_vlan_usage(plan)` | now |
| `config_sync` | Sync interfaces from a device's config, per vendor | now |
| `exports` | `export_png` and `export_pdf` (`netplanner/export/`) | now |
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
  port, link, VLAN, subnet, component, config, site, text box and
  underlay) is a fixed, readable string such as `dev-a`, `if-a1` or
  `lnk-1`, and results quote those ids exactly. Nothing is generated at random, so the files are identical
  on every run. The one exception is a port a config sync adds, which
  the app gives a random id: its `id` is recorded as `null` (see
  [`config_sync`](#config_sync)).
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
input needs nothing but the file. The speeds, VLAN legend, config sync
and exports areas need no catalog: the exports' enclosure has no
template, so its card counts its nodes without a bay total.

### `known_difference` and `issue`

A case may carry two more top-level fields in its `expected.json`:

```json
"known_difference": "<what is odd about the recorded result>",
"issue": 316
```

They mark a result that is a quirk tracked by the GitHub issue named
by `issue`: behaviour that may change, in both implementations at
once, when that issue is decided. Until then the recorded result is
today's, and a port must match it like any other. The two fields always
come together and are not part of the area's result.

No case carries them now: the last three, #312, #315 and #316, were
fixed and their cases regenerated. A new one is listed here as a row
`` | `<area>/<case>` | #<issue> | `` under a `| Case | Issue |` header.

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

### Rules

What each rule checks, as `netplanner/app/validation.py` does it today.
"Stripped" means Python's `str.strip()`, which removes all Unicode
whitespace (a no-break space and an em space included), not only ASCII
spaces.

1. **Duplicate device names** (warning). Names are compared by
   `device_name_key`: Unicode NFKC normalisation, then stripped, then
   `casefold()`. So `SW-A`, `sw-a`, fullwidth `sw-a` and a padded
   `sw-a` all clash. A name whose key is empty (blank, or only
   whitespace) is skipped. Every device in a group of two or more gets
   an issue quoting its own name as stored, with the group's size.
2. **Duplicate and unreadable IPs.** A port's IP is stripped; an empty
   one is skipped. One that `ip_interface` can't read is an error. The
   others, and each device's readable loopback, are compared by
   address, without the prefix length. An address seen before is an
   error naming where it was first seen, except: two loopbacks are a
   **warning** (an anycast address may be shared on purpose), and a
   loopback that repeats a port of its own device is no issue. An
   unreadable loopback is left to rule 3.
3. **Unreadable loopbacks** (error). A loopback is stripped; an empty
   one is skipped.
4. **Unreadable and duplicate MACs** (warning). A MAC is stripped and
   upper-cased; an empty one, and the all-zero placeholder in any
   readable form, are skipped. One that isn't a MAC is reported. A
   readable MAC is compared by its twelve digits, an unreadable one by
   its text, and a repeat names the device where it was first seen.
5. **Isolated devices** (warning): a device with no links.
6. **Invalid and overlapping subnets** (error). A subnet is read with
   `IPv4Network`, strictly; one that can't be read is an error. Every
   pair of valid subnets that share an address is an error, identical
   subnets included.
7. **Empty trunks** (warning): a port in trunk mode with no VLANs,
   whether or not it is a terminal.
8. **Module fit** (warning): a fitted module whose form the port's cage
   doesn't take, by the cage table. A port with no cage, or a cage the
   table doesn't list, takes any module.
9. **Link ports** (error): a link end that names a port id its own
   device doesn't have. An end with no port id is not checked.
10. **Link media.** An end's PHY is its fitted module, or for an `RJ45`
    port without one, the built-in BASE-T PHY of the port's rate; an
    end with neither, or with no port, is skipped. With a cable from the
    media table, each known end is checked (warning): the cable's class
    must be the PHY's media, the PHY must state a reach on that grade or
    a lower one of the same class, and the length, when given, must not
    exceed it. When both ends are known (warning): different media, or
    for media other than copper, different standards. Finally (info): a
    link drawn as `ethernet` or `fiber` whose cable is the other line
    style. The two-ends and drawn-media issues name the link's A device.
11. **Server hardware** (warning): for a device with components whose
    `manufacturer/device_model` is a catalog template with hardware, the
    advice `compatibility_warnings` gives
    (`netplanner/domain/catalog/hardware.py`).
12. **Enclosure bays.** Nodes are grouped by `enclosure_id`, for each
    enclosure that is a device in the plan. Bays compare as stored, so
    two nodes with an empty bay share it (error). When the enclosure
    has a catalog template: a bay it doesn't list, an empty bay
    included, is an error, and a node whose own template doesn't list
    the enclosure's model in its `fits` is a warning.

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
| `{bay}` | the node's bay as stored, escaped and cut to 40; `no bay` only when it is the empty string (a bay of `' '` prints the space) |
| `{template}` | in `has no such bay`, the enclosure's catalog template label (`Supermicro SBE-610J`); in `isn't listed for this enclosure`, the node's own template label (`Lenovo ThinkSystem SD535 V3 (Standard Air Cooled)`) |

In rule 10's two link-ends messages (`The link between {port} on
{name} and ...`), each name is quoted with a 40-character limit, and
each module label and standard is escaped and cut to 40. In a rule 10
cable problem the whole text after `on {name} `, and in rule 11 the
whole advice after `Server {name}: `, is escaped and cut to 160
characters.

### Quoting

A quoted name is written as Python's `shown()` writes it
(`netplanner/persistence/checks.py`): in single quotes, with a `'`
inside written `\'` and a `\` written `\\`. `shown()` also escapes
control, format and other invisible characters, and cuts a long result
in the middle with an ellipsis. An unquoted value (`{mac}`, `{bay}`,
`{cage}` and the like) goes through the same escaping and cut, without
the quotes.

This README does not specify those escapes and cuts, and the corpus
avoids them: every name and value here is free of quotes, backslashes,
control and format characters, and well short of the limits (80
characters for a name, 40 for a stored value, 160 for a cable problem
or server advice), so its quoted form is the text as stored in single
quotes. The one non-ASCII case, `duplicate_device_names_normalised`,
uses fullwidth letters, a no-break space and an em space, which
`shown()` leaves as they are.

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
`duplicate_device_names_normalised` pins rule 1's name key: NFKC,
Unicode whitespace stripped, case folded, blank keys skipped. Its
non-ASCII names are written as `\u` escapes in both JSON files, so
the files themselves are ASCII.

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
| `device_names` | array of strings | names of the devices that touch it, in plan order, one per device (two devices that share a name are both listed) |

These are the fields of `VlanUsage`. The legend's colour, label and
summary are derived from them (`netplanner/export/vlans.py`) and are not
recorded.

A VLAN appears when a port carries it, when it is the native VLAN of a
device that is on the network, or when the plan's VLAN catalog names
it (then with zero counts if nothing uses it). Terminals carry no VLAN,
and a device whose ports are all terminals has no native VLAN in the
legend (behaviour reference 2.2). A device with no ports at all is on
the network.

## `config_sync`

```json
{"parsed": [{"name": "GigabitEthernet0/0", "ip_address": "192.0.2.1/24",
             "vlan_mode": null, "access_vlan": null, "trunk_vlans": [],
             "trunk_vlans_stated": true}],
 "outcome": {"applied": 1, "terminals": [], "ambiguous": []},
 "interfaces": [{"id": "if-1", "name": "Gig0/0", "ip_address": "192.0.2.1/24",
                 "mac_address": "00:00:00:00:00:00", "subnet_id": null,
                 "vlan_mode": "access", "access_vlan": 1, "trunk_vlans": [],
                 "max_speed_mbps": 1000, "terminal": false, "cage": null,
                 "transceiver": null}]}
```

Each case's plan holds one device with one config in its `configs`,
with the config's `config_format` (`cisco_ios`, `ubiquiti`, `mikrotik`
or `text`) and text. The result is what Sync interfaces in the device
properties dialog does with that config (behaviour reference 4.4):

1. `parse_interfaces(content, config_format)`
   (`netplanner/domain/config_interfaces.py`).
2. If that yields nothing, the dialog says no interface configuration
   was recognised and changes nothing: `outcome` is `null` and
   `interfaces` are the device's ports as loaded.
3. Otherwise `sync_outcome(ports, parsed)` and
   `mirror_interfaces(ports, parsed)` on the device's ports, the two
   calls `apply_parsed_interfaces` makes on the dialog's rows.

| Field | Type | Meaning |
|---|---|---|
| `parsed` | array | one entry per `ParsedInterface`, in the parser's order |
| `parsed[].name` | string | the interface name as the parser emits it (behaviour reference 4.3) |
| `parsed[].ip_address` | string or `null` | the address in `A/prefix` form, or `null` when the config states none |
| `parsed[].vlan_mode` | `"access"`, `"trunk"` or `null` | `null` leaves the port's VLAN fields as they are |
| `parsed[].access_vlan` | integer or `null` | |
| `parsed[].trunk_vlans` | array of integers | in the order the parser gives them |
| `parsed[].trunk_vlans_stated` | boolean | `false` when a trunk's config gives no finite list, so the port's list is kept (#189) |
| `outcome` | object or `null` | `sync_outcome`'s result, or `null` when nothing was parsed |
| `outcome.applied` | integer | parsed entries applied, matched or added |
| `outcome.terminals` | array of strings | names of the terminals left unchanged, in the order first matched (#193); a name already listed isn't listed again, so two terminals that share a name appear once |
| `outcome.ambiguous` | array | `{"name": ..., "ports": [...]}` per parsed name left out because it could mean several ports, each parsed name once, at its first occurrence (#187); `ports` as below |
| `interfaces` | array | the device's ports after the sync, in order, every field of `Interface` |

**Which ports `ambiguous` lists.** Of the ports that share the parsed
name's match key: when two or more are named exactly as the config
writes it (ignoring case and surrounding spaces), those ports; when
fewer are, all of them. From that set, terminals are left out, and the
rest are listed by name in port order. An entry is ambiguous only when
two or more remain (`cisco_shared_keys`: `GigabitEthernet0/8` lists two
ports of three sharing its key, leaving out a terminal, and `Gi0/10`
lists the two exactly named network ports, leaving out an exactly named
terminal and a port named otherwise).

**`parsed`, per vendor.**

| Vendor | Order of `parsed` | `access_vlan` on a trunk |
|---|---|---|
| Cisco IOS | one entry per interface block, in file order; a name given in two blocks gives two entries | the block's last valid `switchport access vlan`, if any, though a trunk doesn't use it |
| MikroTik | each name once, in the order a line first notes it (a line the parser skips doesn't note it) | always `null`, even when the port has a `pvid` |
| Ubiquiti | each name once, in the order it first keeps an address (a line whose address is skipped doesn't place it) | no VLAN fields: `vlan_mode` and `access_vlan` are `null`, `trunk_vlans` empty |
| Plain text | nothing parsed | - |

An entry of `interfaces` has the fields a port has in `input.netplan`
(`name`, `ip_address`, `mac_address`, `subnet_id`, `vlan_mode`,
`access_vlan`, `trunk_vlans`, `max_speed_mbps`, `terminal`, `cage`,
`transceiver`, `id`), written the same way. A port the sync added gets
an id made up on the spot, so its `id` is recorded as `null`; every
other port keeps its own id.

The dialog runs the sync on the ports its table gives back
(`result_interfaces` in `netplanner/gui/dialogs.py`), not on the plan's
own records, and that rebuild changes some fields:

- it drops `subnet_id`;
- it strips names and IPs, and fills an empty MAC with zeros;
- a terminal comes back as its name and id only, with no rate;
- a trunk's VLAN list is read back from the cell, so a repeated VLAN
  is listed once and a VLAN outside 1-4094 is dropped;
- the VLAN field a port's mode doesn't use (the access VLAN of a trunk,
  the list of an access port) is the one the port had when the dialog
  opened, not the table's;
- it refuses to sync while a row has no name or a VLAN cell can't be
  read, but doesn't check IP or MAC cells.

The ports in these cases are ones that rebuild gives back unchanged:
unpadded names, valid IPs and MACs, no subnet, terminals with no IP,
VLAN or rate, trunk lists without repeats, and no cage or module. Sync
never changes the unused VLAN field of an existing port, and a port it
adds has the defaults. So the recorded result is the dialog's too; no
case depends on a difference between the two.

No parser reads descriptions, `shutdown` or `disable`, MTU, speed or
duplex: `ParsedInterface` has no such fields. The cases include those
lines to show that they change nothing. Ubiquiti syncs addresses only,
and plain text parses nothing.

### Cases

Per vendor, the cases cover the rules of behaviour reference 4.1 to
4.3, apart from those listed after the cases:

- **Cisco IOS.** `cisco_addresses`: a netmask, IOS-XR's `ipv4 address`
  with a `/prefix` or a netmask, and the lines skipped (a `secondary`,
  a wildcard mask, a network or broadcast address, a leading zero,
  `dhcp`), a later primary replacing an earlier one, and an entry with
  no address leaving the port's. `cisco_vlans`: access VLANs, allowed
  lists with ranges in written order, `add` and `remove`, `all`,
  `except`, `none`, `switchport mode trunk` alone, a list naming no
  VLAN, clipping to 1-4094, an access VLAN out of range,
  `switchport mode access` alone, an empty `add` (which sorts a stated
  list) and, on an access port of its own, `allowed vlan` with nothing
  after it. `cisco_name_forms`:
  a short and a long form of every family in the prefix table, IOS-XE and
  IOS-XR spellings, `int Gi 0/1`, `interface Vlan 10`, `interface
  preconfigure`, and three that don't match: IOS-XR's `Fi` against
  `FiftyGigE`, `Tw` (TwoGigabitEthernet) against
  `TwentyFiveGigabitEthernet`, and `Gigabit0/9`, where a letter follows
  `gig`. `cisco_shared_keys`: ports sharing a match key, decided by the
  exact name, by the only network port among all of them or among the
  exactly named ones, as a terminal match, or ambiguous.
  `cisco_exact_names_all_terminals`: the exactly named ports are all
  terminals, a terminal match that leaves the network port sharing the
  key alone (#315). `cisco_terminals`, `cisco_new_ports` (loopbacks, SVIs,
  tunnels, sub-interfaces, a name given twice), `cisco_skipped_lines`
  (range and list blocks, lines outside a block, a `!` at column 0 and
  an indented one, a doubled space where the line would otherwise win) and `cisco_nothing_recognised`.
- **Ubiquiti.** `ubiquiti_set_form` (quoted and unquoted addresses, the
  first address kept, `dhcp`, IPv6 and malformed values skipped, `vif`,
  loopback, and OpenVPN `local-address` bare, with a subnet mask, with
  a rejected mask, and in server mode), `ubiquiti_brace_form` (nested
  blocks that name no interface, each with a valid address ahead of the
  interface's own, a `vif` inside a `vif`, an interface block outside
  `interfaces`, an `interfaces {` at column 0 starting again after a
  block left open, an `address` inside an OpenVPN block, a trailing
  `;`), `ubiquiti_mixed_forms` (the first address in the file wins
  across both forms; a name's place is where it first keeps one) and
  `ubiquiti_name_matching`. `ubiquiti_set_form` also has a set line
  whose type is capitalised, which doesn't match.
- **MikroTik.** `mikrotik_addresses` (`disabled=yes` and
  `disabled=true`, `set` and `remove` lines that would change the
  result if read, the first address kept, the `add` prefix test that
  reads `addx`, continuation lines, an even run of backslashes and a
  comment or blank line ending one, v7 slash paths and one-line
  commands, a one-line command chained with `;`, an indented path line,
  quoted values), `mikrotik_vlans` (`pvid`, `tagged` and `untagged` with
  ranges, VLAN interfaces, invalid IDs and their precedence, a
  `[ find ... ]` selector), `mikrotik_name_matching` and
  `mikrotik_disabled_entries` (a disabled entry on every path, none
  of which changes a port, beside enabled ones, `disabled=no` and a
  comment with an escaped quote, #316) and `mikrotik_entry_state`
  (later `set`, `enable`, `disable` and `remove` lines on bridge ports,
  the last one counting, `bridge=` and `disabled=` selector filters, a
  `comment=` filter left alone, a quoted `]` in a selector,
  an entry moved to another port, and a port out of the bridge losing
  its bridge VLANs but keeping a VLAN interface, #322).
- **Plain text.** `text`: a Cisco config attached as plain text parses
  nothing.

Not in the corpus:

- the parser limits (`MAX_INTERFACES` and the VLAN budgets), the
  Ubiquiti depth limit and MikroTik's 64 KiB joined line: a case for
  them would be megabytes;
- Python's `int()` leniency in VLAN lists (`10 - 12`, `1_0`);
- MikroTik's stripping of an unpaired quote;
- Ubiquiti's `pppoe` and `wwan`, which aren't interface types; an
  OpenVPN bare `local-address` turned into `A/prefix` by a later mask;
  and a `local-address` block left open at the end of a fragment;
- the 800G family (#282), which has no match-key family yet.

## `exports`

```json
{"vlan_filter": [10]}
```

| Field | Type | Meaning |
|---|---|---|
| `vlan_filter` | array of integers, or `null` | the VLANs the export highlights, as the app passes its VLAN panel's filter (`controller.vlan_filter`); `null` for no filter. Never an empty array: an empty filter exports as no filter, so it is written `null` (`Exported` in `generate.py` refuses an empty one, and the runner refuses `[]`) |

`expected.json` here holds the case's export options, not a result:
each case is exported with
`export_png(plan, path, vlan_filter)` and
`export_pdf(plan, path, vlan_filter)`
(`netplanner/export/png_exporter.py`, `pdf_exporter.py`), the filter
as a set, and the results are `expected.png` and `expected.pdf`. Both
are drawn from one scene (`build_scene` in
`netplanner/export/renderer.py`), so the two show the same layout.

| Case | Draws |
|---|---|
| `cards_and_links` | a router card with a model line, loopback, config line and notes cut after three lines; a planned switch (grey stripes) with more ports than a card shows, VLAN chips and a native VLAN; a broken firewall (red and black stripes) with a terminal port; an enclosure with its node count and a server in a bay, with its hardware line; every link style (Ethernet, fiber, serial, WAN, wireless), two parallel pairs, link labels and port labels, and a link to a device with no port |
| `sites_text_and_underlay` | two sites, one with two lines of notes; three text boxes: bold and coloured, wrapped with a line break, and empty; a faded 16 x 12 underlay stretched behind everything, which sets the page's edges |
| `vlan_filter` | a plan using VLANs 10, 20 and 30 on access and trunk ports, exported with `vlan_filter` `[10]`: cards and ports that carry none of the filter's VLANs are drawn muted |

### What a port matches

**The PDF: its pages, and each page's drawing operators.** The runner
reads both files with a small PDF reader of its own
(`pdf_pages` in `tests/test_conformance.py`, using `zlib` and
`base64` only) and compares, in order:

1. the number of pages (one);
2. each page's `/MediaBox`, its own or the nearest up its `/Parent`
   chain;
3. each page's content streams, decoded (`/ASCII85Decode` and
   `/FlateDecode`, whichever are listed), joined with a line feed, and
   split into operators with their operands, compared operator by
   operator. Numbers compare by value (`.5` is `0.5`), strings by their
   bytes after PDF's escapes (an unescaped CR or CR LF in a string reads
   as LF), names exactly.

The reader follows indirect references, a stream's `/Length` included,
and takes `/Resources` from the page's `/Parent` chain when the page has
none. It refuses, rather than skips, what it doesn't read: another
filter, an inline image, a form XObject, an image with `/DecodeParms`.

Three kinds of operand are names of the page's resources, which the
writer chooses and the reader resolves, so they are replaced before
comparing:

| Operator | In the file | Compared as |
|---|---|---|
| `Tf` | a font resource (`/F1`) | its `/BaseFont` and its `/Encoding` (`/Helvetica-Bold`, `/WinAnsiEncoding`); an encoding dictionary by its entries, `/Differences` included |
| `gs` | a graphics state resource (`/gRLs0`) | its entries, sorted, without `/Type` (`/CA 0.45`) |
| `Do` | an image resource (`/FormXob.` and a digest of its pixels) | `/Image1`, `/Image2`, ... in order of first use on the page, and the image itself, below |

**Images are compared.** The PDF exporter draws its own copy of an
underlay (faded by `faded_underlay`, at the picture's own size), so the
PNG golden doesn't cover it. For each `Do`, the runner compares the
image's `/Width`, `/Height`, `/ColorSpace` and `/BitsPerComponent`, its
`/SMask` the same way when it has one, and the SHA-256 of its samples
after decoding its filters. A changed underlay fails the case. In
`sites_text_and_underlay` the image is 16 x 12, `/DeviceRGB`, 8 bits,
no mask. To match it, a port embeds the stored picture at its own size,
opaque RGB, faded toward the page colour by the underlay's opacity as
`faded_underlay` (`netplanner/export/underlays.py`) does, and lets the
PDF viewer scale it.

Nothing else in the file is compared: not the object numbers, the
cross-reference table, the document information (dates, producer), the
document id, the stream encodings or the resource dictionaries beyond
what the three operators above name.

The PDF is written in reportlab's invariant mode
(`reportlab.rl_config.invariant = 1`, set by `pdf_invariant()` in
`generate.py` and restored after), so its date is fixed at
2000-01-01 and the file holds nothing from the machine that wrote it;
the runner checks that. Exported again, the file is the same bytes.

The operators are reportlab's, with its habits, all of which are in
the stream and compared: a `1 0 0 1 0 0 cm` first; text set up in an
empty `BT ... Tf ... TL ET` before the text object that uses it; a
`T*` after every `Tj`; an `n` before each path; the stroke colour set
again before each stripe line. The fonts are the standard 14
(Helvetica, Helvetica-Bold, Helvetica-Oblique), not embedded, and text
is positioned with `Tm`, so a string's place does not depend on font
metrics, though centred and right-aligned text is placed with
reportlab's Helvetica widths. A port that writes its PDFs another way
won't match this operator for operator, and isn't expected to: what
it should match is the drawing those operators make. That is the page
size; each string, with its font, size, colour and position; and each
path, with its points, line width, dash and colours, in the same
order. This corpus doesn't check a port at that level; the
operator list is the reference to check it against.

**The PNG: pixel for pixel, within a tolerance.** The runner opens both
PNGs with Pillow, requires both to be RGB (the exporter writes RGB; any
other mode fails rather than being converted) and the same size. A
pixel differs when any of its channels differs by more than the
threshold, and the share of pixels that differ must not pass the cap:
that threshold and cap are the image-diff tolerance ROADMAP 1.2 asks
for. Today the tolerance is a threshold of 0 and a cap of 0: every
pixel the same. It is measured, not guessed: the exports are
byte-identical run to run, across hash seeds, on Linux with Python
3.12, 3.13 and 3.14, with the Pillow pinned in `uv.lock` and the
FreeType its wheel bundles. CI's test matrix (Linux, Python 3.12 to
3.15) confirms it on every run. If CI ever disagrees, the threshold
and cap are loosened to values measured from the difference it
reports, never guessed. On a failure the message gives the number of
differing pixels, the largest channel difference and the box around
them.

The PNG depends on the libraries pinned in `uv.lock`: text is Pillow's
built-in default font (`ImageFont.load_default()`, rendered by FreeType
with Pillow's basic layout), shapes are Pillow's own drawing, at twice
the size, shrunk with Lanczos. A Pillow or FreeType update may move
text by a pixel; when the runner then fails, regenerate and review the
images by eye. A port is not expected to match the pixels: it has
another font rasteriser and other antialiasing. It should match the
PNG's size exactly, which is the PDF's `/MediaBox` with each side cut
to a whole number (`_export_png_impl`), and beyond that draw the
picture the PDF's operators describe; the PNG is the visual reference
for how it looks.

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
changed result is a change in behaviour. It writes the exports'
`expected.png` and `expected.pdf` too; look at a changed image before
committing it.

To add a case, add a builder function for its plan, or literal
`.netplan` text, and list it in its area in `AREAS`. Give every object
a literal id. To mark a quirk tracked by an issue, list it as
`Known(case, <issue number>, "<note>")`. A new validation message needs
its template in `MESSAGE_TEMPLATES` and in the table above. Then
regenerate.

`tests/test_conformance.py` runs every case, checks the layout, the
message templates and the comparison rules, and runs the generator into
a temporary directory to check that the committed files are what it
writes: byte for byte, except `expected.png` and `expected.pdf`, which
it compares as the [`exports`](#exports) section says. Their bytes are
the same on every run with the libraries in `uv.lock`, but would change
with a Pillow or reportlab update that draws the same picture (a new
`zlib` level, renamed resources); comparing them as the runner does
means such an update needs no regenerating.
