"""#202: File → Open saved plan… opens a plan stored in the local database.

File → Save has always written to the database, but nothing in the
window read a plan back, so a saved plan was out of reach after a
restart. Every modal here is patched: an unanswered one would hang the
suite.
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType
from netplanner.errors import PersistenceError
from netplanner.gui.saved_plans_dialog import SavedPlanEntry, SavedPlansDialog
from netplanner.persistence.repository import PlanRepository, StoredPlan

Button = QMessageBox.StandardButton
MW = "netplanner.gui.main_window"


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture()
def controller(tmp_path):
    c = AppController(repository=PlanRepository(tmp_path / "plans.db"))
    yield c
    c.close()


@pytest.fixture()
def window(app, controller, tmp_path):
    from netplanner.gui.main_window import MainWindow

    w = MainWindow(controller, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    yield w
    controller.commands.mark_clean()
    w.close()
    w.deleteLater()


def _store(controller: AppController, name: str, devices: int = 1) -> str:
    """Save a plan called `name` with `devices` switches; return its id."""
    controller.new_plan(name)
    for i in range(devices):
        controller.add_device(f"sw{i}", DeviceType.SWITCH, i * 100, 0)
    controller.save()
    return controller.plan.id


def _choose(plan_id: str | None, accepted: bool = True):
    """Patch the dialog so it answers as if the user picked `plan_id`."""
    def fake_exec(dialog):
        fake_exec.entries = [
            dialog.list.item(row).data(Qt.ItemDataRole.UserRole)
            for row in range(dialog.list.count())
        ]
        return 1 if accepted else 0

    fake_exec.entries = None
    return (patch(f"{MW}.SavedPlansDialog.exec", fake_exec),
            patch(f"{MW}.SavedPlansDialog.selected_plan_id", lambda _d: plan_id),
            fake_exec)


def _file_action(window, text: str):
    menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "&File")
    return next(a for a in menu.actions() if a.text() == text)


def test_the_file_menu_has_the_entry_next_to_open_project(window):
    menu = next(a.menu() for a in window.menuBar().actions() if a.text() == "&File")
    texts = [a.text() for a in menu.actions()]
    at = texts.index("Open sa&ved plan…")
    assert texts[at + 1] == "&Open project…"
    action = _file_action(window, "Open sa&ved plan…")
    assert action.shortcut() == QKeySequence(QKeySequence.StandardKey.Open)
    # No other action in the window claims the same keys.
    keys = action.shortcut()
    others = [a for a in window.findChildren(type(action))
              if a is not action and not keys.isEmpty() and a.shortcut() == keys]
    assert others == []


def test_the_controller_lists_what_is_stored(controller):
    assert controller.saved_plans() == []
    a = _store(controller, "Alpha")
    b = _store(controller, "Beta")
    assert sorted(p[:2] for p in controller.saved_plans()) == sorted([(a, "Alpha"), (b, "Beta")])


def test_opening_a_saved_plan_replaces_the_current_one(window, controller):
    wanted = _store(controller, "Head Office", devices=3)
    _store(controller, "Branch", devices=1)
    controller.new_plan()  # as after a restart: nothing of either open
    controller.add_device("x", DeviceType.ROUTER, 0, 0)
    controller.commands.mark_clean()
    exec_patch, pick_patch, fake = _choose(wanted)
    with exec_patch, pick_patch:
        _file_action(window, "Open sa&ved plan…").trigger()
    assert sorted(fake.entries) == sorted(p.plan_id for p in controller.saved_plans())
    assert controller.plan.id == wanted
    assert controller.plan.name == "Head Office"
    assert len(controller.plan.devices) == 3
    assert not controller.commands.can_undo  # undo starts over
    assert window.windowTitle() == "NetPlanner — Head Office"
    assert "Head Office" in window.statusBar().currentMessage()


def test_cancelling_the_dialog_keeps_the_current_plan(window, controller):
    _store(controller, "Stored")
    controller.new_plan("Current")
    current = controller.plan
    exec_patch, pick_patch, _fake = _choose("ignored", accepted=False)
    with exec_patch, pick_patch:
        window._open_saved_plan()
    assert controller.plan is current


def test_accepting_with_nothing_picked_keeps_the_current_plan(window, controller):
    _store(controller, "Stored")
    controller.new_plan("Current")
    current = controller.plan
    exec_patch, pick_patch, _fake = _choose(None)
    with exec_patch, pick_patch:
        window._open_saved_plan()
    assert controller.plan is current


def test_an_empty_database_says_so(window, controller):
    with patch(f"{MW}.PlainMessageBox.information") as info, \
         patch(f"{MW}.SavedPlansDialog") as dialog:
        window._open_saved_plan()
    info.assert_called_once()
    assert "no saved plans" in info.call_args.args[2]
    dialog.assert_not_called()


@pytest.mark.parametrize("answer", [Button.Save, Button.Discard, Button.Cancel])
def test_unsaved_changes_are_asked_about_first(window, controller, answer):
    wanted = _store(controller, "Stored")
    controller.new_plan("Edited")
    controller.add_device("new", DeviceType.SWITCH, 0, 0)
    edited = controller.plan
    exec_patch, pick_patch, fake = _choose(wanted)
    with patch(f"{MW}.PlainMessageBox.question", return_value=answer) as ask, \
         exec_patch, pick_patch:
        window._open_saved_plan()
    ask.assert_called_once()
    assert ask.call_args.args[1] == "Unsaved changes"
    if answer == Button.Cancel:
        assert controller.plan is edited
        assert fake.entries is None  # never got as far as the list
        return
    assert controller.plan.id == wanted
    stored = {p.plan_id for p in controller.saved_plans()}
    # Save stored the edited plan before it was replaced; Discard didn't,
    # and the list offered matches what was stored when it was built.
    assert (edited.id in stored) == (answer == Button.Save)
    assert sorted(fake.entries) == sorted(stored)


def test_a_failed_load_reports_and_keeps_the_current_plan(app, tmp_path):
    from netplanner.gui.main_window import MainWindow

    repo = MagicMock()
    repo.list_plans.return_value = [StoredPlan("p1", "Broken", None)]
    repo.load.side_effect = PersistenceError(
        "Plan id=p1 is stored in a form this version cannot read")
    controller = AppController(repository=repo)
    controller.add_device("kept", DeviceType.SWITCH, 0, 0)
    controller.commands.mark_clean()
    controller.add_device("unsaved", DeviceType.SWITCH, 100, 0)
    current, commands = controller.plan, controller.commands
    window = MainWindow(controller, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    try:
        exec_patch, pick_patch, _fake = _choose("p1")
        with patch(f"{MW}.PlainMessageBox.question", return_value=Button.Discard), \
             patch(f"{MW}.PlainMessageBox.critical") as critical, \
             exec_patch, pick_patch:
            _file_action(window, "Open sa&ved plan…").trigger()
        critical.assert_called_once()
        assert "cannot read" in critical.call_args.args[2]
        assert controller.plan is current
        assert controller.commands is commands
        assert controller.has_unsaved_changes
    finally:
        controller.commands.mark_clean()
        window.close()
        window.deleteLater()


def test_a_failed_listing_is_reported(window, controller):
    with patch.object(controller.repository, "list_plans",
                      side_effect=PersistenceError("Could not list stored plans")), \
         patch(f"{MW}.PlainMessageBox.critical") as critical:
        _file_action(window, "Open sa&ved plan…").trigger()
    critical.assert_called_once()
    assert "Could not list" in critical.call_args.args[2]


def _row(plan_id, name, saved_at=None):
    return StoredPlan(plan_id, name, saved_at)


def test_rows_are_sorted_plain_one_line_and_shortened():
    from netplanner.gui.main_window import _PLAN_LABEL_MAX, _saved_plan_entries

    long_name = "Campus " + "x" * 200
    entries = _saved_plan_entries([
        _row("id-b", "beta"),
        _row("id-a", "Alpha <b>&amp;</b>\nsecond line"),
        _row("id-c", long_name),
    ])
    assert [e.plan_id for e in entries] == ["id-a", "id-b", "id-c"]
    assert entries[0].label == "Alpha <b>&amp;</b>\\nsecond line"  # no markup, no mnemonic
    assert "\n" not in entries[0].label
    assert len(entries[2].label) <= _PLAN_LABEL_MAX
    assert "…" in entries[2].label
    # The full name is in the tooltip, escaped so Qt shows it as written.
    assert "x" * 200 in entries[2].tooltip
    assert "&lt;b&gt;" in entries[0].tooltip


def test_rows_sharing_a_name_show_the_id():
    from netplanner.gui.main_window import _saved_plan_entries

    entries = _saved_plan_entries([
        _row("aaaaaaaa1111", "Same"), _row("bbbbbbbb2222", "Same"), _row("cccc", "Other"),
    ])
    labels = [e.label for e in entries]
    assert labels == ["Other", "Same  (id aaaaaaaa1111)", "Same  (id bbbbbbbb2222)"]


def test_ids_sharing_a_start_are_still_told_apart():
    """Imported ids are any text, so their first characters can match."""
    from netplanner.gui.main_window import _saved_plan_entries

    entries = _saved_plan_entries([_row("site-plan-1", "Same"), _row("site-plan-2", "Same")])
    assert [e.label for e in entries] == [
        "Same  (id site-plan-1)", "Same  (id site-plan-2)"]


def test_ids_that_shorten_alike_are_numbered():
    from netplanner.gui.main_window import _saved_plan_entries

    one, two = "x" * 30 + "A" + "y" * 30, "x" * 30 + "B" + "y" * 30
    entries = _saved_plan_entries([_row(one, "Same"), _row(two, "Same"), _row("z", "Same")])
    labels = [e.label for e in entries]
    assert len(set(labels)) == 3
    assert labels[0] + " (2)" == labels[1]  # same shortened id, numbered
    assert {e.plan_id for e in entries} == {one, two, "z"}


def test_an_id_shown_beside_a_name_cannot_split_or_reorder_the_row():
    from netplanner.gui.main_window import _saved_plan_entries

    entries = _saved_plan_entries([_row("evil\n\u202eid", "Same"), _row("plain", "Same")])
    label = entries[0].label
    assert "\n" not in label and "\u202e" not in label
    assert label == "Same  (id evil\\n\\u202eid)"


def test_long_names_that_shorten_alike_are_told_apart():
    from netplanner.gui.main_window import _saved_plan_entries

    head, tail = "Campus " + "a" * 60, "b" * 60
    entries = _saved_plan_entries(
        [_row("id-1", head + "ONE" + tail), _row("id-2", head + "TWO" + tail)])
    assert entries[0].label != entries[1].label
    assert entries[0].label.endswith("(id id-1)")
    assert entries[1].label.endswith("(id id-2)")


def test_rows_go_newest_save_first_and_show_the_local_time():
    """#213: the list leads with what was saved last, and says when."""
    from datetime import datetime

    from netplanner.gui.main_window import _saved_plan_entries

    entries = _saved_plan_entries([
        _row("old", "Alpha", "2026-01-02T03:04:05+00:00"),
        _row("new", "Zulu", "2026-03-04T05:06:07+00:00"),
        _row("legacy", "Beta"),  # saved before times were recorded
    ])
    assert [e.plan_id for e in entries] == ["new", "old", "legacy"]
    local = datetime.fromisoformat("2026-03-04T05:06:07+00:00").astimezone()
    assert entries[0].label == f"Zulu  —  {local:%Y-%m-%d %H:%M}"
    assert f"saved {local:%Y-%m-%d %H:%M}" in entries[0].tooltip
    assert entries[2].label == "Beta"
    assert "save time not recorded" in entries[2].tooltip


