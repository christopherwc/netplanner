"""Repository: maps NetworkPlan domain objects to/from the database."""

from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from netplanner.domain.entities import (
    DEFAULT_MAX_SPEED_MBPS,
    VLAN_ID_MAX,
    VLAN_ID_MIN,
    Component,
    ConfigFile,
    ConfigFormat,
    Device,
    DeviceStatus,
    DeviceType,
    Interface,
    Link,
    LinkType,
    Site,
    Subnet,
    TextBox,
    Transceiver,
    Underlay,
    Vlan,
    VlanMode,
)
from netplanner.domain.model import NetworkPlan
from netplanner.errors import IdConflictError, PersistenceError

from .checks import (
    MAX_COORD,
    STORED_KINDS,
    CheckError,
    add_checked_link,
    check_all_text,
    check_bool,
    check_choice,
    check_color,
    check_number,
    check_number_list,
    check_number_map,
    check_position,
    check_text,
    check_unique_ids,
    failure_frames,
    failure_summary,
    reason,
    require_list,
    require_object,
    shown,
)
from .db import (
    DeviceRow,
    LinkRow,
    PlanRow,
    default_db_path,
    describe_failure,
    make_engine,
)

logger = logging.getLogger(__name__)


class StoredPlan(NamedTuple):
    """One plan in the database, as list_plans gives it."""

    plan_id: str
    name: str
    # UTC ISO 8601 text as save() wrote it, or None for a plan last saved
    # before times were recorded. A hand-edited database can hold anything.
    saved_at: str | None


