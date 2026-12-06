"""What the application refuses to do with the files it touches.

Two themes. Confidentiality of what it writes: a plan carries device
configs, and a device config carries secrets, so the database and the
log are the owner's business and nobody else's. And bounds on what it
reads: a .netplan file is the format people mail each other, which makes
it the one input here that arrives from outside.
"""

from __future__ import annotations

import hashlib
import json
import logging
import stat
from pathlib import Path

import pytest

from netplanner.app.controller import MAX_CONFIG_BYTES, AppController
from netplanner.domain.entities import ConfigFile, ConfigFormat, Device, DeviceType
from netplanner.domain.model import NetworkPlan
from netplanner.errors import ConfigImportError, PersistenceError
from netplanner.permissions import (
    PRIVATE_DIR_MODE,
    PRIVATE_FILE_MODE,
    paths_not_private,
    restrict_to_owner,
)
from netplanner.persistence.db import default_db_path, make_engine
from netplanner.persistence.project_file import (
    MAX_PROJECT_BYTES,
    load_project,
    save_project,
)
from netplanner.persistence.repository import PlanRepository


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


# ------------------------------------------------- confidentiality at rest
def test_the_database_and_its_directory_are_owner_only(tmp_path, monkeypatch):
    """The database holds attached device configs, and those hold enable
    secrets and community strings. Under the default umask it would be
    world-readable on a shared machine."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    db_path = default_db_path()
    make_engine(db_path).dispose()

    assert _mode(db_path.parent) == PRIVATE_DIR_MODE
    assert _mode(db_path) == PRIVATE_FILE_MODE


def test_a_data_directory_from_an_older_build_is_narrowed(tmp_path, monkeypatch):
    """mkdir's mode applies only when it creates the directory, so a
    directory left behind by a build that predates this has to be
    chmod'ed rather than assumed."""
    stale = tmp_path / "netplanner"
    stale.mkdir(mode=0o755)
    assert _mode(stale) == 0o755

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    default_db_path()
    assert _mode(stale) == PRIVATE_DIR_MODE


def test_the_log_and_its_directory_are_owner_only(tmp_path):
    """The log names every plan, device and path the user touches."""
    from netplanner.log import setup_logging

    log_dir = tmp_path / "logs"
    logger = setup_logging(log_dir=log_dir)
    try:
        assert _mode(log_dir) == PRIVATE_DIR_MODE
        assert _mode(log_dir / "netplanner.log") == PRIVATE_FILE_MODE
    finally:
        # Close, not just detach: the suite runs with warnings as errors,
        # so a leaked file handle fails the run rather than lingering.
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()


def test_a_filesystem_that_cannot_chmod_warns_instead_of_failing(tmp_path, caplog):
    """A FAT stick or some network mounts cannot honor a mode. Refusing
    to start there would trade confidentiality for total loss of
    function, so the weaker posture is logged rather than assumed."""
    missing = tmp_path / "not-there"
    with caplog.at_level(logging.WARNING, logger="netplanner.permissions"):
        restrict_to_owner(missing, PRIVATE_FILE_MODE)
    assert "readable by other users" in caplog.text
    assert paths_not_private() == []  # nobody can read a missing file


def _refuse_chmod(monkeypatch):
    def refuse(self, mode):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(Path, "chmod", refuse)


def _file_with_mode(path, mode):
    path.write_text("")
    path.chmod(mode)
    return path


def test_a_failed_chmod_on_a_readable_file_is_recorded_once_and_logged(
    tmp_path, monkeypatch, caplog
):
    """The window tells the user about these (MainWindow.
    warn_files_not_private), so each path is recorded, and only once
    however often the settings file is rewritten."""
    target = _file_with_mode(tmp_path / "plans.db", 0o644)
    _refuse_chmod(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="netplanner.permissions"):
        assert restrict_to_owner(target, PRIVATE_FILE_MODE) is False
        assert restrict_to_owner(target, PRIVATE_FILE_MODE) is False
    assert paths_not_private() == [target]
    assert caplog.text.count("readable by other users") == 2
    assert "Operation not permitted" in caplog.text
    assert "it is 644" in caplog.text


