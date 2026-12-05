---
name: run-netplanner
description: Run, launch, drive, and screenshot the NetPlanner PyQt6 desktop app headlessly. Place devices from the palette or the template catalog, cable them through the real port-picker popups, trigger menu actions, capture dialogs, validate, and export PNG/PDF/.netplan. Also covers running the tests and the startup smoke check. Use when asked to start or run NetPlanner, take a screenshot of its UI, check that a change works in the real app, or interact with the running GUI.
---

NetPlanner is a Python/PyQt6 desktop app. An agent drives the **real
MainWindow** in-process with `.claude/skills/run-netplanner/driver.py`, a
line-oriented command driver. It runs headless under Qt's `offscreen`
platform, with no X server needed. All paths below are relative to the
repo root.

## Setup

`uv` and Python 3.12+ are required. The Qt system libraries were already
present on this machine. On a minimal box, see README → *Setup* for the
apt/pacman list.

```bash
uv sync --extra dev
```

Run this in **every fresh checkout or worktree**. `.venv/` is per
directory, and without it `uv run pytest` fails with
`Failed to spawn: pytest`.

## Run (agent path): the driver

Script mode runs one command per line and exits when the script ends.
A failed command prints `error: ...` and the script carries on; the run
then exits 1 instead of 0. A command counts as failed when it raises,
when the app shows a critical error dialog (the red-icon kind a failed
menu action shows) while it runs, or when an answer you queued
(`answer`, a `link` port, a `template`) matches nothing. A dialog
closed with no answer queued is not a failure, and nor is a warning
dialog: queue an answer for one you expect, and read the `modal:`
lines for the rest:

```bash
NP_SHOTS=/tmp/np-shots uv run python .claude/skills/run-netplanner/driver.py \
  .claude/skills/run-netplanner/demo.np
```

`demo.np` covers:
- placing a router, a switch, a card reader and an access control panel
  from the palette
- placing a Cisco C9300-48P through the template picker dialog
- three cables (Ethernet, fiber, serial) through the port-picker popups
- *Plan → Validate* with its message box
- PNG and `.netplan` export, then `fit` and a screenshot

Each command echoes as `> cmd`, then prints its results, then `ok` or
`error: …`. Screenshots and exports land in `$NP_SHOTS` (default: a temp
directory, printed on the `ready` line). **Open the PNGs and look at
them.**

### Interactive REPL under tmux

```bash
tmux new-session -d -s np -x 200 -y 50 \
  "NP_SHOTS=/tmp/np-shots uv run python .claude/skills/run-netplanner/driver.py 2>/dev/null"
tmux send-keys -t np "place firewall 0 0" Enter
tmux send-keys -t np "menu 'Plan/Validate'" Enter
tmux send-keys -t np "ss-canvas repl" Enter
tmux capture-pane -p -t np
tmux send-keys -t np "quit" Enter
```

Wait for the `np>` prompt before sending commands. Its startup takes
about a second.

### Commands (`help` prints this list)

| Command | What it does |
|---|---|
| `place <tool> <x> <y>` | Clicks the palette button whose label contains `<tool>` (`router`, `'card reader'`…), then clicks the canvas at **scene** coordinates. Prints the auto-name (`rtr1`, `sw1`, `rdr1`…). |
| `template <Vendor/Model> <x> <y>` | Opens *From template…*, searches the picker for the model, accepts, and places it. Keys look like `Cisco/C9300-48P`, `Meraki/MX67`, `MikroTik/…`. |
| `link <devA> <portA> <devB> <portB> [media]` | Arms `ethernet`/`fiber`/`wireless`/`serial`/`wan`, clicks both cards, and answers each port popup by **prefix**. On a miss it prints every free port. |
| `tool <text>` / `click <x> <y>` | The two halves of `place`, for site/text-box tools or custom flows. |
| `menu 'Top/Item'` | Triggers a menu action (`'File/Export PNG'`, `'Plan/Validate'`, `'View/Zoom In'`…). Submenus take one more part (`'Plan/Auto layout/Circular'`); a path ending at a submenu is an error naming its entries. A part may be a prefix only if it fits one entry (`'View/Zoom'` is ambiguous). An Open Recent entry takes its full, resolved path, right after the `/` (`'File/Open Recent//tmp/plan.netplan'`). |
| `answer <text>` | Queues the reply for the next popup or dialog: a menu-entry prefix or a button label (`OK`, `Cancel`, `Yes`). |
| `ss [name]` / `ss-canvas [name]` | Screenshot of the whole window, or just the canvas. |
| `fit` | Fits every item into the view. **Run it before `ss`**: the view never scrolls to show new items. |
| `devices`, `validate` | Text dump of devices, ports and links, and the validation issues. |
| `export png\|pdf\|netplan <path>` | Exports through the controller. Relative paths go into `$NP_SHOTS`. |
| `undo`, `redo`, `layout [spring\|circular\|kamada_kawai]`, `zoom in\|out\|reset` | |
| `eval <python>` | Evaluates or execs with `win`, `ctl`, `plan`, `scene`, `app` and `driver` in scope, e.g. `eval len(plan.devices)`. The rest of the line is passed on as written, quotes included: `eval ctl.rename_plan("Branch office")`. One pair of quotes around the whole of it is taken off, as before. |
| `wait <ms>` | |
| `quit` | Exits. Unsaved edits are discarded, and it says so, unless an answer is queued: `answer Save` (or `answer Discard`) just before `quit` answers the save question instead. |

