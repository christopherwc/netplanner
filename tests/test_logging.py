"""Tests for the logging system and verbose boundary exceptions.

Uses pytest's caplog for record inspection and tmp_path for the
rotating file handler, so no test touches the real log directory.
"""

import logging

import pytest

from netplanner.domain.entities import DeviceType


@pytest.fixture()
def ctrl():
    from unittest.mock import MagicMock

    from netplanner.app.controller import AppController

    return AppController(repository=MagicMock())


# ---------------------------------------------------------------- setup
def test_setup_logging_writes_to_file(tmp_path):
    from netplanner.log import setup_logging

    logger = setup_logging(log_dir=tmp_path)
    logging.getLogger("netplanner.test").info("hello from the test")
    for handler in logger.handlers:
        handler.flush()

    log_file = tmp_path / "netplanner.log"
    assert log_file.exists()
    content = log_file.read_text()
    assert "hello from the test" in content
    assert "INFO" in content
    assert "netplanner.test" in content  # origin module is recorded


def test_setup_logging_is_idempotent(tmp_path):
    """Calling setup twice must not duplicate handlers (= doubled lines)."""
    from netplanner.log import setup_logging

    logger = setup_logging(log_dir=tmp_path)
    first_count = len(logger.handlers)
    logger = setup_logging(log_dir=tmp_path)
    assert len(logger.handlers) == first_count


def test_setup_logging_survives_unwritable_dir(tmp_path):
    """An unusable log directory must degrade to console-only, not raise."""
    from netplanner.log import setup_logging

    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a directory")  # mkdir will fail
    logger = setup_logging(log_dir=blocked / "logs")
    assert logger.handlers  # console handler still present


def _close(logger):
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


def test_a_rotated_log_file_is_narrowed_to_its_owner(tmp_path):
    """Rotation opens a fresh file under the umask; it is narrowed too."""
    import os
    import stat

    from netplanner.log import setup_logging

    logger = setup_logging(log_dir=tmp_path)
    previous = os.umask(0o022)
    try:
        handler = next(h for h in logger.handlers if hasattr(h, "doRollover"))
        handler.doRollover()
    finally:
        os.umask(previous)
        _close(logger)
    assert (tmp_path / "netplanner.log.1").exists()
    assert stat.S_IMODE((tmp_path / "netplanner.log").stat().st_mode) == 0o600


def test_a_log_file_not_made_private_is_noted_in_the_log(tmp_path, monkeypatch):
    """The warnings from narrowing the log come before its file handler
    exists, so they are repeated once it does."""
    import os
    from pathlib import Path

    from netplanner.log import setup_logging

    def refuse(self, mode):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(Path, "chmod", refuse)
    previous = os.umask(0o022)  # the new log file is 0644, the directory 0700
    try:
        logger = setup_logging(log_dir=tmp_path / "logs")
    finally:
        os.umask(previous)
    try:
        for handler in logger.handlers:
            handler.flush()
        content = (tmp_path / "logs" / "netplanner.log").read_text()
    finally:
        _close(logger)
    assert "Could not make" in content
    assert "netplanner.log private" in content
    assert "logs private" not in content  # the directory was private already


def test_log_file_path_respects_env(tmp_path, monkeypatch):
    from netplanner.log import log_file_path

    monkeypatch.setenv("NETPLANNER_LOG_DIR", str(tmp_path))
    assert log_file_path() == tmp_path / "netplanner.log"


# ---------------------------------------------------------- controller logs
def test_add_device_is_logged(ctrl, caplog):
    with caplog.at_level(logging.INFO, logger="netplanner"):
        ctrl.add_device("rtr1", DeviceType.ROUTER, 10, 20)
    assert any(
        "rtr1" in record.message and "router" in record.message
        for record in caplog.records
    )