class PlanRepository:
    """Owns one SQLite engine for the lifetime of a plan session.

    The engine pools its connections, which means it holds SQLite files
    open until dispose() is called. Use close(), or the context manager,
    so the handles are released deterministically rather than whenever
    the garbage collector gets around to it.
    """

    def __init__(self, db_path: Path | None = None):
        # Kept for log/error messages: every PersistenceError names the
        # database it was talking to.
        self.db_path = db_path or default_db_path()
        self._engine = make_engine(db_path)
        self._session_factory = sessionmaker(bind=self._engine, expire_on_commit=False)
        logger.debug("Repository opened at %s", self.db_path)

    def close(self) -> None:
        """Release the pooled SQLite connections. Safe to call twice."""
        logger.debug("Closing repository at %s", self.db_path)
        self._engine.dispose()

    def __enter__(self) -> PlanRepository:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    # ------------------------------------------------------------------- save
    def _describe(self, plan: NetworkPlan) -> str:
        """One-line description of a plan for log/error messages."""
        return (
            f"plan {shown(plan.name)} (id={shown(plan.id)}, {len(plan.devices)} devices, "
            f"{len(plan.links)} links)"
        )

    def save(self, plan: NetworkPlan) -> None:
        """Persist a plan (upsert by id), with verbose failure context.

        Failures are logged short (see _log_failure) and re-raised as
        PersistenceError naming the plan and database path, so the
        error is diagnosable from the message alone.
        """
        logger.info("Saving %s to %s", self._describe(plan), self.db_path)
        try:
            self._save_impl(plan)
        except (SQLAlchemyError, OSError) as exc:
            _log_failure(exc, "Save failed for %s", self._describe(plan))
            message = (f"Could not save {self._describe(plan)} to {self.db_path}: "
                       f"{describe_failure(exc)}")
        else:
            logger.debug("Save complete for plan id=%s", shown(plan.id))
            return
        raise PersistenceError(message)  # outside the handler: see _log_failure

    def _save_impl(self, plan: NetworkPlan) -> None:
        """The actual upsert; separated so save() stays a guarded shell."""
        with self._session_factory() as session:
            # Rows are keyed by the device's or link's own id, so a plan
            # reusing another plan's ids would take that plan's rows over
            # (an imported file can carry any ids). Refuse, naming them.
            taken = self._ids_owned_elsewhere(session, plan)
            if taken:
                raise IdConflictError(
                    f"Plan {shown(plan.name)} reuses {len(taken)} device or link id(s) another "
                    f"stored plan owns; saving would take them from it"
                )
            row = session.get(PlanRow, plan.id) or PlanRow(id=plan.id)
            row.name = plan.name
            row.saved_at = datetime.now(UTC).isoformat(timespec="seconds")
            row.meta = {
                "subnets": [asdict(s) for s in plan.subnets.values()],
                "vlans": [asdict(v) for v in plan.vlans.values()],
                "sites": [asdict(s) for s in plan.sites.values()],
                "textboxes": [asdict(t) for t in plan.textboxes.values()],
                "underlays": [asdict(u) for u in plan.underlays.values()],
                # The plan's order is the order devices stack and links are
                # drawn in; rows have no order of their own, and a re-save
                # updates them in place (#123).
                "device_order": [d.id for d in plan.devices],
                "link_order": [link.id for link in plan.links],
            }
            row.devices = [
                DeviceRow(id=d.id, payload=_device_to_dict(d)) for d in plan.devices
            ]
            row.links = [
                LinkRow(id=link.id, payload=_link_to_dict(link)) for link in plan.links
            ]
            session.merge(row)
            session.commit()

    def stored_name(self, plan_id: str) -> str | None:
        """The name of the stored plan with `plan_id`, or None if none is."""
        try:
            with self._session_factory() as session:
                row = session.get(PlanRow, plan_id)
                return row.name if row is not None else None
        except (SQLAlchemyError, OSError) as exc:
            _log_failure(exc, "Could not read plan id=%s from %s", shown(plan_id), self.db_path)
            message = f"Could not read {self.db_path}: {describe_failure(exc)}"
        raise PersistenceError(message)  # outside the handler: see _log_failure

    @staticmethod
    def _ids_owned_elsewhere(session, plan: NetworkPlan) -> set[str]:
        """Device and link ids of `plan` stored under a different plan."""
        taken: set[str] = set()
        for row_type, ids in ((DeviceRow, [d.id for d in plan.devices]),
                              (LinkRow, [link.id for link in plan.links])):
            for start in range(0, len(ids), 500):  # under SQLite's variable limit
                chunk = ids[start:start + 500]
                taken.update(
                    row_id for (row_id,) in session.query(row_type.id)
                    .filter(row_type.id.in_(chunk), row_type.plan_id != plan.id)
                )
        return taken

    # ------------------------------------------------------------------- load
    def load(self, plan_id: str) -> NetworkPlan:
        """Load a plan by id, with verbose failure context.

        A missing id raises PersistenceError (not a bare KeyError) so
        callers and the GUI guard get a human-readable message naming
        the id and database it was expected in.
        """
        logger.info("Loading plan id=%s from %s", shown(plan_id), self.db_path)
        try:
            plan = self._load_impl(plan_id)
        except PersistenceError:
            raise  # already contextual; don't double-wrap
        except (SQLAlchemyError, OSError) as exc:
            _log_failure(exc, "Load failed for plan id=%s", shown(plan_id))
            message = (f"Could not load plan id={shown(plan_id)} from {self.db_path}: "
                       f"{describe_failure(exc)}")
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            # The row was read but could not be turned back into a plan:
            # a payload written by a newer build, an enum value this one
            # does not know, or a hand-edited database. Distinguished
            # from the failures above because the fix is different — the
            # database is reachable, the data in it is not usable.
            # Logged short: the error's own text can quote stored
            # content in full (see failure_summary).
            logger.error("Stored plan id=%s is malformed: %s\n%s",
                         shown(plan_id), failure_summary(exc), failure_frames(exc))
            message = (f"Plan id={shown(plan_id)} in {self.db_path} is stored in a form this "
                       f"version cannot read (malformed or unknown field: {reason(exc)})")
        else:
            logger.debug("Loaded %s", self._describe(plan))
            return plan
        raise PersistenceError(message)  # outside the handler: see _log_failure

    def _load_impl(self, plan_id: str) -> NetworkPlan:
        """The actual query + reconstruction behind load()."""
        with self._session_factory() as session:
            row = session.get(PlanRow, plan_id)
            if row is None:
                raise PersistenceError(
                    f"No plan with id {shown(plan_id)} exists in {self.db_path}"
                )
            plan = NetworkPlan(name=row.name, plan_id=row.id)
            # Rows written before the meta column existed store NULL.
            meta = require_object("stored plan's meta",
                                  {} if row.meta is None else row.meta)
            # Devices and links are rebuilt from the id in each row's
            # payload, not the row's key, so those are checked as well as
            # the lists kept in meta.
            check_unique_ids("devices", [d_row.payload for d_row in row.devices])
            check_unique_ids("links", [l_row.payload for l_row in row.links])
            for key, what in STORED_KINDS:
                check_unique_ids(what, require_list("plan", meta, key))
            for meta_subnet in meta.get("subnets", []):
                plan.add_subnet(_subnet_from_dict(meta_subnet))
            for meta_vlan in meta.get("vlans", []):
                plan.add_vlan(_vlan_from_dict(meta_vlan))
            for meta_site in meta.get("sites", []):
                plan.add_site(_site_from_dict(meta_site))
            # Plans saved before annotations existed simply have none.
            for meta_box in meta.get("textboxes", []):
                plan.add_textbox(_textbox_from_dict(meta_box))
            # Plans saved before underlays existed simply have none.
            for meta_underlay in meta.get("underlays", []):
                plan.add_underlay(_underlay_from_dict(meta_underlay))
            for d_row in _in_order(row.devices, meta.get("device_order")):
                plan.add_device(_device_from_dict(d_row.payload))
            for l_row in _in_order(row.links, meta.get("link_order")):
                add_checked_link(plan, _link_from_dict(l_row.payload))
            # Every key and string must be valid Unicode text, as in a
            # .netplan file (see strict_object), so a plan that loads can
            # be exported and opened again. Checked last, so a field the
            # checks above cover is named by them.
            check_all_text("the stored plan", [row.name, meta,
                                               *(d_row.payload for d_row in row.devices),
                                               *(l_row.payload for l_row in row.links)])
            return plan

    def list_plans(self) -> list[StoredPlan]:
        """Return the id, name and last-saved time of every stored plan.

        Guarded like save/load: this feeds the open-plan dialog, and a
        locked or missing database should reach the user as a message
        rather than as a raw SQLAlchemy error. Only the two columns are
        read: decoding each row's meta would load every underlay picture
        just to list names, and one damaged row would hide them all.
        """
        try:
            with self._session_factory() as session:
                return [StoredPlan(plan_id, name, saved_at) for plan_id, name, saved_at
                        in session.query(PlanRow.id, PlanRow.name, PlanRow.saved_at).all()]
        except (SQLAlchemyError, OSError) as exc:
            _log_failure(exc, "Could not list plans in %s", self.db_path)
            message = (f"Could not list stored plans in {self.db_path}: "
                       f"{describe_failure(exc)}")
        raise PersistenceError(message)  # outside the handler: see _log_failure

    def delete(self, plan_id: str) -> None:
        """Delete a stored plan; deleting a missing id is a no-op."""
        logger.info("Deleting plan id=%s from %s", shown(plan_id), self.db_path)
        try:
            with self._session_factory() as session:
                row = session.get(PlanRow, plan_id)
                if row:
                    session.delete(row)
                    session.commit()
        except (SQLAlchemyError, OSError) as exc:
            _log_failure(exc, "Delete failed for plan id=%s", shown(plan_id))
            message = (f"Could not delete plan id={shown(plan_id)} from {self.db_path}: "
                       f"{describe_failure(exc)}")
        else:
            return
        raise PersistenceError(message)  # outside the handler: see _log_failure


