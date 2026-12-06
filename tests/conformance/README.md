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
  <area>/<case>/
    input.netplan    the plan, as save_project writes it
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

- **JSON.** `expected.json` is UTF-8 JSON, written with sorted keys,
  an indent of 2 and a final newline. Compare results as parsed JSON,
  not as text.
- **Numbers.** Rates are JSON numbers in Mbps, compared by value:
  `1000` and `1000.0` are the same rate. A whole rate is written
  without a fraction (`1000`), a fractional one in Python's shortest
  round-trip form (`1.544`, `2.048`, `0.0096`). `null` means unknown,
  never `0`; `0` is a rate.
- **Ids are literal.** Every id in an input (the plan, each device,
  port, link, VLAN, subnet and component) is a fixed, readable string
  such as `dev-a`, `if-a1` or `lnk-1`, and results quote those ids
  exactly. Nothing is generated at random, so the files are identical
  on every run.
- **Link order.** "Plan order" for links is the order
  `NetworkPlan.links` returns (behaviour reference 1.6). A file written
  by `save_project` lists its links in that order, so a reader may take
  the order from the file's `links` array; the runner checks that this
  holds for every case.
- **The catalog is part of the fixture.** Validation looks templates up
  by `manufacturer/device_model` (server parts, enclosure bays) and
  cable media by key in the shipped catalog,
  `netplanner/domain/catalog/*.json`. Those cases need the same catalog
  entries. Fitted modules are not looked up: the plan carries each
  module's whole record.
- **Synthetic data only.** Names such as `sw-a` and `rtr-1`,
  documentation-range addresses (192.0.2.0/24, 198.51.100.0/24,
  203.0.113.0/24, 2001:db8::/32) and locally administered MACs
  (`02:00:00:00:00:01`). No real configs, hostnames or credentials.
  Names are plain ASCII, so the quoting validation messages apply to a
  name (`'sw-a'`) is just a pair of single quotes.

### `known_difference`

A case may carry a top-level field in its `expected.json`:

```json
"known_difference": "<what is wrong with the recorded result>"
```

It marks a result that is a known bug in the Python app. The recorded
result is still what Python gives today, and the Python runner still
checks it, so a fix shows up as a deliberate change to the case. A
reimplementation must **not** reproduce it: it reports such a case as a
known difference instead of comparing it. The text says what is wrong
and what a correct result would do. The field is not part of the
area's result.

## `validation`

```json
{"issues": [{"severity": "error", "message": "...", "device_id": "dev-a"}]}
```

| Field | Type | Meaning |
|---|---|---|
| `issues` | array | every issue `validate(plan)` returns, in its order |
| `severity` | string | `"error"`, `"warning"` or `"info"` |
| `message` | string | the message, exactly |
| `device_id` | string or `null` | the device the issue is about; `null` for a subnet issue |

**Order.** `validate` runs its checks in a fixed order and lists each
check's issues in turn, so the order of `issues` is the rule order
below, then the order within the rule:

1. duplicate device names
2. duplicate IPs (and unreadable interface IPs)
3. unreadable loopback IPs
4. duplicate MACs
5. isolated devices
6. overlapping subnets (and invalid subnets)
7. empty trunks
8. module fit
9. link ports
10. link media: cable problems per end, mismatched ends, drawn-vs-cable media
11. server hardware
12. enclosure bays

Within a rule, devices, ports, links and subnets are visited in plan
order; the docstrings in `netplanner/app/validation.py` give the
details (overlapping pairs, for instance, are listed earlier subnet
first).

Most cases link their devices to each other, so the only issues a case
records are from the check it is about.

**Python text in messages.** An invalid subnet's message ends with the
text of Python's `ipaddress` error (`192.0.2.1/24 has host bits set`).
A port has to produce the same text for those inputs. Subnets are IPv4
only, so an IPv6 subnet is reported as invalid; IPv6 is a Phase 2
feature.

Cases: `clean` has no issues. Every other case is named after the
rule it is about. Some pin a rule that must not fire, and record no
issue for it: a loopback that repeats its own device's port
(`loopback_repeats_own_port`), copper ends of different rates
(`copper_ends_different_rates`), and a run within a module's reach
(`lnk-1` in `cable_rated_on_a_lower_grade`).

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
`bandwidth_auto` true then stores its derived speed; one with `false`
keeps its stored figure, so a hand-set speed shows as kept.

Cases cover each rule in behaviour reference sections 1.1 to 1.4 and
1.6: equal and mismatched rates, fractional rates (T1, E1), one or both
ends unknown, a `0` rate, modules capping, not raising and supplying a
port's rate, ends that don't resolve to a port (no id, `""`, a port that
is gone, a port of the other device), stored figures with and without
tracking, a terminal with a rate, and link order.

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
| `native_on` | array of strings | names of the devices whose native VLAN it is, in plan order |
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

## Planned: refused input

The later fuzzing work (ROADMAP 1.2) adds inputs the loader must
refuse, in an area of their own:

```
refused/<case>/input.netplan   the input, not necessarily valid JSON
refused/<case>/expected.json   {"error": "<kind>", "reason": "<text>"}
```

`error` names the kind of failure with a neutral label that a port
maps its own errors to (`unreadable_plan` for a file that can't be
read as a plan, for example), and `reason` is the loader's
explanation without the file path. `load_project`'s full message names
the path the file was read from, which differs on every machine. No
such cases exist yet.

## Regenerating

```bash
uv run python tests/conformance/generate.py
```

This deletes each area directory and writes every case again from the
definitions in `generate.py`. Commit the result, and review the diff of
each `expected.json`: a changed result is a change in behaviour.

To add a case, add a builder function for its plan and list it in its
area in `AREAS`. Give every object a literal id. To record a known bug,
list it as `(builder, "known difference text")`. Then regenerate.

`tests/test_conformance.py` runs every case, checks the layout, and
runs the generator into a temporary directory to check that the
committed files are byte for byte what it writes.