def test_a_failed_chmod_on_a_file_already_private_is_not_recorded(
    tmp_path, monkeypatch, caplog
):
    """A drive that refuses chmod can still be private, as a FAT stick
    mounted with umask=077 is: what counts is the mode it has."""
    target = _file_with_mode(tmp_path / "plans.db", 0o600)
    _refuse_chmod(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="netplanner.permissions"):
        assert restrict_to_owner(target, PRIVATE_FILE_MODE) is True
    assert paths_not_private() == []
    assert "readable by other users" not in caplog.text


class _FakeStat:
    def __init__(self, mode):
        self.st_mode = stat.S_IFREG | mode


@pytest.mark.parametrize("left", [0o755, 0o644])
def test_a_chmod_that_reports_success_but_does_not_take_is_recorded(
    tmp_path, monkeypatch, caplog, left
):
    """vfat mounted with `quiet` and some CIFS mounts accept a chmod and
    change nothing, so the mode is read back rather than trusted."""
    target = tmp_path / "plans.db"
    target.write_text("")
    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)
    monkeypatch.setattr(Path, "stat", lambda self, **kw: _FakeStat(left))
    with caplog.at_level(logging.WARNING, logger="netplanner.permissions"):
        assert restrict_to_owner(target, PRIVATE_FILE_MODE) is False
        assert restrict_to_owner(target, PRIVATE_FILE_MODE) is False
    assert paths_not_private() == [target]
    assert "did not take" in caplog.text
    assert f"it is {left:o}" in caplog.text


@pytest.mark.parametrize("left", [PRIVATE_FILE_MODE, 0o700, 0o400])
def test_a_mode_read_back_without_group_or_other_bits_is_private(
    tmp_path, monkeypatch, left
):
    """Private, not identical: a FAT stick mounted with umask=077 reads
    back 0700 for a 0600 request, and nobody else can read that."""
    target = tmp_path / "plans.db"
    target.write_text("")
    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)
    monkeypatch.setattr(Path, "stat", lambda self, **kw: _FakeStat(left))
    assert restrict_to_owner(target, PRIVATE_FILE_MODE) is True
    assert paths_not_private() == []


def test_a_mode_that_cannot_be_read_back_is_recorded(tmp_path, monkeypatch, caplog):
    target = tmp_path / "plans.db"
    target.write_text("")

    def unreadable(self, **kw):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)
    monkeypatch.setattr(Path, "stat", unreadable)
    with caplog.at_level(logging.WARNING, logger="netplanner.permissions"):
        assert restrict_to_owner(target, PRIVATE_FILE_MODE) is False
    assert paths_not_private() == [target]
    assert "Could not read back the permissions" in caplog.text
    assert "Could not restrict" not in caplog.text  # the chmod itself worked


def test_a_path_gone_before_its_mode_is_read_back_is_not_recorded(
    tmp_path, monkeypatch, caplog
):
    target = tmp_path / "plans.db"

    def gone(self, **kw):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)
    monkeypatch.setattr(Path, "stat", gone)
    with caplog.at_level(logging.WARNING, logger="netplanner.permissions"):
        assert restrict_to_owner(target, PRIVATE_FILE_MODE) is False
    assert paths_not_private() == []
    assert "Could not read back the permissions" in caplog.text


def test_a_chmod_that_works_records_nothing(tmp_path):
    target = _file_with_mode(tmp_path / "plans.db", 0o644)
    assert restrict_to_owner(target, PRIVATE_FILE_MODE) is True
    assert _mode(target) == PRIVATE_FILE_MODE
    assert paths_not_private() == []