def _log_failure(exc: BaseException, what: str, *args: object) -> None:
    """Log a failed database operation short: no error text in full.

    The traceback's last line is the driver's own text, which can quote
    a stored column in full. The log gets describe_failure's short form,
    where it failed and the frames instead. The caller raises its
    PersistenceError after leaving the except block, so the error has
    no __context__: nothing that logs it later prints the original, and
    nothing keeps the original's frames, and the data in them, alive.
    """
    logger.error(what + ": %s\n%s", *args,
                 failure_summary(exc, describe_failure(exc)), failure_frames(exc))


# ------------------------------------------------------------- serialization
def _in_order(rows: list, order: object) -> list:
    """`rows` in the order saved with them (ids, in meta), any it doesn't
    name after, as read. A plan saved before the order was recorded, or
    an order that isn't a list of ids, keeps the rows' own order."""
    if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
        if order is not None:
            logger.warning("Stored order %s is not a list of ids; using the rows' order",
                           shown(order))
        return list(rows)
    position: dict[str, int] = {}
    for index, row_id in enumerate(order):
        position.setdefault(row_id, index)  # a repeated id keeps its first place
    return sorted(rows, key=lambda row: position.get(row.id, len(order)))


def _device_to_dict(d: Device, *, include_local_paths: bool = True) -> dict:
    """Serialize a Device (and its interfaces) to a JSON-safe dict.

    ConfigFile.source_path records where a config was imported from, so
    the dialog can show it and a re-import can find it again. That is
    useful in the local database and wrong in a file meant to be sent to
    someone: "/home/you/clients/acme-bank/core-sw.cfg" describes the
    sender's filesystem and their client list, neither of which is part
    of the network being documented. Callers that export set
    include_local_paths=False.
    """
    data = asdict(d)
    data["device_type"] = d.device_type.value
    data["status"] = d.status.value
    for cfg_data, cfg in zip(data.get("configs", []), d.configs, strict=True):
        cfg_data["config_format"] = cfg.config_format.value
        if not include_local_paths:
            cfg_data["source_path"] = None
    for iface_data, iface in zip(data["interfaces"], d.interfaces, strict=True):
        iface_data["vlan_mode"] = iface.vlan_mode.value
    return data