def test_rows_with_one_save_time_go_by_name():
    from netplanner.gui.main_window import _saved_plan_entries

    when = "2026-01-02T03:04:05+00:00"
    entries = _saved_plan_entries([_row("b", "beta", when), _row("a", "Alpha", when)])
    assert [e.plan_id for e in entries] == ["a", "b"]


@pytest.mark.parametrize("saved_at", [
    "yesterday", "2026-01-02T03:04:05", 12345, "", "\u202e2026",
    # Before year 1 and after year 9999 once in UTC, so they overflow
    # in every local zone, the test runner's included.
    "0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-12:00"])
def test_an_unreadable_save_time_is_shown_as_not_recorded(saved_at):
    """A hand-edited database can hold anything in the column: text that
    is no time, a time with no zone, a number, or a time at the edge of
    the calendar that local time can't hold."""
    from netplanner.gui.main_window import _saved_plan_entries

    [entry] = _saved_plan_entries([_row("p", "Plan", saved_at)])
    assert entry.label == "Plan"
    assert "save time not recorded" in entry.tooltip


def test_the_dialog_lists_entries_and_picks_one(app):
    dialog = SavedPlansDialog([
        SavedPlanEntry("p1", "One", "tip one"),
        SavedPlanEntry("p2", "Two & <i>more</i>", "tip two"),
    ])
    try:
        assert dialog.list.count() == 2
        assert dialog.list.item(1).text() == "Two & <i>more</i>"
        assert dialog.list.item(1).toolTip() == "tip two"
        assert dialog.selected_plan_id() == "p1"  # the first is picked to start
        open_button = dialog.buttons.button(QDialogButtonBox.StandardButton.Open)
        assert open_button.isEnabled()
        dialog.list.setCurrentRow(1)
        assert dialog.selected_plan_id() == "p2"
        dialog.list.clearSelection()
        assert dialog.selected_plan_id() is None
        assert not open_button.isEnabled()
        # A double click opens the row clicked.
        dialog.list.setCurrentRow(0)
        dialog.list.itemDoubleClicked.emit(dialog.list.item(0))
        assert dialog.result() == dialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def test_an_empty_dialog_cannot_open(app):
    dialog = SavedPlansDialog([])
    try:
        assert dialog.selected_plan_id() is None
        assert not dialog.buttons.button(QDialogButtonBox.StandardButton.Open).isEnabled()
    finally:
        dialog.deleteLater()


