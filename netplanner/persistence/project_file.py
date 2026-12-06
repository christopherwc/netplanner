"""Import/export plans as portable .netplan JSON files."""

from __future__ import annotations

import codecs
import contextlib
import json
import logging
import os
import tempfile
from dataclasses import asdict
from pathlib import Path

from netplanner.domain.model import NetworkPlan
from netplanner.errors import NewerFormatError, PersistenceError, ProjectFileError

from .checks import (
    MAX_JSON_DEPTH,
    STORED_KINDS,
    CheckError,
    NestedTooDeep,
    add_checked_link,
    check_depth,
    check_unique_ids,
    failure_frames,
    failure_summary,
    is_blank,
    os_reason,
    path_text,
    reason,
    require_list,
    shown,
    strict_object,
)
from .repository import (
    _device_from_dict,
    _device_to_dict,
    _link_from_dict,
    _link_to_dict,
    _site_from_dict,
    _subnet_from_dict,
    _textbox_from_dict,
    _underlay_from_dict,
    _vlan_from_dict,
)

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1

# A .netplan file is the format people mail to each other, so it is the
# one input here that arrives from outside. Two bounds on what it may
# cost to open one: the whole file is read into memory before parsing,
# and its nesting is checked before json.loads, which recurses once per
# level, sees it (MAX_JSON_DEPTH).
#
# 64 MiB is far past any real plan — a thousand devices with configs
# attached runs to single-digit megabytes — and small enough that a file
# claiming otherwise is refused rather than swapped in.
MAX_PROJECT_BYTES = 64 * 1024 * 1024

# The digits an integer in the file may have: Python's own default limit
# for reading one, stated here so a different interpreter setting can't
# change what opens. The schema's description gives the same figure.
MAX_INT_DIGITS = 4300

# The most of a newer format version a refusal quotes: any real one is a
# digit or two, and an integer may have MAX_INT_DIGITS.
_VERSION_QUOTE = 12


def _parse_int(text: str) -> int:
    """An integer literal from the file, refused past MAX_INT_DIGITS.

    The digits aren't quoted: there are thousands of them.
    """
    if len(text.lstrip("-")) > MAX_INT_DIGITS:
        raise CheckError(f"a number in the file has more than {MAX_INT_DIGITS} digits")
    return int(text)


def save_project(plan: NetworkPlan, path: Path) -> None:
    """Write a plan to a .netplan JSON file with verbose failure context."""
    logger.info("Exporting plan %s (id=%s) to project file %s",
                shown(plan.name), shown(plan.id), path_text(path))
    try:
        _save_project_impl(plan, path)
    except OSError as exc:
        logger.exception("Project file write failed for %s", path_text(path))
        raise PersistenceError(
            f"Could not write project file {path_text(path)} for plan {shown(plan.name)}: "
            f"{os_reason(exc)}"
        ) from exc


def _save_project_impl(plan: NetworkPlan, path: Path) -> None:
    doc = {
        "format": "netplan",
        "version": FORMAT_VERSION,
        "id": plan.id,
        "name": plan.name,
        "devices": [_device_to_dict(d, include_local_paths=False) for d in plan.devices],
        "links": [_link_to_dict(link) for link in plan.links],
        "subnets": [asdict(s) for s in plan.subnets.values()],
        "vlans": [asdict(v) for v in plan.vlans.values()],
        "sites": [asdict(s) for s in plan.sites.values()],
        "textboxes": [asdict(t) for t in plan.textboxes.values()],
        "underlays": [asdict(u) for u in plan.underlays.values()],
    }
    text = json.dumps(doc, indent=2)
    # Refuse to write what load_project would refuse to read back. Only
    # underlay pictures can realistically get a plan here, and finding
    # out when the recipient opens it is far too late.
    size = len(text.encode("utf-8"))
    if size > MAX_PROJECT_BYTES:
        raise PersistenceError(
            f"Plan {shown(plan.name)} would be a {size}-byte project file, over the "
            f"{MAX_PROJECT_BYTES}-byte limit for opening one; remove an underlay "
            f"or re-import it at a smaller size"
        )
    _write_atomic(path, text)


def _write_atomic(path: Path, text: str) -> None:
    """Write a file so a failure cannot destroy the previous version.

    Overwriting in place truncates the existing file before the new
    content is written, so a full disk halfway through leaves the user
    with neither their old plan nor their new one. Writing a temporary
    file alongside the target and renaming it over the top makes the
    replacement atomic: it either happened or it did not.
    """
    directory = path.parent
    handle, tmp_name = tempfile.mkstemp(dir=directory, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())  # the rename is only safe once the data is down
        os.replace(tmp_name, path)
    except OSError:
        # Leaving a stray temp file behind would be its own small bug;
        # failing to remove it is not worth masking the real error.
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def load_project(path: Path) -> NetworkPlan:
    """Read a .netplan JSON file with verbose failure context.

    Distinguishes the three ways this goes wrong — unreadable file,
    invalid JSON, and valid JSON that isn't a plan — because the fix
    for each is different and the message should say which one it is.
    """
    logger.info("Loading project file %s", path_text(path))
    try:
        return _load_project_impl(path)
    except OSError as exc:
        logger.exception("Project file unreadable: %s", path_text(path))
        raise ProjectFileError(
            f"Could not read project file {path_text(path)}: {os_reason(exc)}"
        ) from exc
    except UnicodeDecodeError as exc:
        # A JSONDecodeError would be misleading here: the bytes never
        # got as far as the JSON parser. Usually a binary file picked by
        # mistake, or a plan written by a build that did not pin UTF-8.
        logger.exception("Project file is not UTF-8 text: %s", path_text(path))
        raise ProjectFileError(
            f"Project file {path_text(path)} is not UTF-8 text (byte {exc.object[exc.start]:#04x} "
            f"at offset {exc.start}); it may not be a NetPlanner plan"
        ) from exc
    except json.JSONDecodeError as exc:
        logger.exception("Project file is not valid JSON: %s", path_text(path))
        raise ProjectFileError(
            f"Project file {path_text(path)} is not valid JSON "
            f"(line {exc.lineno}, column {exc.colno}): {exc.msg}"
        ) from exc
    except NestedTooDeep as exc:
        # Checked before parsing, so the limit doesn't rest on where the
        # interpreter's json module runs out of stack, or on whether it
        # does at all: a RecursionError would otherwise travel past every
        # handler here and out through the UI as a crash.
        logger.error("Project file nesting is too deep to parse: %s", path_text(path))
        raise ProjectFileError(
            f"Project file {path_text(path)} is nested too deeply to parse (more than "
            f"{MAX_JSON_DEPTH} levels); it may be corrupt or not a NetPlanner plan"
        ) from exc
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        # Logged short: the error's own text can quote the file's
        # content in full (see failure_summary). The same errors as the
        # repository's load() treats as a malformed plan.
        logger.error("Project file has unexpected structure: %s: %s\n%s",
                     path_text(path), failure_summary(exc), failure_frames(exc))
        message = (f"Project file {path_text(path)} does not look like a NetPlanner plan "
                   f"(missing or malformed field: {reason(exc)})")
    # Raised outside the handler, so the error has no __context__ holding
    # the original and the file's content in its frames.
    raise ProjectFileError(message)