def _device_from_dict(data: dict) -> Device:
    """Rebuild a Device from a stored dict.

    Payloads written before status tags existed lack "status"; those
    default to Active. See _interface_from_dict for how a port's rate is
    recovered from the older shapes it was stored in.
    """
    data = require_object("device", data)
    # The device's own fields; its ports, configs and parts are checked
    # by their own builders below.
    check_text("device", data, "name", "notes", "device_model", "manufacturer",
               "enclosure_bay", "id", optional=("site_id", "loopback_ip", "enclosure_id"))
    check_position("device", data, "x", "y")
    check_number("device", data, "native_vlan", VLAN_ID_MIN, VLAN_ID_MAX, integer=True)
    data["device_type"] = check_choice("device", data, "device_type", DeviceType)
    data["status"] = check_choice("device", data, "status", DeviceStatus, "active")
    data["interfaces"] = [_interface_from_dict(i)
                          for i in require_list("device", data, "interfaces")]
    # Plans saved before config attachments existed simply have none.
    data["configs"] = [_config_from_dict(c) for c in require_list("device", data, "configs")]
    # Likewise components (CPUs, RAM, drives...): absent before servers had them.
    data["components"] = [_component_from_dict(c)
                          for c in require_list("device", data, "components")]
    return Device(**data)


# Far past any real server (a few hundred drives, a few hundred cores
# per CPU, a 1 PB drive), and small enough that the card's totals
# (quantity x size) stay ordinary floats instead of overflowing.
_MAX_COUNT = 100_000
_MAX_CAPACITY_GB = 1_000_000


def _component_from_dict(data: dict) -> Component:
    """Rebuild a Component, refusing fields of the wrong type.

    Nothing reads a component's fields until the Hardware tab or a card
    does sums and table cells with them, so a hand-edited or corrupt file
    with "capacity_gb": "3840" used to load cleanly and then crash the
    tab when it opened. A ValueError here makes the load report the file
    as malformed instead, naming the field.
    """
    data = require_object("component", data)
    check_text("component", data, "kind", "model", "slot", "detail", "form", "id")
    check_number("component", data, "quantity", 1, _MAX_COUNT, integer=True)
    check_number("component", data, "capacity_gb", 0, _MAX_CAPACITY_GB, optional=True)
    check_number("component", data, "cores", 0, _MAX_COUNT, integer=True, optional=True)
    ids = data.get("interface_ids", [])
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise CheckError(f"component field 'interface_ids' is not a list of ids: {shown(ids)}")
    return Component(**data)


def _site_from_dict(data: object) -> Site:
    """Rebuild a Site, refusing fields of the wrong type or out of range."""
    data = require_object("site", data)
    check_text("site", data, "name", "notes", "id")
    check_position("site", data, "x", "y")
    for name in ("width", "height"):
        check_number("site", data, name, 0, MAX_COORD)
    check_color("site", data)
    return Site(**data)


# Far past the dialog's 48 point; the size divides the wrap width.
_MAX_FONT_SIZE = 1000


