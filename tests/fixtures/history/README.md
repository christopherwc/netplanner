# Format history fixtures

One file for each shape a `.netplan` file has had, and one `plans.db`
sample for each database schema. Each was written by the build of its
day, with synthetic content: documentation IP ranges
(192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), placeholder names,
readable made-up ids, and no secrets. Every later build must still open
all of them. `tests/test_format_history.py` checks that each opens with
the content it was saved with and the defaults the loader fills in for
fields it predates.

There are no tagged releases, so "a release" here means each on-disk
format the code has written and still reads, found from the git history
of `netplanner/domain/entities.py` and `netplanner/persistence/`.

## The rule

**Never edit or delete a fixture here.** Each one is the record of
something a past build wrote. `MANIFEST.sha256` holds the digest of
each, and the tests fail if one changes, disappears, or is added
without a digest.

Add a new fixture instead, when:

- `FORMAT_VERSION` changes (`netplanner/persistence/project_file.py`),
- a field is added, renamed, removed or changes shape in what
  `save_project` writes, or
- a column or table is added to the database (`netplanner/persistence/db.py`,
  including each new `_ADDED_COLUMNS` entry).

The tests fail on:

- a format version with no fixture;
- a change to what `save_project` writes: the newest `.netplan` fixture
  (by the date in its name), loaded and saved again, must come back byte
  for byte;
- an `_ADDED_COLUMNS` entry with no sample from just before it: each
  entry is mapped, in `SAMPLE_BEFORE_COLUMN` in the test, to a sample
  that lacks that column and has every earlier entry's;
- a table or column no sample has.

## The `.netplan` files

All are format version 1. Each is listed with the build that wrote it
and the commits it stands for. A later shape only adds fields, so the
scaffold file covers every field being absent and the hardware and
optics file every field being present; the files in between pin the
shapes the loader converts.

| File | Written by | Stands for | What it exercises |
|---|---|---|---|
| `v1-unversioned.netplan` | 99e6573, `version` key removed | no commit: every build in git wrote `version`, but the loader documents and accepts a file without one | opens as version 1; scaffold-shaped devices, ports and a link |
| `v1-2026-08-19-scaffold.netplan` | 99e6573 | 99e6573 to the parent of 869122f | sites with only a name and notes; ports with only a name, IP and subnet; no status, VLAN fields, MAC or rate; no `bandwidth_auto`, `textboxes` or `underlays` |
| `v1-2026-08-26-media-class.netplan` | 67f606a | a787f63 to 67f606a (the parent of 0737e92); files from 869122f on hold a subset of these fields | `interface_type` with `speed_mbps_override` and `type_label_override` instead of a rate; a repeated trunk VLAN; status, configs (with their `source_path`, not yet stripped), text boxes |
| `v1-2026-08-27-rate-beside-class.netplan` | 0737e92 | 0737e92 only | `max_speed_mbps` beside `interface_type`: the stated rate wins |
| `v1-2026-08-27-stated-rate.netplan` | 38a41d1 | 3c8613c to 38a41d1 (the parent of f22f252); `underlays` from 23e51e7 | a stated rate and no media class; underlays; an exported config with `source_path` null |
| `v1-2026-11-26-hardware-and-optics.netplan` | ab30dd4 (main, 2026-12-05) | d5189df and f15a6ce on; fractional rates from 5efdae2 | what that shape added: terminal ports, a cage and module, server parts, an enclosure and bay, link cable and length; and kilobit rates |

`../netplan/legacy-ports.netplan` pins the media-class port rates too,
and `../netplan/maximal.netplan` and `minimal.netplan` follow the current
schema for `tests/test_netplan_schema.py`; those may change with it,
these don't.

## The `plans.db` samples

The schema has changed once: `plans.saved_at` (519a8fc, #213). The
`devices` and `links` tables are as the scaffold made them. What the
JSON columns hold changed with the file format above, and `meta` gained
`textboxes` (7c0d40a), `underlays` (23e51e7) and `device_order` and
`link_order` (e5917ad, #123).

| File | Schema | Plans |
|---|---|---|
| `plans-2026-08-19-before-saved-at.db` | 99e6573 to the parent of 519a8fc: no `saved_at` | Head office, as 99e6573 stored it (meta has only subnets, VLANs and sites); Warehouse, as 38a41d1 (2026-10-28) stored it (stated rates, a config with its `source_path`, text boxes and underlays, no `device_order`) |
| `plans-2026-12-05-saved-at.db` | 519a8fc on: `saved_at` | Data room and Rack row, as ab30dd4 stores them, with save times; Rack row's rows are in insertion order and its `device_order` differs, as a restacked plan saved again leaves it |

`make_db_samples.py` built both, with the standard library's `sqlite3`:
the DDL is the text `create_all()` emitted for each schema, and the rows
are the JSON each era's repository stored. The tests check the
committed files still hold what it describes. The tests always open a
copy, never the sample itself: opening one through the app adds the
missing column.

This directory's `.gitignore` lets `plans-*.db` in past the repository's
`*.db` rule; any other database here, such as a stray real `plans.db`,
stays ignored.

## Adding a fixture

1. **A `.netplan` file:** save a small synthetic plan with the build
   that writes the new shape, using documentation addresses and no
   secrets, and name the file `v<version>-<date>-<what it adds>.netplan`.
   The date makes it the newest, which the byte-for-byte test then uses.
2. **A `plans.db` sample:** add the new DDL (copied from `sqlite_master`
   of a database the new build creates) and its plans to
   `make_db_samples.py`, and add an entry to `SAMPLES`. Name it
   `plans-<date>-<what it has>.db`. Build into a new, empty directory,
   which the script requires; it refuses this one and any existing file,
   and removes a file whose build failed:
   `python tests/fixtures/history/make_db_samples.py "$(mktemp -d)"`.
   Copy only the new sample in from there.
   - For a new `_ADDED_COLUMNS` entry, the sample is the schema just
     before it: add the entry and the sample's name to
     `SAMPLE_BEFORE_COLUMN` in `tests/test_format_history.py`.
3. Append its digest: `sha256sum <file> >> MANIFEST.sha256`, run from
   this directory.
4. Add a row to the tables above, and a test in
   `tests/test_format_history.py` that checks what it holds.
