"""Stored plans record when they were last saved (#213)."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from netplanner.domain.model import NetworkPlan
from netplanner.errors import PersistenceError
from netplanner.persistence.repository import PlanRepository, StoredPlan


def _saved_at(repo: PlanRepository, plan_id: str) -> str | None:
    [row] = [p for p in repo.list_plans() if p.plan_id == plan_id]
    return row.saved_at


def test_a_save_records_the_time_in_utc(tmp_path):
    plan = NetworkPlan(name="Site")
    with PlanRepository(tmp_path / "plans.db") as repo:
        before = datetime.now(UTC).replace(microsecond=0)
        repo.save(plan)
        after = datetime.now(UTC)
        stamp = _saved_at(repo, plan.id)
    assert stamp is not None
    when = datetime.fromisoformat(stamp)
    assert when.utcoffset() is not None and when.utcoffset().total_seconds() == 0
    assert before <= when <= after


def test_saving_again_moves_the_time_on(tmp_path):
    plan = NetworkPlan(name="Site")
    first = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    second = datetime(2026, 2, 3, 4, 5, 6, tzinfo=UTC)
    with (PlanRepository(tmp_path / "plans.db") as repo,
          patch("netplanner.persistence.repository.datetime") as clock):
        clock.now.return_value = first
        repo.save(plan)
        assert _saved_at(repo, plan.id) == "2026-01-02T03:04:05+00:00"
        clock.now.return_value = second
        repo.save(plan)
        assert _saved_at(repo, plan.id) == "2026-02-03T04:05:06+00:00"


def _old_database(db, plan_id: str, name: str) -> None:
    """A plans.db as builds before #213 made it: no saved_at column.
    Made with CREATE TABLE, so no newer SQLite's DROP COLUMN is needed."""
    con = sqlite3.connect(db)
    try:
        with con:
            con.execute("CREATE TABLE plans (id VARCHAR(32) NOT NULL PRIMARY KEY, "
                        "name VARCHAR(255) NOT NULL, meta JSON NOT NULL)")
            con.execute("CREATE TABLE devices (id VARCHAR(32) NOT NULL PRIMARY KEY, "
                        "plan_id VARCHAR(32) NOT NULL REFERENCES plans (id), "
                        "payload JSON NOT NULL)")
            con.execute("CREATE TABLE links (id VARCHAR(32) NOT NULL PRIMARY KEY, "
                        "plan_id VARCHAR(32) NOT NULL REFERENCES plans (id), "
                        "payload JSON NOT NULL)")
            con.execute("INSERT INTO plans VALUES (?, ?, ?)", (plan_id, name, "{}"))
    finally:
        con.close()


def test_a_database_from_before_save_times_gains_the_column(tmp_path):
    """create_all() never alters a table that exists, so an older file
    has its column added on open, and its plans list with no time until
    they are saved again; nothing else about them changes."""
    db = tmp_path / "plans.db"
    plan = NetworkPlan(name="Old site")
    _old_database(db, plan.id, "Old site")

    with PlanRepository(db) as repo:
        assert repo.list_plans() == [StoredPlan(plan.id, "Old site", None)]
        assert repo.load(plan.id).name == "Old site"
        repo.save(plan)
        assert _saved_at(repo, plan.id) is not None
    # Opening it again finds the column there and adds nothing.
    with PlanRepository(db) as repo:
        assert _saved_at(repo, plan.id) is not None


def test_a_column_another_instance_added_first_is_not_an_error(tmp_path):
    """Two instances opening one older file can both find the column
    missing; the second one's ALTER fails, and the column is there."""
    from netplanner.persistence import db as db_module

    db = tmp_path / "plans.db"
    plan = NetworkPlan(name="Shared")
    _old_database(db, plan.id, "Shared")
    with PlanRepository(db):
        pass  # the first instance adds the column
    real = db_module._missing_columns
    calls = iter([list(db_module._ADDED_COLUMNS)])  # the second saw it missing

    def stale_then_real(engine):
        return next(calls, None) or real(engine)

    with patch.object(db_module, "_missing_columns", stale_then_real), \
         PlanRepository(db) as repo:
        assert [p.name for p in repo.list_plans()] == ["Shared"]


def test_a_column_that_cannot_be_added_is_reported(tmp_path):
    """Whatever stops the ALTER (a read-only file, a full disk), a column
    still missing afterwards is reported, naming it, and the engine is
    closed. Runs as root too, unlike the read-only test below."""
    from netplanner.persistence import db as db_module

    db = tmp_path / "plans.db"
    _old_database(db, "p1", "Old site")
    failing = (("plans", "saved_at", "ALTER TABLE plans ADD COLUMN saved_at NOT A TYPE ("),)
    with patch.object(db_module, "_ADDED_COLUMNS", failing), \
         patch.object(db_module.Engine, "dispose", autospec=True,
                      side_effect=db_module.Engine.dispose) as dispose, \
         pytest.raises(PersistenceError, match=r"older version.*plans\.saved_at"):
        PlanRepository(db)
    dispose.assert_called_once()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="root can write a read-only file")
def test_an_older_database_that_cannot_be_written_says_so(tmp_path):
    db = tmp_path / "plans.db"
    _old_database(db, "p1", "Old site")
    db.chmod(0o400)
    try:
        with pytest.raises(PersistenceError, match=r"older version.*plans\.saved_at"):
            PlanRepository(db)
    finally:
        db.chmod(0o600)
