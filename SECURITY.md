# Security policy

## Reporting a vulnerability

Report privately through GitHub's
[security advisory form](https://github.com/christopherwc/netplanner/security/advisories/new)
rather than opening a public issue.

Please include what you did, what happened, and what you expected. A
`.netplan` file or config that reproduces it is the most useful thing you
can attach — strip any real secrets from it first.

This is a personal project with one maintainer, so there is no response
SLA. Expect an acknowledgment within a week or so.

## What NetPlanner is, for threat-modeling purposes

A single-user desktop application. It has no network listener, no server,
no authentication, and no multi-user model. It runs with the privileges
of the person who started it and can read and write whatever they can.

That shape rules a lot of things out, and it rules two things firmly in.

**It holds secrets.** Configs attached to a device are stored verbatim
inside the plan, and a real running-config contains enable secrets, SNMP
community strings, wireless PSKs and RADIUS keys. The database is
therefore a credential store whether or not it was meant to be one.

**It opens files from other people.** A `.netplan` file is designed to be
mailed to a colleague. Anything that parses one is handling untrusted
input, even though nothing about the workflow feels like it.

## What the code does about that

**Data at rest is owner-only.** The data directory and `plans.db` are
created `0700`/`0600`, as are the log directory and `netplanner.log`. The
default umask would leave both readable by every account on the machine.
The directory mode carries most of the weight: SQLite writes journal and
WAL files alongside the database under its own umask, and a private
directory covers them. On a filesystem that cannot honor a mode — a FAT
stick, some network mounts — NetPlanner reads each mode back, logs any
path that other accounts can still read, lists those paths in a notice
at startup and continues, so the weaker posture is visible rather than
silently assumed.

The preferences file (`~/.config/NetPlanner/NetPlanner.conf` — theme
choice, recent-projects list) gets the same treatment: restricted to
`0600`/`0700` after every write. Qt's `QSettings` creates it under the
ordinary umask and can recreate it on a later `sync()`, silently
resetting the mode back — so the restriction runs after each write
(`restrict_settings_file` in `gui/app_settings.py`) rather than once at
startup. It carries no secrets, but the recent-projects list is
absolute paths to `.netplan` files you've opened, which could otherwise
leak a client or project name through its directory structure the same
way an unstripped config path could — see the exports note below.

**Loading a project file is bounded.** A `.netplan` is capped at 64 MiB
and read only after its size is checked, since the whole file is held in
memory before parsing. Nesting deep enough to exhaust the interpreter
stack is reported as a malformed file rather than crashing the app.
Attached configs are capped at 16 MiB on import.

**Exporting a project warns first.** A `.netplan` carries attached
configs verbatim, so the export names the devices holding one and asks
before writing. Asked before the file dialog opens, so declining costs
nothing.

**Exports do not carry your filesystem.** A config remembers where it was
imported from, which is useful locally and wrong in a file you send
someone: `/home/you/clients/acme-bank/core-sw.cfg` describes your
directory layout and your client list, not the network you documented.
The path is kept in the local database and stripped from `.netplan`
exports. The config content itself is preserved.

**Configs are displayed, never interpreted.** The viewer uses
`setPlainText` and a `QSyntaxHighlighter` over fixed patterns, so config
content is never treated as markup or as anything executable.

**No dynamic execution anywhere.** No `eval`, `exec`, `pickle`,
`subprocess`, or shell invocation. Database access is through the
SQLAlchemy ORM, so plan and device names are parameterized rather than
interpolated. Identifiers come from `uuid4`.

## Supply chain

Every dependency is pinned to an exact version, and `uv.lock` records the
SHA-256 of every artifact including transitive ones. CI installs with
`uv sync --locked`, which fails if the lock and `pyproject.toml`
disagree. Semgrep, which CI runs outside the project environment, is
pinned and hashed the same way in `.github/semgrep/requirements.txt` and
installed with `--require-hashes`. Dependabot doesn't watch that file, so
it is bumped by hand. Dependabot opens a grouped PR weekly so the pins move
deliberately — pinning without that is worse than not pinning, because
stale pins miss security fixes. `pip-audit` checks the runtime
dependencies in the exported lock (not the dev and CI tooling) on every
push to `main`, every pull request, and weekly on a schedule.

The source is checked by ruff's `S` rules, its reimplementation of the
flake8-bandit checks: eval, shelling out, unsafe deserialization, weak
hashes, hardcoded temp paths and similar. They run in the required lint
job.

These are pattern rules, not dataflow analysis. They won't follow a
path or field from an opened `.netplan` file or an imported config to
the filesystem operation it reaches.

Semgrep's `p/python` and `p/security-audit` rulesets run in the required
static analysis job. They cover more patterns than the `S` rules, but
they're pattern rules too: the registry's taint rules start from web
request objects, so they don't trace a value read from a project or
config file either. Path handling in the importers relies on code
review.

CodeQL isn't used: the repository is private, and GitHub's code scanning
for private repositories needs a Code Security license.

Container base images are pinned by digest rather than tag, and
Dependabot's `docker` ecosystem is what moves them — a digest nobody
updates is a frozen copy of whatever CVEs it shipped with.

GitHub Actions run with `contents: read`; only the release job is granted
`contents: write`. Checkout runs with `persist-credentials: false`, so
the workflow token is not left in `.git/config` where a later step could
read it. Tag names reach the shell through the environment rather than
`${{ }}` interpolation, which would otherwise let a tag named
`v1.0.0$(...)` execute during a release. Every action reference — across
`.github/workflows/` and `.github/actions/setup/action.yml` — is pinned
by full commit SHA rather than a mutable tag, with the version kept as a
trailing comment (`uses: actions/checkout@<sha>  # v7`) so Dependabot can
still move the pin.

## Known gaps

These are real and unfixed. They are listed because a security document
that only lists wins is not worth reading.

- **Attached configs are stored verbatim, and configs contain
  credentials.** NetPlanner holds no secrets of its own — no accounts, no
  API keys, nothing it generates. The exposure is entirely the device
  configs you choose to attach: `ConfigFile.content` is a plain string,
  copied in unchanged and written to `plans.db` and to any exported
  `.netplan` as-is. A running-config routinely carries `enable secret`,
  `snmp-server community`, type-7 passwords and IKE pre-shared keys, so a
  plan with configs attached is a credential store protected by file
  permissions and nothing else. If you attach none, nothing here applies
  to you.

  Exporting a project is the sharper edge, because that file is meant to
  be sent to someone. The GUI names the affected devices and asks before
  writing one, but the configs do travel with it by design — a plan that
  lost them in transit would be broken.
- **`.netplan` files are not authenticated.** There is no signature, so
  opening one means trusting whoever sent it to the same degree you trust
  any file they send you. The parser is bounded, which limits what a
  malformed file can cost, but it is not a sandbox.
- **Running the GUI in a container over X11 requires granting your X
  server.** This does not apply to the Wayland service, which shares a
  single per-client compositor socket and grants nothing.
  `xhost +SI:localuser:$USER` is far narrower than the `xhost +local:`
  most guides suggest, but X11 has no isolation between clients: anything
  that reaches the server can read keystrokes and capture other windows.
  Revoke it when finished, and prefer a distribution package for daily
  use.
