"""Main application window (PyQt6)."""

from __future__ import annotations

import contextlib
import html
import logging
import types
import unicodedata
import weakref
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QEvent, QSettings, Qt
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
)

from netplanner.app.controller import AppController
from netplanner.errors import (
    NewerFormatError,
    PlanExistsError,
    ProjectFileError,
    error_text,
    failure_text,
)
from netplanner.log import details_text
from netplanner.permissions import paths_not_private
from netplanner.persistence.checks import TITLE_NAME_MAX, escaped, path_text
from netplanner.persistence.repository import StoredPlan

from .app_settings import write_problem
from .canvas import NetworkCanvas
from .palette import EquipmentPalette
from .panels import PropertiesPanel
from .qtutil import PlainMessageBox, required, running_application, weak_call
from .recent_files import add_recent_file, is_present, load_recent_files, remove_recent_file
from .saved_plans_dialog import SavedPlanEntry, SavedPlansDialog
from .theme import Theme, apply_theme, capture_system_defaults, load_saved_theme, save_theme
from .underlay_import import UNDERLAY_FILTER, load_underlay
from .vlan_panel import VlanPanel

logger = logging.getLogger(__name__)

# The extension is a convention rather than a requirement — the loader
# reads any JSON in the right shape — so the filter offers it without
# forcing it.
PROJECT_FILTER = "NetPlanner projects (*.netplan);;All files (*)"


def full_screen_shortcuts() -> list[QKeySequence]:
    """Every key the platform binds to full screen, or F11 if it binds none.

    All of them, not just the first: setShortcut(StandardKey) keeps only
    one, which drops Alt+Enter on Windows. Some Linux desktops (KDE
    without its platform theme) bind nothing at all, and the action
    would then have no key, so F11 stands in.
    """
    keys = QKeySequence.keyBindings(QKeySequence.StandardKey.FullScreen)
    return keys or [QKeySequence("F11")]


def zoom_in_shortcuts() -> list[QKeySequence]:
    """Ctrl+= first, then every key the platform binds to zoom in.

    The standard ZoomIn binding is Ctrl++, which needs Shift on US-style
    layouts, where = and + share a key; Ctrl+= is what the docs give.
    It comes first because a menu shows only an action's first shortcut.
    """
    ctrl_equal = QKeySequence("Ctrl+=")
    standard = QKeySequence.keyBindings(QKeySequence.StandardKey.ZoomIn)
    return [ctrl_equal] + [k for k in standard if k != ctrl_equal]


def _action_name(text: str) -> str:
    """A menu item's text as an error names it: "E&xport PDF…" reads
    "Export PDF"."""
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&").removesuffix("…")