def test_delete_device_logs_cascade_count(ctrl, caplog):
    from netplanner.domain.entities import LinkType

    a = ctrl.add_device("rtr1", DeviceType.ROUTER, 0, 0)
    b = ctrl.add_device("sw1", DeviceType.SWITCH, 100, 0)
    ctrl.add_link(a.id, b.id, LinkType.ETHERNET)
    with caplog.at_level(logging.INFO, logger="netplanner"):
        ctrl.delete_device(a.id)
    assert any(
        "rtr1" in r.message and "1 attached link" in r.message for r in caplog.records
    )


def test_command_stack_logs_descriptions(ctrl, caplog):
    with caplog.at_level(logging.DEBUG, logger="netplanner"):
        ctrl.add_device("sw1", DeviceType.SWITCH, 0, 0)
        ctrl.undo()
        ctrl.redo()
    messages = [r.message for r in caplog.records]
    assert any(m.startswith("Command:") for m in messages)
    assert any(m.startswith("Undo:") for m in messages)
    assert any(m.startswith("Redo:") for m in messages)


# ------------------------------------------------------------- persistence
def test_save_and_load_are_logged(tmp_path, caplog):
    from netplanner.app.controller import AppController
    from netplanner.persistence.repository import PlanRepository

    repo = PlanRepository(db_path=tmp_path / "log.db")
    ctrl = AppController(repository=repo)
    ctrl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    with caplog.at_level(logging.INFO, logger="netplanner"):
        ctrl.save()
        ctrl.load(ctrl.plan.id)
    messages = " | ".join(r.message for r in caplog.records)
    assert "Saving plan" in messages
    assert "1 devices" in messages
    assert "Loading plan id=" in messages


def test_load_missing_plan_raises_verbose_persistence_error(tmp_path, caplog):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.repository import PlanRepository

    repo = PlanRepository(db_path=tmp_path / "log.db")
    with (
        caplog.at_level(logging.INFO, logger="netplanner"),
        pytest.raises(PersistenceError) as excinfo,
    ):
        repo.load("no-such-id")
    # The message alone must identify the id and the database searched.
    assert "no-such-id" in str(excinfo.value)
    assert "log.db" in str(excinfo.value)


def test_corrupt_project_file_error_names_file_and_position(tmp_path):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project

    bad = tmp_path / "broken.netplan"
    bad.write_text('{"name": "x", INVALID JSON')
    with pytest.raises(PersistenceError) as excinfo:
        load_project(bad)
    message = str(excinfo.value)
    assert "broken.netplan" in message
    assert "line" in message  # JSON position is part of the message


def test_project_file_wrong_structure_is_distinguished(tmp_path):
    """Valid JSON that isn't a plan gets its own message, not a JSON error."""
    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project

    not_a_plan = tmp_path / "other.netplan"
    not_a_plan.write_text('{"totally": "unrelated"}')
    with pytest.raises(PersistenceError) as excinfo:
        load_project(not_a_plan)
    assert "does not look like a NetPlanner plan" in str(excinfo.value)


def test_unreadable_project_file_error_names_path(tmp_path):
    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project

    with pytest.raises(PersistenceError) as excinfo:
        load_project(tmp_path / "missing.netplan")
    assert "missing.netplan" in str(excinfo.value)


# ------------------------------------------------------------------ export
def test_export_to_unwritable_path_raises_verbose_export_error(ctrl, tmp_path):

    from netplanner.errors import ExportError

    ctrl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    bad_path = tmp_path / "no" / "such" / "dir" / "out.pdf"
    with pytest.raises(ExportError) as excinfo:
        ctrl.export_to_pdf(bad_path)
    message = str(excinfo.value)
    assert "out.pdf" in message
    assert "Untitled plan" in message or "plan" in message


def test_export_logs_plan_and_scene_dimensions(ctrl, tmp_path, caplog):
    ctrl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    with caplog.at_level(logging.INFO, logger="netplanner"):
        ctrl.export_to_png(tmp_path / "ok.png")
    assert any(
        "PNG" in r.message and "1 devices" in r.message for r in caplog.records
    )