def test_the_menu_entry_reaches_a_plan_saved_in_an_earlier_session(app, tmp_path):
    """The issue's case end to end: save, close, start again, open."""
    from netplanner.gui.main_window import MainWindow

    db = tmp_path / "plans.db"
    first = AppController(repository=PlanRepository(db))
    saved = _store(first, "Before restart", devices=2)
    first.close()

    second = AppController(repository=PlanRepository(db))
    window = MainWindow(second, settings=QSettings(
        str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    try:
        assert second.plan.id != saved
        exec_patch, pick_patch, _fake = _choose(saved)
        with exec_patch, pick_patch:
            _file_action(window, "Open sa&ved plan…").trigger()
        assert second.plan.id == saved
        assert [d.name for d in second.plan.devices] == ["sw0", "sw1"]
    finally:
        window.close()
        window.deleteLater()
        second.close()


def test_a_damaged_row_does_not_hide_the_list(tmp_path):
    """Listing reads only ids and names: a row whose meta isn't JSON
    still lists, and so do the others."""
    import sqlite3

    db = tmp_path / "plans.db"
    controller = AppController(repository=PlanRepository(db))
    try:
        good = _store(controller, "Good")
        bad = _store(controller, "Damaged")
        con = sqlite3.connect(db)
        try:
            with con:  # commits; closing is separate
                con.execute("UPDATE plans SET meta = ? WHERE id = ?", ("{bad", bad))
        finally:
            con.close()
        assert sorted(p[:2] for p in controller.saved_plans()) == sorted(
            [(good, "Good"), (bad, "Damaged")])
    finally:
        controller.close()


def test_names_that_differ_only_by_an_unusual_space_are_told_apart():
    """A no-break or wide space shows as typed, so a name that differs
    from another only by one would read the same: those rows show their
    ids too (#215, #271)."""
    from netplanner.gui.main_window import _saved_plan_entries

    entries = _saved_plan_entries([
        _row("id-a", "Core"), _row("id-b", "Core\u00a0"), _row("id-c", "Co\u3000re"),
        _row("id-d", "Edge"),
    ])
    labels = {e.plan_id: e.label for e in entries}
    assert labels["id-a"] == "Core  (id id-a)"
    assert labels["id-b"] == "Core\u00a0  (id id-b)"
    assert labels["id-c"] == "Co\u3000re  (id id-c)"
    assert labels["id-d"] == "Edge"