**Dialogs never hang the driver.** A watcher checks every 50 ms for an
open popup menu or modal:
- If an answer is queued (from `answer`, `link` or `template`), it uses it.
- Otherwise it saves `modal-N.png`, prints the dialog's title and
  message text, and closes it.

So `menu 'Plan/Validate'` with nothing queued still reports what the
message box said.

**State is isolated.** `XDG_DATA_HOME`, `NETPLANNER_SETTINGS_PATH` and
`NETPLANNER_LOG_DIR` point into a fresh temp directory (or
`$NP_DRIVER_HOME`), so your real `plans.db`, theme and recent files are
never touched.

### Not on Wayland

`link` refuses to run on any `wayland*` platform plugin. A Wayland
compositor shows a popup menu only in answer to a real input event, and
the driver's clicks are synthetic, so each port picker would close as
soon as it opened and no link would be made (#154). Use `offscreen`, or
`xcb` under `xvfb-run` as below.

### Real X11 instead of offscreen

Use this when a change involves window-system behaviour:

```bash
NP_SHOTS=/tmp/np-shots-xcb xvfb-run -a -s "-screen 0 1600x1200x24" \
  env QT_QPA_PLATFORM=xcb uv run python .claude/skills/run-netplanner/driver.py \
  .claude/skills/run-netplanner/demo.np
```

The same demo passes, and the screenshot matches the offscreen one.

## Direct invocation (no GUI)

For PRs that touch the domain, controller, validation or export, call
the controller directly. PNG/PDF export needs no `QApplication`.

```bash
XDG_DATA_HOME=$(mktemp -d) uv run python - <<'EOF'
from pathlib import Path
from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType, LinkType
from netplanner.domain.catalog import find_template

ctl = AppController()
r = ctl.add_device("rtr1", DeviceType.ROUTER, 0, 0)
s = ctl.add_device_from_template(find_template("Cisco/C9300-48P"), 300, 0)
link = ctl.add_link(r.id, s.id, LinkType.ETHERNET,
                    a_interface_id=r.interfaces[0].id, b_interface_id=s.interfaces[0].id)
print(s.name, s.device_model, len(s.interfaces), "ports; link", link.bandwidth_mbps, "Mbps")
print([i.message for i in ctl.validate_plan()])
ctl.export_to_png(Path("/tmp/direct.png"))
ctl.close()
EOF
```

Always set `XDG_DATA_HOME`. `AppController()` otherwise opens the real
`~/.local/share/netplanner/plans.db`.

## Test

```bash
QT_QPA_PLATFORM=offscreen uv run pytest -q          # 1,095 tests, ~20 s
QT_QPA_PLATFORM=offscreen uv run python .github/scripts/startup_smoke.py   # real entry point; exit 0 = window came up
uv run ruff check .                                 # CI lints the whole repo, this driver included
```

## Run (human path)

`uv run netplanner` opens the window and blocks until it is closed. It
is useless headless. Use the driver instead.

## Gotchas

- **Plan collections are properties.** `plan.devices` and `plan.links`
  are lists, not methods. `plan.devices()` raises
  `TypeError: 'list' object is not callable`.
- **Template devices are named by type, not model.** A placed
  C9300-48P is `sw2` (with `device_model` set), not `C9300-48P1`. Use
  `devices` to find the names.
- **Port names differ by source.** Built-in default devices use the
  short names (`Gig0/1`, uplinks `Ten0/1`). Templates use the vendor's
  full names (`GigabitEthernet1/0/48`). Access-control terminals are
  labelled `rdr0 (OSDP/Wiegand)`. `link` matches by prefix, so `rdr0`
  works.
- **A C9300's 10G uplinks are not ports until a module is fitted.**
  The template carries only the 48 access ports, the management port
  and the console. Uplinks come from *Add module…* on the Interfaces
  tab. A `link … TenGigabitEthernet1/1/1` therefore misses and prints
  the free ports instead.
- **Click a card's header, not its centre.** The centre can land on a
  child item, and the canvas then treats the click as empty canvas and
  cancels a pending link. The driver clicks 8 px below the card's top
  edge.
- **Port pickers and dialogs are nested event loops.** The popup's
  `menu.exec()` blocks the very command that opened it. That is why
  answers are queued *before* the click and serviced by a timer. The
  reader thread waits for each command to finish, so the next line can't
  run inside a nested loop.
- **Leftover answers leak.** A `link` whose port misses would leave its
  second answer queued for the next dialog. The driver clears the queue
  in `finally`. Do the same if you extend it.
- **Off-screen items.** Coordinates are scene coordinates. Anything at
  negative x/y is outside the initial viewport, so run `fit` before
  `ss`.
- **stderr noise is harmless.** `This plugin does not support
  propagateSizeHints()`, `… raise()` and `… grabbing the keyboard` come
  from the offscreen plugin. Hide them with `2>/dev/null`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `error: Failed to spawn: pytest` | No `.venv` in this checkout or worktree. Run `uv sync --extra dev`. |
| `popup: no entry starts with 'X'; dismissed` | The port name is wrong or the port is already in use. The next line lists every free port. |
| `error: ValueError: no device named …` | The message lists the real names. Template devices are `swN`/`rtrN`, not the model. |
| Modal answered with the wrong text | A stale `answer` was still queued. Queue answers immediately before the command that opens the dialog. |
| `ruff check .` fails in CI after editing the driver | CI lints `.claude/` too. Keep lines ≤ 100 characters, and keep the `noqa` on `eval`/`exec`. |