def _check_version(path: Path, doc: dict) -> None:
    """Refuse a file from a newer format version before reading a field.

    Without this, a newer build's file opened field by field and failed
    on the first key this build doesn't know, as "does not look like a
    NetPlanner plan", or half-loaded (#237). A file without a version is
    read as version 1: every build has written one, but a hand-made or
    tool-made file may leave it out. A whole number written as a float
    is the number, as elsewhere in the file.
    """
    if "version" not in doc:
        return
    version = doc["version"]
    # Not float(version): an integer of hundreds of digits overflows it.
    whole = (isinstance(version, int) and not isinstance(version, bool)) or (
        isinstance(version, float) and version.is_integer()
    )
    if whole and version == FORMAT_VERSION:
        return
    if whole and version > FORMAT_VERSION:
        logger.warning("Project file %s is format version %s; this build reads %d",
                       path_text(path), shown(version, _VERSION_QUOTE), FORMAT_VERSION)
        raise NewerFormatError(
            f"Project file {path_text(path)} was written by a newer version of "
            f"NetPlanner: it is format version {shown(version, _VERSION_QUOTE)}, and "
            f"this version reads format version {FORMAT_VERSION}. Update NetPlanner "
            "to open it."
        )
    raise CheckError(f"its format version is not one NetPlanner writes: {shown(version)}")


def _load_project_impl(path: Path) -> NetworkPlan:
    # One open, then at most one byte past the limit read: a file that
    # grows or is swapped after a separate size check can't get past it.
    with path.open("rb") as handle:
        raw = handle.read(MAX_PROJECT_BYTES + 1)
    # The errors here leave the path out: load_project's message names
    # it, and quotes only the first REASON_LIMIT characters of these.
    if len(raw) > MAX_PROJECT_BYTES:
        raise CheckError(f"it is over the {MAX_PROJECT_BYTES}-byte limit")
    # utf-8-sig: a byte order mark, which some editors and tools on
    # Windows put at the start of a UTF-8 file, is skipped, not an error.
    # A key repeated within one object is refused: parsers disagree on
    # which copy wins, so the file would mean different things to
    # different tools. Every string must be valid Unicode text, so a
    # plan that opens can be saved again (see strict_object).
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # utf-8-sig counts from after the mark; report the offset in the
        # file, as a hex editor shows it.
        if raw.startswith(codecs.BOM_UTF8):
            exc.object, exc.start, exc.end = raw, exc.start + 3, exc.end + 3
        raise
    check_depth(text)
    doc = json.loads(text, object_pairs_hook=strict_object, parse_int=_parse_int)
    # Valid JSON that is not an object at all (a list, a bare string)
    # would otherwise fail later with an AttributeError from .get().
    if not isinstance(doc, dict):
        raise CheckError(f"it holds a JSON {type(doc).__name__}, not a plan object")
    if doc.get("format") != "netplan":
        raise CheckError("it is not a .netplan project file")
    _check_version(path, doc)
    plan_id, name = doc.get("id"), doc.get("name")
    if not isinstance(name, str):
        raise CheckError("the plan's name is missing or not text")
    if plan_id is not None and (not isinstance(plan_id, str) or is_blank(plan_id)):
        raise CheckError("the plan's id is not a non-empty string")
    # Two objects of one kind with one id would silently become one when
    # the plan is built or saved.
    for key, what in (("devices", "devices"), ("links", "links"), *STORED_KINDS):
        check_unique_ids(what, require_list("plan", doc, key))
    plan = NetworkPlan(name=name, plan_id=plan_id)
    for s in doc.get("subnets", []):
        plan.add_subnet(_subnet_from_dict(s))
    for v in doc.get("vlans", []):
        plan.add_vlan(_vlan_from_dict(v))
    for s in doc.get("sites", []):
        plan.add_site(_site_from_dict(s))
    # Files written before annotations existed simply have none.
    for box in doc.get("textboxes", []):
        plan.add_textbox(_textbox_from_dict(box))
    for underlay in doc.get("underlays", []):
        plan.add_underlay(_underlay_from_dict(underlay))
    for d in doc.get("devices", []):
        plan.add_device(_device_from_dict(d))
    for link in doc.get("links", []):
        add_checked_link(plan, _link_from_dict(link))
    return plan