class MainWindow(QMainWindow):
    def __init__(self, controller: AppController, settings: QSettings | None = None):
        super().__init__()
        self.controller = controller
        self._privacy_notice_shown = False
        self._settings_notice_shown = False
        # Whether the last unsaved-changes question was answered Save (#160).
        self._saved_just_now = False
        # The undo stack and its state when a logout was answered without
        # cancelling it (#159): closing in that same state doesn't ask again.
        self._settled_at: tuple[object, int] | None = None
        # `settings` lets tests inject a QSettings backed by a temp file
        # instead of writing the theme choice into the real user config.
        self._settings = settings
        app = running_application()
        self._system_defaults = capture_system_defaults(app)
        self._theme = load_saved_theme(self._settings)
        apply_theme(app, self._theme, self._system_defaults)
        # Desktop logout or shutdown doesn't close the window, so it never
        # reaches closeEvent: Qt 6 has no fallback session management (#159).
        app.commitDataRequest.connect(self._commit_data)
        self._update_title()
        self.resize(1200, 800)

        self.canvas = NetworkCanvas(controller, self)
        self.setCentralWidget(self.canvas)

        self.palette_dock = EquipmentPalette(self)
        self.palette_dock.tool_changed.connect(self.canvas.set_tool)
        self.addDockWidget(self.palette_dock.preferred_area(), self.palette_dock)

        self.properties_panel = PropertiesPanel(controller, self)
        self.addDockWidget(
            self.properties_panel.preferred_area(), self.properties_panel
        )

        self.vlan_panel = VlanPanel(controller, self)
        self.vlan_panel.filter_changed.connect(self.canvas.set_vlan_filter)
        # Canvas edits (placing a device, editing VLANs, deleting) never go
        # through the menu handlers, so the legend subscribes to the scene
        # instead of relying on _refresh_all alone.
        self.canvas.plan_changed.connect(self.vlan_panel.refresh)
        self.addDockWidget(self.vlan_panel.preferred_area(), self.vlan_panel)

        self._build_menus()

    # ----------------------------------------------------------------- menus
    def _build_menus(self) -> None:
        bar = required(self.menuBar(), "menu bar")

        file_menu = required(bar.addMenu("&File"), "File menu")
        file_menu.addAction(self._action(
            "&New plan", QKeySequence.StandardKey.New, self._weak_call("_new_plan")
        ))
        file_menu.addAction(self._action("&Rename plan…", None, self._weak_call("_rename_plan")))
        file_menu.addAction(self._action(
            "&Save", QKeySequence.StandardKey.Save, self._weak_call("_save")
        ))
        file_menu.addSeparator()
        file_menu.addAction(self._action(
            "Open sa&ved plan…", QKeySequence.StandardKey.Open,
            self._weak_call("_open_saved_plan"),
        ))
        file_menu.addAction(self._action(
            "&Open project…", None, self._weak_call("_import_project")
        ))
        recent_menu = required(file_menu.addMenu("Open &Recent"), "Open Recent menu")
        # Guarded like every action: an error building the list is
        # reported where it happened, naming the menu.
        recent_menu.aboutToShow.connect(
            self._guarded(self._weak_call("_populate_recent_menu"), "Open Recent"))
        recent_menu.setToolTipsVisible(True)  # the full path of a shortened entry
        self._recent_menu = recent_menu
        file_menu.addAction(self._action(
            "E&xport project…", None, self._weak_call("_export_project")
        ))
        file_menu.addSeparator()
        file_menu.addAction(self._action(
            "Import &underlay (PDF or image)…", None, self._weak_call("_import_underlay")
        ))
        file_menu.addSeparator()
        file_menu.addAction(self._action("Export &PDF…", None, self._weak_call("_export_pdf")))
        file_menu.addAction(self._action("Export P&NG…", None, self._weak_call("_export_png")))
        file_menu.addSeparator()
        file_menu.addAction(self._action(
            "&Quit", QKeySequence.StandardKey.Quit, self._weak_call("close")
        ))

        edit_menu = required(bar.addMenu("&Edit"), "Edit menu")
        self._undo_action = self._action(
            "&Undo", QKeySequence.StandardKey.Undo, self._weak_call("_undo")
        )
        self._redo_action = self._action(
            "&Redo", QKeySequence.StandardKey.Redo, self._weak_call("_redo")
        )
        edit_menu.addAction(self._undo_action)
        edit_menu.addAction(self._redo_action)
        # Edits reach the stack from the canvas and the docks as well as
        # the menus, so the stack itself says when it changes (#202).
        self.controller.on_commands_changed = self._weak_call("_update_undo_actions")
        self._update_undo_actions()
        edit_menu.addSeparator()
        edit_menu.addAction(
            self._action(
                "&Delete selected", QKeySequence.StandardKey.Delete, self._weak_call("_delete")
            )
        )

        view_menu = required(bar.addMenu("&View"), "View menu")
        details_action = QAction("Show device &details", self)
        details_action.setCheckable(True)
        details_action.setChecked(True)  # IPs, MACs, and type visible by default
        details_action.toggled.connect(self.canvas.set_show_details)
        view_menu.addAction(details_action)
        view_menu.addSeparator()
        zoom_in = self._action("Zoom &In", None, self.canvas.zoom_in)
        zoom_in.setShortcuts(zoom_in_shortcuts())
        view_menu.addAction(zoom_in)
        view_menu.addAction(
            self._action("Zoom &Out", QKeySequence.StandardKey.ZoomOut, self.canvas.zoom_out)
        )
        view_menu.addAction(
            self._action("&Reset Zoom", QKeySequence("Ctrl+0"), self.canvas.reset_zoom)
        )
        self._build_theme_menu(view_menu)
        # A closed dock has no other way back but Qt's right-click menu on
        # the dock area, which nobody finds; without the Palette nothing
        # can be placed (#170). Each dock's own toggle action stays in step
        # with it however it's closed or reopened.
        panels_menu = required(view_menu.addMenu("&Panels"), "Panels menu")
        for dock in (self.palette_dock, self.properties_panel, self.vlan_panel):
            panels_menu.addAction(dock.toggleViewAction())
        view_menu.addSeparator()
        self._full_screen_action = self._action(
            "&Full Screen", None, self._weak_call("_toggle_full_screen")
        )
        self._full_screen_action.setShortcuts(full_screen_shortcuts())
        self._full_screen_action.setCheckable(True)
        view_menu.addAction(self._full_screen_action)

        plan_menu = required(bar.addMenu("&Plan"), "Plan menu")
        # The three layouts networkx offers, as the README lists them (#111).
        layout_menu = required(plan_menu.addMenu("&Auto layout"), "Auto layout menu")
        for label, algorithm in (("&Spring", "spring"), ("&Circular", "circular"),
                                 ("&Kamada-Kawai", "kamada_kawai")):
            layout_menu.addAction(
                self._action(label, None, self._weak_call("_auto_layout", algorithm),
                             f"Auto layout ({_action_name(label)})")
            )
        plan_menu.addAction(self._action("&Validate", None, self._weak_call("_validate")))
        plan_menu.addAction(self._action("&Subnets…", None, self._weak_call("_edit_subnets")))
        plan_menu.addSeparator()
        plan_menu.addAction(self._action(
            "&Unlock all underlays", None, self._weak_call("_set_underlays_locked", False)
        ))
        plan_menu.addAction(self._action(
            "&Lock all underlays", None, self._weak_call("_set_underlays_locked", True)
        ))

    def _action(self, text: str, shortcut, slot, name: str | None = None) -> QAction:
        """Build a menu action whose slot is wrapped in _guarded.

        An exception escaping a slot would reach sys.excepthook (see
        main._report_unhandled), which can only say something failed.
        The guard reports it where it happened, naming the action.
        """
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.triggered.connect(self._guarded(slot, name or _action_name(text)))
        return action

    def _weak_call(self, method_name: str, *args):
        """A callable that dispatches to getattr(self, method_name)(*args)
        without holding a strong reference to self.

        Every menu action passes its handler through here (when the
        handler is a method of this window rather than, say, the
        canvas) rather than a plain bound method like self._new_plan,
        to avoid completing a reference cycle back to this window (see
        qtutil.weak_call, which this delegates to, for the full
        rationale and issue #23).
        """
        return weak_call(self, method_name, *args)

    def _guarded(self, slot, action: str = "That action"):
        """Wrap a slot so exceptions become an error dialog, not a crash.

        Holds `self` only through a weakref, for the same reason
        _weak_call does: this wrapper is itself kept alive by a
        QAction's connection, and a direct closure over self here would
        be its own reference cycle regardless of what `slot` is.
        """
        weak_self = weakref.ref(self)
        # A Python bound method of another object (the canvas's zoom
        # actions) held strongly here kept that object alive after its
        # window was torn down, until PyQt deleted the slot proxies on a
        # later event-loop turn (found by test_gui_stress). So it is held
        # weakly, functools.wraps is not used (it keeps the wrapped
        # callable as __wrapped__), and only its name is kept for the log.
        # Anything else (a plain function, a _weak_call callable, a Qt
        # built-in, an object that can't be weakly referenced) is held as
        # before. Pass a bound method only of an object that something
        # else keeps alive: once it has gone, the action does nothing.
        name = getattr(slot, "__name__", repr(slot))
        weak_slot = None
        if isinstance(slot, types.MethodType):
            with contextlib.suppress(TypeError):
                weak_slot = weakref.WeakMethod(slot)
        # The wrapper must not name `slot` itself: a closure over it would
        # hold it strongly, whatever is done with it.
        strong_slot = slot if weak_slot is None else None

        def wrapper(*args, **kwargs):
            call = strong_slot if weak_slot is None else weak_slot()
            if call is None:
                logger.warning("Menu action '%s' has nothing to act on any more", name)
                return None
            try:
                return call()
            except Exception as exc:
                # logger.exception records the full traceback in the log
                # file, so the dialog can stay short while the log holds
                # everything needed to diagnose the failure: it quotes the
                # error's first line, escaped and cut (see errors.error_text).
                logger.exception("Menu action '%s' failed", name)
                # Named, so the user knows which action to check (#202).
                PlainMessageBox.critical(
                    weak_self(),  # None is a valid (parentless) QWidget parent
                    "Error",
                    failure_text(exc, f"{action} failed:", details_text()),
                )

        wrapper.__name__ = wrapper.__qualname__ = name
        return wrapper

    def _build_theme_menu(self, view_menu: QMenu) -> None:
        """View → Theme: System / Light / Dark, mutually exclusive."""
        theme_menu = required(view_menu.addMenu("&Theme"), "Theme menu")
        group = QActionGroup(self)
        group.setExclusive(True)
        self._theme_actions: dict[Theme, QAction] = {}
        for theme, label in (
            (Theme.SYSTEM, "&System"),
            (Theme.LIGHT, "&Light"),
            (Theme.DARK, "&Dark"),
        ):
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(theme is self._theme)
            action.triggered.connect(
                self._guarded(self._weak_call("_set_theme", theme), "Changing the theme"))
            group.addAction(action)
            theme_menu.addAction(action)
            self._theme_actions[theme] = action

    def _set_theme(self, theme: Theme) -> None:
        app = running_application()
        apply_theme(app, theme, self._system_defaults)
        save_theme(theme, self._settings)
        self._theme = theme
        self._warn_settings_not_saved()

    def _toggle_full_screen(self) -> None:
        # XOR keeps the other state bits, so leaving full screen returns
        # a maximized window to maximized rather than to its normal size.
        self.setWindowState(self.windowState() ^ Qt.WindowState.WindowFullScreen)

    def changeEvent(self, event: QEvent | None) -> None:
        """Keep View → Full Screen ticked to match the real window state.

        The window manager, or the action's own shortcut while the menu
        is closed, can change it too, so the tick follows the window
        rather than the action's last click.
        """
        super().changeEvent(event)
        if event is not None and event.type() == QEvent.Type.WindowStateChange:
            self._full_screen_action.setChecked(self.isFullScreen())

    def _populate_recent_menu(self) -> None:
        """Rebuild Open Recent right before it's shown, from the current
        saved list — connected to aboutToShow instead of maintained
        incrementally, so it never goes stale between menu openings.

        Each entry is owned by the menu, so clear() deletes the last
        opening's entries rather than leaving them on the window (#125).
        """
        self._recent_menu.clear()
        paths = load_recent_files(self._settings)
        if not paths:
            empty = QAction("(No recent projects)", self._recent_menu)
            empty.setEnabled(False)
            self._recent_menu.addAction(empty)
            return
        for path in paths:
            # The label shows every character of the path, on one line,
            # as written (see _shown_path, #129, #136); a long one is
            # shortened in the middle, with the whole path in the
            # tooltip. The path itself rides along as the action's data.
            action = QAction(_menu_label(str(path)), self._recent_menu)
            action.setToolTip(_plain_tooltip(_shown_path(str(path))))
            action.setData(str(path))
            action.triggered.connect(
                self._guarded(self._weak_call("_open_recent", path), "Opening a recent project"))
            self._recent_menu.addAction(action)

    # --------------------------------------------------------------- handlers
    def _new_plan(self) -> None:
        if not self._confirm_discard():
            return
        self.controller.new_plan()
        self._refresh_all()

    def _confirm_discard(self) -> bool:
        """Before the current plan is replaced or the window closes: True
        to go on. With unsaved changes, asks to save them, discard them or
        cancel (#139); saving first goes on only if the save succeeds.

        Records whether it saved, for Open project's question about
        replacing the plan that is open (#160)."""
        self._saved_just_now = False
        if not self.controller.has_unsaved_changes:
            return True
        answer = PlainMessageBox.question(
            self, "Unsaved changes",
            f"'{_shortened(self.controller.plan.name, _PLAN_LABEL_MAX)}' "
            "has changes that aren't saved.\n\n"
            "Save them first?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            self._save()  # raises if it fails, so nothing is replaced
            self._saved_just_now = True
            return True
        return answer == QMessageBox.StandardButton.Discard

    def _commit_data(self, manager) -> None:
        """At desktop logout or shutdown, don't lose unsaved changes (#159).

        When the session manager lets the app interact, the window asks
        as it does on close: Save, Discard, or Cancel, which asks the
        session to stop the logout, as does a failure; so does a modal
        dialog already open, rather than a question stacked on it. When
        it doesn't let the app interact, there is no one to ask, so the
        plan is saved: keeping changes the user may not want beats losing
        ones they do, and the plan database keeps no other copy. Qt sends
        the same request when the desktop saves its session without
        ending it, so that saves too.

        A logout answered without stopping it is remembered, so the close
        that follows as the session ends doesn't ask again, unless the
        plan has changed since. Only a window on screen answers, as only
        one on screen asks on close.
        """
        if not self.isVisible() or not self.controller.has_unsaved_changes:
            return
        if not manager.allowsInteraction():
            try:
                self.controller.save()
                logger.info("Saved the plan as the desktop session ends or is saved")
            except Exception:  # nothing to show it on: no one may be asked
                logger.exception("Couldn't save the plan as the desktop session ends")
            self._settle()
            return
        if running_application().activeModalWidget() is not None:
            # Finish that dialog first; the session is asked to wait.
            logger.info("Asked the desktop to stop the logout: a dialog is open")
            manager.cancel()
            manager.release()
            return
        try:
            go_on = self._confirm_discard()
        except Exception as exc:  # reported here, and the logout stopped
            logger.exception("Logout question failed")
            # Not "couldn't be saved": the failure may come before any save.
            PlainMessageBox.critical(
                self, "Logout stopped",
                failure_text(exc, "That failed, so the desktop was asked to stop "
                             "the logout:", details_text()),
            )
            go_on = False
        if go_on:
            self._settle()
        else:
            manager.cancel()
        manager.release()

    def _settle(self) -> None:
        """Remember that the logout has been answered for the plan as it
        stands now (see _commit_data)."""
        commands = self.controller.commands
        self._settled_at = (commands, commands.state)

    def _settled(self) -> bool:
        """Whether a logout was answered and the plan hasn't changed since."""
        commands = self.controller.commands
        return self._settled_at is not None and self._settled_at == (commands, commands.state)

    def closeEvent(self, event) -> None:
        """Closing the window (or File → Quit) asks first, as replacing the
        plan does, when there are unsaved changes. Only a window on screen
        asks: one never shown isn't one the user is closing."""
        if not self.isVisible() or self._settled():
            # A logout already answered for this plan: the session is
            # ending, and asking again could refuse that (#159).
            event.accept()
            return
        try:
            go_on = self._confirm_discard()
        except Exception as exc:  # reported here: the window must stay usable
            logger.exception("Closing failed")
            # With the reason, so the user can fix it and close (#202).
            # Not "couldn't be saved": the failure may come before any save.
            PlainMessageBox.critical(
                self, "Not closed",
                failure_text(exc, "Closing failed, so the window stays open:",
                             details_text()),
            )
            go_on = False
        if go_on:
            event.accept()
        else:
            event.ignore()

    def _save(self) -> None:
        self.controller.save()
        required(self.statusBar(), "status bar").showMessage("Plan saved", 3000)

    def _warn_settings_not_saved(self) -> None:
        """Tell the user, once, that a preferences write didn't reach
        the disk (#202).

        QSettings never raises, so a read-only or broken settings file
        would otherwise lose a theme or recent-files change at exit
        without a word; app_settings logs each failure. Once a run is
        enough: the file stays unwritable until the user acts.
        """
        if self._settings_notice_shown:
            return
        problem = write_problem()
        if problem is None:
            return
        self._settings_notice_shown = True
        PlainMessageBox.warning(self, "Preferences not saved", problem)

    def warn_files_not_private(self) -> None:
        """Tell the user, once, about files that couldn't be made private.

        restrict_to_owner logs each failure, but nobody reads the log, so
        on a drive without file permissions the plans, the configs
        attached to them and the log would stay readable by other
        accounts without the user ever knowing. main() calls this once
        the window is up; a second call, or a run where every chmod
        worked, shows nothing.
        """
        text = files_not_private_text()
        if self._privacy_notice_shown or not text:
            return
        self._privacy_notice_shown = True
        PlainMessageBox.warning(self, "Files not private", text)

    def _delete(self) -> None:
        """Delete whatever is selected on the canvas (devices and/or links)."""
        self.canvas.delete_selection()

    def _update_title(self) -> None:
        """Window title tracks the plan name, so the current plan is
        identifiable without opening a dialog."""
        self.setWindowTitle(
            f"NetPlanner — {escaped(self.controller.plan.name, TITLE_NAME_MAX)}")

    def _rename_plan(self) -> None:
        """Rename the plan: this is the title on every export."""
        name, ok = QInputDialog.getText(
            self,
            "Rename plan",
            "Plan name (shown as the title on exports):",
            text=self.controller.plan.name,
        )
        if ok:
            self.controller.rename_plan(name)
            self._refresh_all()

    def _refresh_all(self) -> None:
        """Redraw the canvas and rebuild the VLAN legend after a change."""
        self.canvas.refresh()
        self.vlan_panel.refresh()
        self._update_title()

    def _undo(self) -> None:
        self.controller.undo()
        self._refresh_all()

    def _redo(self) -> None:
        self.controller.redo()
        self._refresh_all()

    def _update_undo_actions(self) -> None:
        """Enable Undo and Redo only when there is something to undo or
        redo, so neither looks available and then does nothing. A
        disabled action ignores its shortcut too, as an empty stack did.
        """
        self._undo_action.setEnabled(self.controller.commands.can_undo)
        self._redo_action.setEnabled(self.controller.commands.can_redo)

    def _auto_layout(self, algorithm: str = "spring") -> None:
        # Kamada-Kawai takes seconds on a plan of hundreds of devices, and
        # this runs on the GUI thread: say so with the wait cursor.
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.controller.run_auto_layout(algorithm)
        finally:
            QApplication.restoreOverrideCursor()
        self._refresh_all()

    def _edit_subnets(self) -> None:
        from .subnets_dialog import SubnetsDialog

        before = list(self.controller.plan.subnets.values())
        dialog = SubnetsDialog(before, self)
        if dialog.exec() and dialog.result_subnets() != before:
            self.controller.set_subnets(dialog.result_subnets())
            self._refresh_all()

    def _validate(self) -> None:
        issues = self.controller.validate_plan()
        if not issues:
            PlainMessageBox.information(self, "Validation", "No issues found.")
            return
        text = "\n".join(f"[{i.severity.value}] {i.message}" for i in issues)
        PlainMessageBox.warning(self, "Validation issues", text)

    def _import_project(self) -> None:
        """Open a .netplan file, replacing the current plan."""
        if not self._confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Open project", "", PROJECT_FILTER
        )
        if not path:
            return
        self._open_project_path(Path(path))

    def _open_saved_plan(self) -> None:
        """Open a plan stored in the local database (File → Save puts it
        there), replacing the current plan (#202).

        Asks about unsaved changes first, as Open project does, then
        lists what is stored: answering Save may just have added the
        current plan. A load that fails raises before the controller
        replaces anything, so the guard reports it and the current plan
        stays as it was."""
        if not self._confirm_discard():
            return
        plans = self.controller.saved_plans()
        if not plans:
            PlainMessageBox.information(
                self, "Open saved plan",
                "There are no saved plans yet. File → Save stores the current plan.",
            )
            return
        dialog = SavedPlansDialog(_saved_plan_entries(plans), self)
        try:
            if not dialog.exec():
                return
            plan_id = dialog.selected_plan_id()
        finally:
            dialog.deleteLater()
        if plan_id is None:
            return
        self.controller.load(plan_id)
        self._refresh_all()
        required(self.statusBar(), "status bar").showMessage(
            f"Opened '{_shortened(self.controller.plan.name, _PLAN_LABEL_MAX)}'", 5000)

    def _open_recent(self, path: Path) -> None:
        """Open an Open Recent entry. A file moved or deleted since the
        menu was built is dropped from the list, quietly, as the README
        promises, rather than reported as a failed import (#130). A file
        that is there but won't open (corrupt, unreadable, not a plan)
        is reported, with an offer to drop it, so it doesn't fail the
        same way on every click (#138)."""
        if is_present(path):
            # Only a file that is there can replace the plan: ask then.
            if not self._confirm_discard():
                return
            try:
                self._open_project_path(path)
                return
            except NewerFormatError as exc:
                # Not the file's fault: it opens once NetPlanner is updated,
                # so it keeps its place in the list (review, #237).
                PlainMessageBox.warning(self, "Newer project file", error_text(exc))
                return
            except ProjectFileError as exc:
                # Only the file's own faults: a plan that couldn't be stored
                # is another PersistenceError, reported as it is.
                if is_present(path) or not isinstance(exc.__cause__, OSError):
                    self._offer_to_forget(path, exc)
                    return
                # ...gone between the check and reading it: drop it too.
        load_recent_files(self._settings)  # prunes the missing entry
        self._warn_settings_not_saved()
        required(self.statusBar(), "status bar").showMessage(
            f"{_shown_path(str(path))} is no longer there; removed from Open Recent", 5000)

    def _offer_to_forget(self, path: Path, exc: ProjectFileError) -> None:
        """Say why a recent project won't open, and offer to drop it."""
        # load_project logged the failure and its reason where it found
        # it; this records only what the window did about it (#202).
        logger.info("Recent project %s won't open; offering to remove it", path_text(path))
        # The message names the path; both are shown as _shown_path shows
        # a path, so neither can hide or add a line.
        answer = PlainMessageBox.question(
            self, "Can't open recent project",
            f"This recent project can't be opened.\n\n{_shown_path(str(exc))}\n\n"
            "Remove it from Open Recent?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        before = load_recent_files(self._settings)
        if remove_recent_file(path, self._settings) != before:
            required(self.statusBar(), "status bar").showMessage(
                f"{_shown_path(str(path))} removed from Open Recent", 5000)
        self._warn_settings_not_saved()

    def _open_project_path(self, path: Path) -> None:
        """Import `path`, replacing the current plan, and remember it.

        Shared by the file dialog and by clicking an Open Recent entry,
        so both record the choice in the recent-projects list the same
        way.
        """
        try:
            renumbered = self.controller.import_project(path)
        except PlanExistsError as exists:
            # Importing would replace a stored plan: never silently, as a
            # file can carry any plan's id.
            same_as_open = exists.plan.id == self.controller.plan.id
            title, text = _replace_question(
                # The open plan by the name on screen, which an unsaved
                # rename may have made differ from the stored one.
                self.controller.plan.name if same_as_open else exists.stored_name,
                same_as_open=same_as_open,
                just_saved=same_as_open and self._saved_just_now,
            )
            answer = PlainMessageBox.question(
                self, title, text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return
            mode = "replace" if answer == QMessageBox.StandardButton.Yes else "copy"
            # The plan the question was about, not the file read again.
            renumbered = self.controller.adopt_plan(exists.plan, mode)
        add_recent_file(path, self._settings)
        self._warn_settings_not_saved()
        # Same refresh as _new_plan: the plan object was replaced, so
        # the canvas, panels and title are all describing something that
        # no longer exists.
        self._refresh_all()
        if renumbered:
            # Until #202 this was only logged: the plan opened looking
            # like the file, though its ids no longer matched it.
            # Not "a copy": with Yes (replace) the plan keeps its own id;
            # only the clashing device and link ids are new (review).
            PlainMessageBox.information(
                self, "Imported with new ids",
                "Some of this file's devices or links have the same ids as "
                "ones in another saved plan, so they were given new ids as "
                "the plan was stored. The other saved plan is unchanged.",
            )

    def _export_project(self) -> None:
        """Write a .netplan file, after warning about attached configs."""
        carriers = self.controller.plan.devices_carrying_configs()
        if carriers and not self._confirm_config_disclosure(carriers):
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export project", "", PROJECT_FILTER
        )
        if path:
            self.controller.export_project(Path(path))
            # As the PDF and PNG exports confirm theirs (#202).
            required(self.statusBar(), "status bar").showMessage(
                f"Exported {path_text(Path(path))}", 3000)

    def _confirm_config_disclosure(self, carriers: list[str]) -> bool:
        """Ask before writing attached configs into a shareable file.

        Asked before the file dialog rather than after, so answering no
        costs nothing. The device names are listed because "this plan
        has configs" is easy to wave through, while seeing core-sw named
        is what makes someone remember what is in it.
        """
        # Each on one line and cut short: a name can come from a file.
        shown = ", ".join(_shortened(name, _DEVICE_LABEL_MAX) for name in carriers[:5])
        if len(carriers) > 5:
            shown += f", and {len(carriers) - 5} more"
        answer = PlainMessageBox.warning(
            self,
            "Attached configs travel with this file",
            f"{len(carriers)} device(s) carry an attached config: {shown}.\n\n"
            "Exported project files contain those configs verbatim, "
            "including any enable secrets, SNMP community strings or "
            "pre-shared keys in them.\n\n"
            "Only send this file somewhere you would send the configs "
            "themselves.",
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Ok,
            QMessageBox.StandardButton.Cancel,  # the safe answer is the default
        )
        return answer == QMessageBox.StandardButton.Ok

    def _import_underlay(self) -> None:
        """Place a PDF page or an image behind the diagram.

        Centered on what is on screen, so it lands where the user is
        looking rather than at an arbitrary origin. Locked on arrival:
        right-click it to unlock, move and resize it.
        """
        path, _ = QFileDialog.getOpenFileName(
            self, "Import underlay", "", UNDERLAY_FILTER
        )
        if not path:
            return
        # A plain bound method, not _weak_call: weak_call drops the
        # arguments it is called with (it exists for signal slots), and
        # this callback is only held for the duration of the call, so
        # it cannot form the reference cycle weak_call guards against.
        picture = load_underlay(Path(path), self._choose_pdf_page)
        if picture is None:
            return  # page choice cancelled
        center = self.canvas.visible_center()
        self.controller.add_underlay(
            picture.name, picture.png,
            center.x() - picture.width / 2, center.y() - picture.height / 2,
            picture.width, picture.height,
        )
        self._refresh_all()
        required(self.statusBar(), "status bar").showMessage(
            f"Underlay '{_shortened(picture.name, _PLAN_LABEL_MAX)}' placed and locked — "
            "right-click it to unlock, move, resize or fade it",
            6000,
        )

    def _set_underlays_locked(self, locked: bool) -> None:
        """Plan menu: lock or unlock every underlay, reachable even when a
        site box covers the drawing and swallows its right-clicks."""
        self.controller.set_underlays_locked(locked)
        self._refresh_all()

    def _choose_pdf_page(self, count: int) -> int | None:
        """Ask which page of a multi-page PDF to use; 0-based, None to cancel."""
        page, ok = QInputDialog.getInt(
            self, "Choose page", f"This PDF has {count} pages. Use page:", 1, 1, count
        )
        return page - 1 if ok else None

    def _export_pdf(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export PDF", "", "PDF files (*.pdf)")
        if path:
            self.controller.export_to_pdf(Path(path))
            required(self.statusBar(), "status bar").showMessage(
                f"Exported {path_text(path)}", 3000)

    def _export_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export PNG", "", "PNG files (*.png)")
        if path:
            self.controller.export_to_png(Path(path))
            required(self.statusBar(), "status bar").showMessage(
                f"Exported {path_text(path)}", 3000)


# How a path is shown (#129, #136). Every character that would hide,
# split, reorder, pad out or overprint a path shows as a mark instead,
# so no part of a path can hide or pass for something else:
# - a tab as "→" and a line feed as "↵", the two most likely;
# - controls, formatting (zero-width and bidi controls among them),
#   line and paragraph separators, private-use, surrogate and unassigned
#   code points, and every space but a plain one, as their code point;
# - characters that draw as blank though they are letters or symbols
#   (Hangul fillers, blank Braille, the Mongolian vowel separator, two
#   Khmer vowels), variation selectors (Mongolian ones too) and the
#   combining grapheme joiner;
# - a combining mark that starts a name, follows one of these marks, or
#   is the third and later in a run, which would draw over its
#   neighbours. One or two after a letter are left: that is how macOS
#   stores an accented name, so "café" written either way looks the same;
# - and the marks themselves, should a real name contain one.
_TAB_MARK, _LINE_MARK, _CUT_MARK = "→", "↵", "…"
_ESCAPED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Zs", "Co", "Cs", "Cn"})
_COMBINING = frozenset({"Mn", "Me"})
_BLANK_LOOKING = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0,
     *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)])