def _textbox_from_dict(data: object) -> TextBox:
    """Rebuild a TextBox, refusing fields of the wrong type or out of range.

    The font size divides the wrap width when the box lays out its
    lines, so it must be positive; the dialog offers 6 to 48.
    """
    data = require_object("text box", data)
    check_text("text box", data, "text", "id")
    check_position("text box", data, "x", "y")
    check_number("text box", data, "width", 0, MAX_COORD)
    check_number("text box", data, "font_size", 1, _MAX_FONT_SIZE)
    check_bool("text box", data, "bold")
    check_color("text box", data)
    return TextBox(**data)


def _underlay_from_dict(data: object) -> Underlay:
    """Rebuild an Underlay, refusing fields of the wrong type or out of range.

    The picture is only checked to be text. One that doesn't decode is
    drawn as a labelled placeholder (see the canvas's decode_underlay), so
    the plan still opens and the user can delete it; refusing the whole
    plan over it would lock them out of everything else in it. Width
    and height start at 1 because resizing scales by the starting size.
    """
    data = require_object("underlay", data)
    check_text("underlay", data, "image_png_b64", "name", "id")
    check_position("underlay", data, "x", "y")
    for name in ("width", "height"):
        check_number("underlay", data, name, 1, MAX_COORD)
    check_number("underlay", data, "opacity", 0, 1)
    check_bool("underlay", data, "locked")
    return Underlay(**data)


def _config_from_dict(data: dict) -> ConfigFile:
    """Rebuild a ConfigFile, defaulting unknown/absent formats to plain text.

    source_path may be null: exported project files strip it. It reads
    back as "", the field's own "none recorded", so an imported plan
    matches the one exported (found by the round-trip test, #58).
    """
    data = require_object("config", data)
    check_text("config", data, "filename", "content", "id", optional=("source_path",))
    if data.get("source_path") is None:
        data["source_path"] = ""
    try:
        # None, as a missing key: a plan that never stored a format.
        data["config_format"] = ConfigFormat(data.get("config_format") or "text")
    except ValueError:
        # A format from a newer build: the text is still worth having,
        # so it opens as plain text rather than failing the whole plan,
        # and the log says so (#202).
        logger.warning("Config %s has a format this build doesn't know, %s; "
                       "reading it as plain text",
                       shown(data["filename"]), shown(data.get("config_format")))
        data["config_format"] = ConfigFormat.PLAIN_TEXT
    return ConfigFile(**data)


def _vlan_from_dict(data: object) -> Vlan:
    """Rebuild a VLAN from the plan's catalog, refusing wrong-typed fields."""
    data = require_object("VLAN", data)
    check_number("VLAN", data, "vlan_id", VLAN_ID_MIN, VLAN_ID_MAX, integer=True)
    check_text("VLAN", data, "name", "id")
    return Vlan(**data)


def _subnet_from_dict(data: object) -> Subnet:
    """Rebuild a subnet, refusing wrong-typed fields.

    The CIDR is only checked to be text: validation already reports a
    malformed one by name rather than failing on it.
    """
    data = require_object("subnet", data)
    check_text("subnet", data, "cidr", "name", "id", optional=("vlan_id",))
    return Subnet(**data)


# Ports used to carry a media class, and to take their rate from it
# when no explicit figure was set. The classes are gone; the rates they
# stood for are not, and a plan written by an older build still names
# them. Decoding that naming is a storage-format concern, which is why
# the table lives here rather than in the domain.
_LEGACY_TYPE_SPEEDS_MBPS: dict[str, int | None] = {
    "wireless": None,   # never had a nominal rate to begin with
    "1g": 1_000,
    "10g": 10_000,
    "25g": 25_000,
    "100g": 100_000,
}