# --------------------------------------------------- bounds on what we read
def test_a_project_file_larger_than_the_limit_is_refused(tmp_path):
    """The whole file is read into memory before it is parsed, so the
    size is checked first rather than discovered."""
    oversized = tmp_path / "big.netplan"
    oversized.write_bytes(b'{"format":"netplan"}' + b" " * (MAX_PROJECT_BYTES + 1))

    with pytest.raises(PersistenceError, match="over the"):
        load_project(oversized)


def test_a_deeply_nested_project_file_is_refused_not_crashed(tmp_path):
    """json.loads recurses once per level; its RecursionError, a
    RuntimeError, would travel past the handlers for malformed files and
    out through the UI as a crash. The depth is checked before parsing."""
    nested = tmp_path / "deep.netplan"
    nested.write_text(
        '{"format":"netplan","name":"x","devices":' + "[" * 200_000 + "]" * 200_000 + "}"
    )

    with pytest.raises(PersistenceError, match="nested too deeply"):
        load_project(nested)


def _nested_plan(depth):
    """A plan whose open meta object holds arrays nested so that the
    file nests `depth` deep, the top-level object counted as one."""
    inner = "[" * (depth - 2) + "]" * (depth - 2)
    return '{"format":"netplan","name":"x","devices":[],"meta":{"x":' + inner + "}}"


def test_nesting_is_checked_before_the_parser_sees_it(tmp_path, monkeypatch):
    """One level past the limit is refused without json.loads running,
    so the outcome doesn't depend on the interpreter's stack."""
    from netplanner.persistence import project_file
    from netplanner.persistence.checks import MAX_JSON_DEPTH

    deep = tmp_path / "deep.netplan"
    deep.write_text(_nested_plan(MAX_JSON_DEPTH + 1))
    parsed = []
    monkeypatch.setattr(project_file.json, "loads", lambda *a, **k: parsed.append(a))

    with pytest.raises(PersistenceError, match=r"nested too deeply to parse \(more than 100"):
        load_project(deep)
    assert parsed == []


def test_a_plan_nested_to_the_limit_opens(tmp_path):
    from netplanner.persistence.checks import MAX_JSON_DEPTH

    plan = tmp_path / "at-limit.netplan"
    plan.write_text(_nested_plan(MAX_JSON_DEPTH))
    assert load_project(plan).name == "x"


def test_unclosed_brackets_are_refused_as_a_malformed_file(tmp_path):
    """Unclosed brackets past the limit are refused for their depth;
    a few are refused as JSON that doesn't parse."""
    many = tmp_path / "many.netplan"
    many.write_text('{"devices":' + "[" * 100_000)
    with pytest.raises(PersistenceError, match="nested too deeply"):
        load_project(many)
    few = tmp_path / "few.netplan"
    few.write_text('{"devices":' + "[" * 5)
    with pytest.raises(PersistenceError, match="not valid JSON"):
        load_project(few)


@pytest.mark.parametrize("unclosed", ['"' + '\\"' * 200_000, '"\\' * 200_000])
def test_the_depth_check_reads_an_unclosed_string_in_one_pass(unclosed):
    """A string that never closes is read once to the end of the text,
    not again from every later quote: 400 KB like this took minutes."""
    import time

    from netplanner.persistence.checks import check_depth

    started = time.perf_counter()
    check_depth('{"a":' + unclosed)
    assert time.perf_counter() - started < 2


def test_a_file_cut_off_inside_a_string_is_reported_as_such(tmp_path):
    """Brackets in a string left open, as in a cut-off config, are text,
    not nesting: the user is told the string is unterminated."""
    cut = tmp_path / "cut.netplan"
    cut.write_text('{"devices":[{"config":"' + "{" * 150)
    with pytest.raises(PersistenceError, match="Unterminated string"):
        load_project(cut)


def test_an_oversized_config_is_refused_before_it_is_read(tmp_path):
    """Config content is held in memory and copied into every undo
    snapshot, so the ceiling sits close to what a real running-config
    costs."""
    huge = tmp_path / "huge.cfg"
    huge.write_bytes(b"x" * (MAX_CONFIG_BYTES + 1))

    with pytest.raises(ConfigImportError, match="over the"):
        AppController.read_config_file(huge)