_MARKS = frozenset({_TAB_MARK, _LINE_MARK, _CUT_MARK, "⟨", "⟩"})
_COMBINING_RUN_MAX = 2
# Long enough for a real path; a longer one is shortened in the middle.
_MENU_LABEL_MAX = 120
# A plan name in File → Open saved plan…; a longer one is shortened.
_PLAN_LABEL_MAX = 80
# A device name listed in a question; a longer one is shortened.
_DEVICE_LABEL_MAX = 40
# The id shown beside plans that share a name; a longer one is shortened.
_PLAN_ID_MAX = 40
# Files listed in the notice about files that couldn't be made private.
_NOT_PRIVATE_LISTED = 5


def _shown_pieces(text: str) -> list[str]:
    """How each character of `text` shows, one piece per character."""
    pieces: list[str] = []
    run = 0  # combining marks in a row so far
    after_mark = False  # the piece before this one is a mark, not text
    for i, ch in enumerate(text):
        category = unicodedata.category(ch)
        run = run + 1 if category in _COMBINING else 0
        if ch == "\t":
            pieces.append(_TAB_MARK)
        elif ch == "\n":
            pieces.append(_LINE_MARK)
        elif (
            (ch != " " and category in _ESCAPED_CATEGORIES)
            or ord(ch) in _BLANK_LOOKING
            or ch in _MARKS
            or (category in _COMBINING
                and (i == 0 or text[i - 1] in "/\\" or after_mark
                     or run > _COMBINING_RUN_MAX))
        ):
            pieces.append(f"⟨U+{ord(ch):04X}⟩")
        else:
            pieces.append(ch)
        after_mark = pieces[-1] != ch
    return pieces