def _interface_from_dict(data: dict) -> Interface:
    """Rebuild an Interface, tolerating pre-MAC, pre-type, and pre-VLAN payloads.

    Fields of the wrong type or out of range are refused, as for the
    other plan objects (see persistence/checks.py).
    """
    data = require_object("port", data)
    check_text("port", data, "name", "id",
               optional=("ip_address", "subnet_id", "cage", "mac_address"))
    check_bool("port", data, "terminal")
    check_number("port", data, "access_vlan", VLAN_ID_MIN, VLAN_ID_MAX, integer=True)
    check_number_list("port", data, "trunk_vlans", VLAN_ID_MIN, VLAN_ID_MAX, integer=True)
    # The legacy rate fields are checked whether or not they are used,
    # so a file is either well formed or not, whatever else it holds.
    check_text("port", data, "interface_type")
    check_number("port", data, "speed_mbps_override", 0, MAX_SPEED_MBPS, optional=True)
    # Plans written before the rate became a field of its own carried it
    # as "speed_mbps_override": a figure only for ports the media class
    # did not cover, with everything else falling back to that class.
    # Promote the fallback to a stated rate so a port keeps running at
    # the speed it ran at before, and an unmeasured radio keeps none.
    legacy_type = data.pop("interface_type", "1g")
    legacy_speed = data.pop("speed_mbps_override", None)
    data.pop("type_label_override", None)  # the media name, no longer carried
    if "max_speed_mbps" not in data:
        data["max_speed_mbps"] = (
            legacy_speed
            if legacy_speed is not None
            else _LEGACY_TYPE_SPEEDS_MBPS.get(legacy_type, DEFAULT_MAX_SPEED_MBPS)
        )
    check_number("port", data, "max_speed_mbps", 0, MAX_SPEED_MBPS, optional=True)
    # Older plans predate VLAN support; default to plain access-mode VLAN 1.
    data["vlan_mode"] = check_choice("port", data, "vlan_mode", VlanMode, "access")
    data.setdefault("access_vlan", 1)
    # A VLAN is carried once: repeats an older build stored are dropped,
    # first-seen order kept, so a list never holds more than 4094 IDs.
    data["trunk_vlans"] = list(dict.fromkeys(data.get("trunk_vlans", [])))
    # The fitted module comes back as a plain dict from JSON; plans saved
    # before modules existed have none.
    if data.get("transceiver") is not None:
        data["transceiver"] = _transceiver_from_dict(data["transceiver"])
    # Older plans predate MACs; omitting the key lets the dataclass
    # default generate a fresh one.
    if not data.get("mac_address"):
        data.pop("mac_address", None)
    return Interface(**data)


# The port editor's ceiling: it takes up to 1,000,000 in Gbps. Anything
# the app lets you save has to load again, so the check can't be any
# tighter; it is still small enough that sums stay ordinary floats. The
# link dialog's field shares it, so it can show any figure a plan holds.
MAX_SPEED_MBPS = 1_000_000_000
# The Link dialog offers up to 200 km; this leaves room for older plans.
_MAX_LENGTH_M = 1_000_000


# Far past any optical band (1675 nm is the top of the U band).
_MAX_WAVELENGTH_NM = 100_000


def _transceiver_from_dict(data: object) -> Transceiver:
    """Rebuild the module fitted in a port, refusing fields of the wrong type."""
    data = require_object("module", data)
    check_text("module", data, "model", "standard", "form", "media",
               "manufacturer", "connector")
    check_number("module", data, "rate_mbps", 0, MAX_SPEED_MBPS, integer=True)
    check_number("module", data, "wavelength_nm", 0, _MAX_WAVELENGTH_NM, integer=True,
                 optional=True)
    check_number_map("module", data, "reach_m", 0, _MAX_LENGTH_M)
    return Transceiver(**data)


def _link_to_dict(link: Link) -> dict:
    data = asdict(link)
    data["link_type"] = link.link_type.value
    return data


def _link_from_dict(data: dict) -> Link:
    """Rebuild a Link, tolerating payloads written before auto speeds.

    Fields of the wrong type or out of range are refused.
    """
    data = require_object("link", data)
    check_text("link", data, "a_device_id", "b_device_id", "label", "id",
               optional=("a_interface_id", "b_interface_id", "cable"))
    check_number("link", data, "bandwidth_mbps", 0, MAX_SPEED_MBPS, optional=True)
    check_number("link", data, "length_m", 0, _MAX_LENGTH_M, optional=True)
    check_bool("link", data, "bandwidth_auto")
    # Absent: the Link default, Ethernet, rather than a malformed plan.
    data["link_type"] = check_choice("link", data, "link_type", LinkType,
                                     LinkType.ETHERNET.value)
    # Plans saved before speed auto-tracking existed: treat an already
    # recorded bandwidth as deliberate rather than silently starting to
    # overwrite it, and let links with no figure begin tracking.
    data.setdefault("bandwidth_auto", data.get("bandwidth_mbps") is None)
    return Link(**data)