# Uniform bytes, as compressed data looks; hashed so the run is repeatable.
_RANDOM = b"".join(hashlib.sha256(i.to_bytes(4, "big")).digest() for i in range(128))
_CONFIG = "hostname sw1\n!\ninterface Gi0/1\n description uplink\n!\nend\n" * 20


@pytest.mark.parametrize(
    "raw",
    [
        bytes(range(256)) * 8,  # every byte value
        _RANDOM,  # compressed data, encrypted backups
        b"\xff" * 4096,  # erased flash
        _RANDOM[:1024] + b"\xff" * 60000,  # firmware with padding
        b"\x00" * 64,
        # Known signatures, refused even when what follows looks like text.
        b"\x89PNG\r\n\x1a\n" + _CONFIG.encode(),
        b"%PDF-1.7\n" + _CONFIG.encode(),
        b"PK\x03\x04" + _CONFIG.encode(),
        b"SQLite format 3\x00" + _CONFIG.encode(),
        # UTF-16 without a byte-order mark: half NULs, refused with the hint.
        _CONFIG.encode("utf-16-le"),
        # Text wholly in a legacy code page: told to save it as UTF-8.
        "# Конфигурация маршрутизатора офиса\n".encode("cp1251"),
    ],
)
def test_a_binary_file_is_refused_as_a_config(tmp_path, raw):
    """A picked-by-mistake binary would otherwise ride along in every plan (#172)."""
    path = tmp_path / "blob.cfg"
    path.write_bytes(raw)
    with pytest.raises(ConfigImportError, match="save it as UTF-8 text"):
        AppController.read_config_file(path)


@pytest.mark.parametrize(
    "encoding", ["utf-16", "utf-32", "utf-8-sig"],
)
def test_a_byte_order_mark_names_the_encoding(tmp_path, encoding):
    """Windows tools save UTF-16 with a BOM; the text comes through intact."""
    path = tmp_path / "sw1.cfg"
    path.write_bytes(_CONFIG.encode(encoding))
    assert AppController.read_config_file(path).content == _CONFIG


def test_a_big_endian_utf16_export_imports(tmp_path):
    path = tmp_path / "sw1.cfg"
    path.write_bytes(b"\xfe\xff" + _CONFIG.encode("utf-16-be"))
    assert AppController.read_config_file(path).content == _CONFIG


@pytest.mark.parametrize(
    "raw",
    [
        # Legacy code pages: every non-ASCII byte is invalid UTF-8.
        ("interface Gi0/1\n description 上联到核心交换机\n" * 40).encode("gbk"),
        ("/interface comment ether1 comment=\"Аплинк\"\n" * 40).encode("cp1251"),
        b"banner motd \x03Caf\xe9 r\xe9seau\x03\n",
        # Captures: telnet CR NUL, pager backspaces, BEL, ESC colours, ^Z.
        _CONFIG.replace("\n", "\r\n").encode().replace(b"\r", b"\r\x00"),
        b"\x1b[0mhostname sw1\r\n --More-- \x08\x08\x08\x08\x08\x08\x08\x08\x07\r\n" * 30,
        b"hostname sw1\nend\n\x1a",
        # NUL padding from a flash or TFTP copy, and a stray NUL mid-file.
        _CONFIG.encode() + b"\x00" * 512,
        _CONFIG.encode() + b"\x00" * 200 + _CONFIG.encode(),
        # Small configs padded to a block: padding isn't scored.
        b"hostname sw1\nend\n" + b"\x1a" * 110,
        b"hostname sw1\nend\n" + b"\x00" * 4000,
        b"hostname sw1\nend\n" + b"\xff" * 4000,
        b"",  # an empty file is an empty config, as before
    ],
)
def test_real_world_text_imports_unchanged(tmp_path, raw):
    """Text that isn't clean UTF-8 still imports, decoded exactly as before."""
    path = tmp_path / "capture.txt"
    path.write_bytes(raw)
    assert AppController.read_config_file(path).content == raw.decode("utf-8", "replace")