def files_not_private_text() -> str:
    """What to tell the user about the files restrict_to_owner couldn't
    make private this run, or "" when there are none. The paths are
    shown as _shortened shows them, at most _NOT_PRIVATE_LISTED."""
    paths = paths_not_private()
    if not paths:
        return ""
    listed = [_shortened(str(path)) for path in paths[:_NOT_PRIVATE_LISTED]]
    if len(paths) > _NOT_PRIVATE_LISTED:
        listed.append(f"and {len(paths) - _NOT_PRIVATE_LISTED} more")
    return (
        "NetPlanner couldn't make these files private, so other users "
        "on this computer may be able to read them:\n\n"
        + "\n".join(listed)
        + "\n\nThis usually means the data folder is on a drive without "
        "file permissions, such as a FAT-formatted USB stick or some "
        "network drives."
    )


def _shown_path(text: str) -> str:
    """`text` with every character that would show oddly made visible."""
    return "".join(_shown_pieces(text))


def _shortened(text: str, limit: int = _MENU_LABEL_MAX) -> str:
    """`text` shown as _shown_path does, on one line, and shortened in
    the middle when longer than `limit` (between marks, never inside
    one). For plain-text places such as list rows; a menu label needs
    _menu_label."""
    pieces = _shown_pieces(text)
    if sum(map(len, pieces)) > limit:
        budget = (limit - 1) // 2
        head: list[str] = []
        while pieces and len("".join(head)) + len(pieces[0]) <= budget:
            head.append(pieces.pop(0))
        tail: list[str] = []
        while pieces and len("".join(tail)) + len(pieces[-1]) <= budget:
            tail.insert(0, pieces.pop())
        pieces = [*head, _CUT_MARK, *tail]
    return "".join(pieces)


