"""Open project on the plan that is open on screen (#160).

The plan came from a .netplan file and has edits. Opening that file
again first asks about the unsaved changes, and Save puts them in the
stored plan. The question that follows, about replacing the stored plan,
used to read as if it were some other plan, so Yes overwrote the save
just made without saying so.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QMessageBox

from netplanner.app.controller import AppController
from netplanner.domain.entities import DeviceType
from netplanner.gui.main_window import MainWindow, _replace_question
from netplanner.persistence.repository import PlanRepository

MW = "netplanner.gui.main_window"
Button = QMessageBox.StandardButton


@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    controller = AppController(repository=PlanRepository(db_path=tmp_path / "plans.db"))
    win = MainWindow(controller)
    controller.add_device("sw1", DeviceType.SWITCH, 0, 0)
    win._save()
    path = tmp_path / "site.netplan"
    with patch(f"{MW}.QFileDialog.getSaveFileName", return_value=(str(path), "")):
        win._export_project()
    controller.add_device("rtr1", DeviceType.ROUTER, 300, 0)  # an edit since
    win.path = path
    yield win
    win.close()
    controller.close()
    win.deleteLater()


def _open_again(window, *answers):
    """Open project on the window's file, answering each question in
    turn; returns the (title, text) of every question asked."""
    with patch(f"{MW}.QFileDialog.getOpenFileName", return_value=(str(window.path), "")), \
         patch(f"{MW}.PlainMessageBox.question", side_effect=list(answers)) as asked:
        window._import_project()
    return [(c.args[1], c.args[2]) for c in asked.call_args_list]


def _stored_devices(window) -> set[str]:
    stored = window.controller.repository.load(window.controller.plan.id)
    return {d.name for d in stored.devices}


def test_the_question_says_the_file_is_the_open_plan(window):
    plan_id = window.controller.plan.id
    asked = _open_again(window, Button.Save, Button.Cancel)
    assert [title for title, _ in asked] == ["Unsaved changes", "Plan already open"]
    text = asked[1][1]
    assert "the plan you have open" in text and "you just saved" in text
    # Cancel: nothing replaced, and the save just made stands.
    assert window.controller.plan.id == plan_id
    assert _stored_devices(window) == {"sw1", "rtr1"}


def test_no_keeps_the_save_and_opens_the_file_as_a_copy(window):
    plan_id = window.controller.plan.id
    _open_again(window, Button.Save, Button.No)
    assert window.controller.plan.id != plan_id  # the copy is open
    assert {d.name for d in window.controller.plan.devices} == {"sw1"}
    saved = window.controller.repository.load(plan_id)
    assert {d.name for d in saved.devices} == {"sw1", "rtr1"}


def test_yes_still_replaces_it_with_the_file(window):
    plan_id = window.controller.plan.id
    _open_again(window, Button.Save, Button.Yes)
    assert window.controller.plan.id == plan_id
    assert _stored_devices(window) == {"sw1"}


def test_another_saved_plan_keeps_the_usual_question():
    title, text = _replace_question("Branch office", same_as_open=False)
    assert title == "Plan already saved"
    assert "already saved, as 'Branch office'" in text
    assert "you have open" not in text


def test_after_discard_it_claims_no_save(window):
    """Review: after Discard nothing was saved, so the question mustn't
    say changes just saved would be lost; and it names the plan as the
    title bar does, an unsaved rename included."""
    window.controller.rename_plan("Renamed on screen")
    asked = _open_again(window, Button.Discard, Button.Cancel)
    assert asked[1][0] == "Plan already open"
    text = asked[1][1]
    assert "you just saved" not in text and "doesn't have is lost" in text
    assert "'Renamed on screen'" in text


def test_with_nothing_unsaved_only_the_one_question_is_asked(window):
    window._save()
    asked = _open_again(window, Button.Cancel)
    assert [title for title, _ in asked] == ["Plan already open"]
    assert "you just saved" not in asked[0][1]


def test_open_recent_asks_the_same(window):
    with patch(f"{MW}.PlainMessageBox.question",
               side_effect=[Button.Save, Button.Cancel]) as asked:
        window._open_recent(window.path)
    assert [c.args[1] for c in asked.call_args_list] == ["Unsaved changes", "Plan already open"]
    assert "you just saved" in asked.call_args_list[1].args[2]


def test_the_replace_question_quotes_the_name_on_one_line():
    """The stored name is quoted as every message quotes a name (#271)."""
    _, text = _replace_question("Lab\nYes keeps it", same_as_open=False)
    assert "as 'Lab\\nYes keeps it'." in text
    _, text = _replace_question("it's", same_as_open=True)
    assert "you have open, 'it\\'s', which" in text
