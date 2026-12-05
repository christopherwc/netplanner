"""Stored plans record when they were last saved (#213)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from unittest.mock import patch

from netplanner.domain.model import NetworkPlan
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


def test_a_database_from_before_save_times_gains_the_column(tmp_path):
    """create_all() never alters a table that exists, so an older file
    has its column added on open, and its plans list with no time until
    they are saved again; nothing else about them changes."""
    db = tmp_path / "plans.db"
    plan = NetworkPlan(name="Old site")
    with PlanRepository(db) as repo:
        repo.save(plan)
    con = sqlite3.connect(db)
    try:
        with con:
            con.execute("ALTER TABLE plans DROP COLUMN saved_at")
        assert "saved_at" not in {r[1] for r in con.execute("PRAGMA table_info(plans)")}
    finally:
        con.close()

    with PlanRepository(db) as repo:
        assert repo.list_plans() == [StoredPlan(plan.id, "Old site", None)]
        assert repo.load(plan.id).name == "Old site"
        repo.save(plan)
        assert _saved_at(repo, plan.id) is not None
    # Opening it again finds the column there and adds nothing.
    with PlanRepository(db) as repo:
        assert _saved_at(repo, plan.id) is not None