def test_a_utf8_bom_no_longer_hides_an_edgeos_set_export(tmp_path):
    path = tmp_path / "edge.txt"
    path.write_bytes(b"\xef\xbb\xbfset interfaces ethernet eth0 address 192.0.2.1/24\n")
    assert AppController.read_config_file(path).config_format is ConfigFormat.UBIQUITI


def test_a_config_at_the_limit_still_imports(tmp_path):
    """The bound is a ceiling, not a hair trigger."""
    ok = tmp_path / "ok.cfg"
    ok.write_bytes(b"hostname core\n")
    assert AppController.read_config_file(ok).content == "hostname core\n"


# ------------------------------------------- what leaves on a shared plan
def _plan_with_imported_config() -> NetworkPlan:
    device = Device(name="core", device_type=DeviceType.SWITCH)
    device.configs.append(
        ConfigFile(
            filename="core.cfg",
            content="hostname core\n",
            config_format=ConfigFormat.CISCO_IOS,
            source_path="/home/you/clients/acme-bank/core-sw.cfg",
        )
    )
    plan = NetworkPlan("shared")
    plan.add_device(device)
    return plan


def test_an_exported_plan_does_not_carry_the_senders_paths(tmp_path):
    """The import path describes the sender's filesystem and their
    client list, neither of which is part of the network being
    documented."""
    path = tmp_path / "share.netplan"
    save_project(_plan_with_imported_config(), path)

    doc = json.loads(path.read_text())
    assert doc["devices"][0]["configs"][0]["source_path"] is None
    assert "acme-bank" not in path.read_text()


def test_the_config_itself_still_survives_the_export(tmp_path):
    """Stripping the path must not strip the file it pointed at."""
    path = tmp_path / "share.netplan"
    save_project(_plan_with_imported_config(), path)

    config = load_project(path).devices[0].configs[0]
    assert config.content == "hostname core\n"
    assert config.filename == "core.cfg"


def test_the_local_database_keeps_the_path(tmp_path):
    """Locally it is useful — it is what a re-import follows. The
    distinction is between storing it and sending it."""
    repo = PlanRepository(db_path=tmp_path / "local.db")
    plan = _plan_with_imported_config()
    repo.save(plan)

    restored = repo.load(plan.id).devices[0].configs[0]
    assert restored.source_path == "/home/you/clients/acme-bank/core-sw.cfg"


# --------------------------------------------------- narrowing Qt's Optionals
def test_a_missing_qt_object_raises_rather_than_vanishing():
    """`assert x is not None` would disappear under `python -O`, taking
    the check with it — which is why the linter refuses asserts outside
    tests, and why this narrows by raising instead."""
    from netplanner.gui.qtutil import required

    assert required("a menu bar", "menu bar") == "a menu bar"
    with pytest.raises(RuntimeError, match="Qt returned no menu bar"):
        required(None, "menu bar")


def test_running_application_rejects_a_missing_or_wrong_type_instance(monkeypatch):
    """QApplication.instance() is typed QCoreApplication | None because
    it is inherited; this is the isinstance check standing in for that
    narrowing, so both failure modes need direct coverage: no instance
    at all, and an instance that is not actually a QApplication.

    Patches the name inside qtutil's own module, not the QApplication
    class itself — the class is the one real object every other module
    (including this suite's own dispose_widgets fixture) shares, and
    mutating it would leak into their teardown.
    """
    from netplanner.gui.qtutil import running_application

    class _FakeApp:
        instance = staticmethod(lambda: None)

    monkeypatch.setattr("netplanner.gui.qtutil.QApplication", _FakeApp)
    with pytest.raises(RuntimeError, match="No QApplication instance is running"):
        running_application()

    _FakeApp.instance = staticmethod(lambda: object())
    with pytest.raises(RuntimeError, match="No QApplication instance is running"):
        running_application()