# ------------------------------------------------------------------ layout
def test_layout_fallback_logs_warning(ctrl, caplog, monkeypatch):
    import networkx as nx

    def explode(*args, **kwargs):
        raise ImportError("No module named 'numpy'")

    monkeypatch.setattr(nx, "spring_layout", explode)
    ctrl.add_device("sw1", DeviceType.SWITCH, 0, 0)
    with caplog.at_level(logging.WARNING, logger="netplanner"):
        ctrl.run_auto_layout()
    assert any(
        "circle fallback" in r.message and "numpy" in r.message
        for r in caplog.records
    )


def test_unknown_layout_algorithm_logs_error(caplog):
    from netplanner.domain.entities import Device
    from netplanner.domain.layout import auto_layout
    from netplanner.domain.model import NetworkPlan

    plan = NetworkPlan("x")
    plan.add_device(Device(name="d0"))
    with caplog.at_level(logging.ERROR, logger="netplanner"), pytest.raises(ValueError):
        auto_layout(plan, "bogus")
    assert any("bogus" in r.message for r in caplog.records)


# ------------------------------------------------------------ config import
def test_config_import_missing_file_raises_verbose_error(tmp_path):
    from netplanner.app.controller import AppController
    from netplanner.errors import ConfigImportError

    with pytest.raises(ConfigImportError) as excinfo:
        AppController.read_config_file(tmp_path / "nope.cfg")
    assert "nope.cfg" in str(excinfo.value)


def test_config_import_logs_detected_format(tmp_path, caplog):
    from netplanner.app.controller import AppController

    path = tmp_path / "r.rsc"
    path.write_text("# by RouterOS\n/interface bridge add name=br0\n")
    with caplog.at_level(logging.INFO, logger="netplanner"):
        AppController.read_config_file(path)
    assert any("mikrotik" in r.message for r in caplog.records)


# --------------------------------------------------------------- exceptions
def test_error_types_chain_their_cause(tmp_path):
    """A wrapped I/O error keeps the original exception chained, so the
    log's traceback reaches the true origin. (A plan that can't be
    rebuilt is the exception: its error is logged short and not
    chained; see netplanner/errors.py.)"""
    from netplanner.errors import PersistenceError
    from netplanner.persistence.project_file import load_project

    try:
        load_project(tmp_path / "absent.netplan")
    except PersistenceError as exc:
        assert isinstance(exc.__cause__, OSError)
    else:
        pytest.fail("expected PersistenceError")


def test_netplanner_error_hierarchy():
    from netplanner.errors import (
        ConfigImportError,
        ExportError,
        NetPlannerError,
        PersistenceError,
    )

    for error_type in (PersistenceError, ExportError, ConfigImportError):
        assert issubclass(error_type, NetPlannerError)


def test_repository_constructs_with_default_path(tmp_path, monkeypatch):
    """Regression test: PlanRepository() with no argument is the real app's
    startup path, but every other test passes an explicit db_path — so a
    broken default_db_path reference shipped despite 86 green tests. This
    exercises the no-argument constructor under a redirected XDG home."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    from netplanner.persistence.repository import PlanRepository

    repo = PlanRepository()  # must not raise
    assert repo.db_path == tmp_path / "netplanner" / "plans.db"


def test_controller_constructs_with_default_repository(tmp_path, monkeypatch):
    """Same regression one level up: AppController() with no repository is
    exactly what main() runs at startup."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    from netplanner.app.controller import AppController

    ctrl = AppController()  # must not raise
    assert ctrl.repository.db_path == tmp_path / "netplanner" / "plans.db"


def test_a_failure_summary_needs_no_path_stat(monkeypatch):
    """Naming where a load failed must not touch the file system through
    Path: on Python 3.12 Path.resolve calls Path.stat, and a report that
    can itself raise would hide the failure it describes."""
    from pathlib import Path

    from netplanner.persistence.checks import failure_frames, failure_summary

    try:
        raise ValueError("unreadable")
    except ValueError as err:
        exc = err
    monkeypatch.setattr(Path, "stat", lambda self, **kw: (_ for _ in ()).throw(
        AssertionError("Path.stat must not be called")))
    assert "in test_a_failure_summary_needs_no_path_stat" in failure_summary(exc)
    assert "test_logging.py" in failure_frames(exc)