def _menu_label(text: str) -> str:
    """`text` as a menu label: shortened as _shortened does, with "&"
    doubled, which Qt would otherwise read as a shortcut (#129)."""
    return _shortened(text).replace("&", "&&")


def _saved_time(saved_at: object) -> datetime | None:
    """A stored plan's last-saved time in local time, or None when it has
    none: saved before times were recorded, or not a time at all (a
    hand-edited database can hold anything in the column)."""
    if not isinstance(saved_at, str):
        return None
    try:
        when = datetime.fromisoformat(saved_at)
    except ValueError:
        return None
    if when.tzinfo is None:
        return None  # save() always writes UTC with its offset
    try:
        return when.astimezone()
    except (OverflowError, OSError):
        return None  # a time at the very edge of the calendar


def _replace_question(
    stored_name: str, *, same_as_open: bool, just_saved: bool = False
) -> tuple[str, str]:
    """Title and text of the question Open project asks when the file is
    a plan already in the database.

    When it is the plan open on screen, the question says so (#160).
    When the user has just answered Save to the unsaved-changes question,
    those changes are in the saved plan, and Yes here would replace them
    with the file's copy, so it says that too; after Discard, or with
    nothing unsaved, it makes no such claim.
    """
    name = _shortened(stored_name, _PLAN_LABEL_MAX)
    if same_as_open:
        lost = (" Yes replaces it with the file, including the changes you "
                "just saved." if just_saved else
                " Yes replaces it with the file, so anything saved to it "
                "that the file doesn't have is lost.")
        return "Plan already open", (
            f"This file is the plan you have open, '{name}', which is also "
            f"saved.{lost}\n\n"
            "Yes: replace the saved plan with the file.\n"
            "No: open the file as a separate copy, keeping the saved plan.")
    return "Plan already saved", (
        f"This file is a plan that is already saved, as '{name}'.\n\n"
        "Yes: replace the saved plan with the file.\n"
        "No: import the file as a separate copy.")


def _saved_plan_entries(plans: list[StoredPlan]) -> list[SavedPlanEntry]:
    """The rows of File → Open saved plan…, newest save first (#213).

    Each row ends with when the plan was last saved, in local time. Plans
    saved before times were recorded have none and come last, by name,
    as all rows were sorted before; ties go by name too.

    A name can come from an imported file, so it is shown as
    _shortened shows it: plain, on one line, and not too long, with the
    whole name in the tooltip. Two plans can show the same name (an
    import kept as a copy, or two long names shortened alike), so those
    rows also show the plan id, shown the same way, since an imported id
    can be any text. Rows that still read the same are numbered, so no
    two rows ever look alike.
    """
    times = {p.plan_id: _saved_time(p.saved_at) for p in plans}

    def newest_first(p: StoredPlan) -> tuple:
        when = times[p.plan_id]
        return (when is None, -when.timestamp() if when else 0.0,
                p.name.casefold(), p.name, p.plan_id)

    ordered = sorted(plans, key=newest_first)
    names = [_shortened(p.name, _PLAN_LABEL_MAX) for p in ordered]
    counts: dict[str, int] = {}
    for label in names:
        counts[label] = counts.get(label, 0) + 1
    entries = []
    seen: set[str] = set()
    for (plan_id, name, _), label in zip(ordered, names, strict=True):
        if counts[label] > 1:
            label = f"{label}  (id {_shortened(plan_id, _PLAN_ID_MAX)})"
        unique, number = label, 2
        while unique in seen:
            unique, number = f"{label} ({number})", number + 1
        seen.add(unique)
        when = times[plan_id]
        saved = f"saved {when:%Y-%m-%d %H:%M}" if when else "save time not recorded"
        tooltip = _plain_tooltip(
            f"{_shown_path(name)}\nid {_shown_path(plan_id)}\n{saved}")
        shown = f"{unique}  —  {when:%Y-%m-%d %H:%M}" if when else unique
        entries.append(SavedPlanEntry(plan_id, shown, tooltip))
    return entries


def _plain_tooltip(text: str) -> str:
    """A tooltip that shows `text` as written: Qt guesses whether a
    tooltip is HTML, so a path with a tag-like name would be rendered."""
    return f"<p style='white-space:pre'>{html.escape(text)}</p>"
