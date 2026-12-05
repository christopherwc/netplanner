"""Drive the real NetPlanner GUI from a script or an interactive REPL.

Runs the actual MainWindow (palette, canvas, menus, dialogs) in-process,
headless by default (QT_QPA_PLATFORM=offscreen), and accepts one command
per line from a script file or stdin. Every command runs on the Qt GUI
thread; the next line is not read until it finishes.

    uv run python .claude/skills/run-netplanner/driver.py script.txt
    uv run python .claude/skills/run-netplanner/driver.py        # REPL on stdin

State is isolated: XDG_DATA_HOME, NETPLANNER_SETTINGS_PATH and
NETPLANNER_LOG_DIR point into a fresh temp dir (or $NP_DRIVER_HOME), so
the driver never touches the user's real plans.db or preferences.

Popup menus (the port picker) and modal dialogs (message boxes, the
template picker) would block a script forever. A watcher answers them
from a queue filled by `answer`, `link` and `template`. A popup or modal
nobody queued an answer for is screenshotted, its text printed, and
dismissed, so a script never hangs on an unexpected dialog.

Run `help` for the command list.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shlex
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from typing import NoReturn

# ---------------------------------------------------------------- isolation
# Must happen before netplanner is imported: paths are read at import/startup.
_HOME = Path(os.environ.get("NP_DRIVER_HOME") or tempfile.mkdtemp(prefix="np-driver-"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["XDG_DATA_HOME"] = str(_HOME / "data")
os.environ["NETPLANNER_SETTINGS_PATH"] = str(_HOME / "settings.conf")
os.environ["NETPLANNER_LOG_DIR"] = str(_HOME / "logs")
SHOTS = Path(os.environ.get("NP_SHOTS", _HOME / "shots"))
SHOTS.mkdir(parents=True, exist_ok=True)

from PyQt6.QtCore import QObject, QPointF, Qt, QTimer, pyqtSignal  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QDialog,
    QMenu,
    QMessageBox,
    QPushButton,
    QWidget,
)

from netplanner.app.controller import AppController  # noqa: E402
from netplanner.domain.catalog import find_template  # noqa: E402
from netplanner.gui.canvas import DeviceItem  # noqa: E402
from netplanner.gui.main_window import MainWindow  # noqa: E402
from netplanner.log import setup_logging  # noqa: E402

HELP = """\
commands (one per line; '#' starts a comment; quote args with spaces):
  tool <text>                 click the palette button whose label contains <text>
                              (router, switch, 'card reader', fiber, ethernet, select, site...)
  click <x> <y>               left-click the canvas at SCENE coordinates
  place <tool> <x> <y>        tool + click: drop an auto-named device (rtr1, sw1, ...)
  template <Vendor/Model> <x> <y>
                              place a catalog model through the real template picker
                              (e.g. template Cisco/C9300-48P 400 0)
  link <devA> <portA> <devB> <portB> [media]
                              cable two devices through the real port-picker popups;
                              media = ethernet (default), fiber, wireless, serial, wan
  answer <text>               queue an answer for the next popup/dialog: a menu entry
                              prefix, a button label (OK, Cancel, Yes...), or 'close'
  menu <Top/Item[/Sub]>       trigger a menu action, e.g. menu 'Plan/Validate',
                              menu 'Plan/Auto layout/Circular'
  ss [name]                   screenshot the window -> $NP_SHOTS/<name>.png
  ss-canvas [name]            screenshot just the canvas viewport
  devices                     list devices, their ports, and links
  validate                    print validation issues
  export <png|pdf|netplan> <path>   (relative paths land in $NP_SHOTS)
  fit                         fit every item into the view (do this before ss)
  undo | redo | layout [spring|circular|kamada_kawai] | zoom <in|out|reset>
  eval <python>               run Python with win, ctl, plan, app, scene in scope
                              (the rest of the line as written, quotes and all)
  wait <ms>                   let the event loop run
  help | quit                 quit discards unsaved edits unless an answer is queued
"""


class Driver(QObject):
    line_ready = pyqtSignal(str)

    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self.ctl = AppController()
        self.win = MainWindow(self.ctl)
        self.win.show()
        self.answers: list[str] = []
        self.modal_count = 0
        self.failed = 0  # commands that reported an error; the exit code says so
        # What went wrong inside the running command without raising: an
        # error dialog the app showed, or a queued answer nothing matched.
        self.problems: list[str] = []
        self.done = threading.Event()
        # Set once the app is quitting, so the feeder stops sending lines:
        # by cmd_quit before it asks Qt to quit (quit, Quit, 'quit'), and
        # when the last window closes (menu File/Quit). aboutToQuit comes
        # only once the loop has exited, too late for the feeder, but it is
        # where the database handles are released, whichever way the app
        # quits; close() is safe to call twice.
        self.quitting = threading.Event()
        app.lastWindowClosed.connect(self.quitting.set)
        app.aboutToQuit.connect(self.ctl.close)
        self.line_ready.connect(self.run_line)
        # The watcher: answers popups/modals that open inside nested event loops.
        self.watch = QTimer(self)
        self.watch.setInterval(50)
        self.watch.timeout.connect(self._service_blockers)
        self.watch.start()
        QTest.qWaitForWindowExposed(self.win)

    # ------------------------------------------------------------ helpers
    @property
    def scene(self):
        return self.win.canvas.scene()

    def _palette_button(self, text: str) -> QPushButton:
        want = text.lower()
        buttons = list(self.win.palette_dock.findChildren(QPushButton))
        exact = [b for b in buttons if _plain(b.text()).lower() == want]
        partial = [b for b in buttons if want in _plain(b.text()).lower()]
        hits = exact or partial
        if not hits:
            labels = ", ".join(repr(_plain(b.text())) for b in buttons)
            raise ValueError(f"no palette button matches {text!r}; buttons: {labels}")
        return hits[0]

    def _click_scene(self, x: float, y: float) -> None:
        view = self.win.canvas
        pt = view.mapFromScene(QPointF(x, y))
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=pt)
        self.app.processEvents()

    def _device_item(self, name: str) -> DeviceItem:
        for item in self.scene.items():
            if isinstance(item, DeviceItem) and item.device.name == name:
                return item
        names = sorted(i.device.name for i in self.scene.items() if isinstance(i, DeviceItem))
        raise ValueError(f"no device named {name!r}; devices: {names}")

    def _device_click_point(self, item: DeviceItem) -> QPointF:
        # Click the card's header strip, not its centre: the centre can sit
        # over a port row or a child item that is not the DeviceItem itself.
        r = item.sceneBoundingRect()
        return QPointF(r.center().x(), r.top() + 8)

    def _shot(self, widget: QWidget, name: str) -> Path:
        path = SHOTS / (name if name.endswith(".png") else f"{name}.png")
        widget.grab().save(str(path))
        return path

    # ------------------------------------------------- popups & modal dialogs
    def _service_blockers(self) -> None:
        popup = QApplication.activePopupWidget()
        if isinstance(popup, QMenu):
            self._answer_menu(popup)
            return
        modal = QApplication.activeModalWidget()
        if modal is not None and modal is not self.win:
            self._answer_modal(modal)

    def _answer_menu(self, menu: QMenu) -> None:
        entries = [a for a in menu.actions() if not a.isSeparator() and a.text()]
        if self.answers:
            want = self.answers.pop(0)
            for act in entries:
                if _plain(act.text()).lower().startswith(want.lower()):
                    menu.setActiveAction(act)
                    QTest.keyClick(menu, Qt.Key.Key_Return)
                    print(f"  popup: chose {_plain(act.text())!r}")
                    return
            print(f"  popup: no entry starts with {want!r}; dismissed")
            self.problems.append(f"no popup entry starts with {want!r}")
        else:
            print("  popup: no answer queued; dismissed")
        print("  popup entries: " + ", ".join(repr(_plain(a.text())) for a in entries))
        menu.close()

    def _answer_modal(self, modal: QWidget) -> None:
        self.modal_count += 1
        shot = self._shot(modal, f"modal-{self.modal_count}")
        title = modal.windowTitle()
        body = modal.text() if isinstance(modal, QMessageBox) else ""
        print(f"  modal: {type(modal).__name__} {title!r} -> {shot}")
        if body:
            print("  modal text: " + body.replace("\n", " | "))
        # The app reports a failed action with a critical message box
        # (MainWindow._guarded and the import errors): the command failed.
        if isinstance(modal, QMessageBox) and modal.icon() == QMessageBox.Icon.Critical:
            # The whole message, minus the log path: the exception text is
            # on the lines after "That action failed:".
            text = " ".join(ln.strip() for ln in body.split("Details were")[0].splitlines()
                            if ln.strip()) if body else title
            self.problems.append(f"the app showed an error: {text}")
        want = self.answers.pop(0) if self.answers else "close"
        filler = getattr(self, f"_fill_{type(modal).__name__}", None)
        if filler is not None and want.startswith("tpl:"):
            filler(modal, want[4:])
            return
        for btn in modal.findChildren(QPushButton):
            if _plain(btn.text()).lower() == want.lower():
                print(f"  modal: pressed {_plain(btn.text())!r}")
                btn.click()
                return
        print(f"  modal: closed ({want!r})")
        if want.lower() != "close":  # a queued answer that named no button here
            self.problems.append(f"no button {want!r} in {title!r}")
        if isinstance(modal, QDialog):
            modal.reject()
        else:
            modal.close()

    def _fill_TemplatePickerDialog(self, dialog, key: str) -> None:
        template = find_template(key)
        if template is None:
            print(f"  template: {key!r} not in catalog; cancelled")
            self.problems.append(f"template {key!r} not in catalog")
            dialog.reject()
            return
        dialog.search.setText(template.model)
        self.app.processEvents()
        from PyQt6.QtWidgets import QTreeWidgetItemIterator

        it = QTreeWidgetItemIterator(dialog.tree)
        while it.value():
            item = it.value()
            if dialog._template_of(item) == template:
                dialog.tree.setCurrentItem(item)
                print(f"  template: selected {template.label}")
                dialog.accept()
                return
            it += 1
        print(f"  template: {key!r} not shown in picker; cancelled")
        dialog.reject()

    # -------------------------------------------------------------- commands
    def run_line(self, line: str) -> None:
        try:
            line = line.strip()
            if not line or line.startswith("#"):
                return
            print(f"> {line}")
            head, *tail = line.split(None, 1)
            if head.lower() == "eval":
                # Python, passed on as written: shlex would strip its
                # quotes, so eval ctl.rename_plan("X") lost the string (#214).
                cmd, rest = "eval", [_unwrapped(tail[0] if tail else "")]
            else:
                args = shlex.split(line)
                cmd, rest = args[0].lower().replace("-", "_"), args[1:]
            handler = getattr(self, f"cmd_{cmd}", None)
            if handler is None:
                raise ValueError(f"unknown command {cmd!r} (try 'help')")
            self.problems.clear()
            handler(*rest)
            self.app.processEvents()
            if self.problems:
                raise RuntimeError("; ".join(self.problems))
            print("ok")
        except SystemExit:
            raise
        except Exception as exc:  # report and keep going: a REPL must survive typos
            print(f"error: {type(exc).__name__}: {exc}")
            self.failed += 1
            if os.environ.get("NP_DRIVER_TRACE"):
                traceback.print_exc()
        finally:
            sys.stdout.flush()
            self.done.set()

    def cmd_help(self) -> None:
        print(HELP, end="")

    def cmd_tool(self, *text: str) -> None:
        btn = self._palette_button(" ".join(text))
        btn.click()
        print(f"  armed: {_plain(btn.text())!r}")

    def cmd_click(self, x: str, y: str) -> None:
        self._click_scene(float(x), float(y))

    def cmd_place(self, tool: str, x: str, y: str) -> None:
        before = {d.id for d in self.ctl.plan.devices}
        self.cmd_tool(tool)
        self._click_scene(float(x), float(y))
        new = [d for d in self.ctl.plan.devices if d.id not in before]
        print("  placed: " + (", ".join(d.name for d in new) or "nothing"))

    def cmd_template(self, key: str, x: str, y: str) -> None:
        before = {d.id for d in self.ctl.plan.devices}
        self.answers.append(f"tpl:{key}")
        self.win.palette_dock._template_btn.click()  # opens the modal picker
        self._click_scene(float(x), float(y))
        new = [d for d in self.ctl.plan.devices if d.id not in before]
        for d in new:
            print(f"  placed: {d.name} ({d.device_model}, {len(d.interfaces)} interfaces)")
        if not new:
            print("  placed: nothing")
        self.win.palette_dock.reset_to_select()

    def cmd_link(self, a: str, a_port: str, b: str, b_port: str, media: str = "ethernet") -> None:
        if QApplication.platformName().startswith("wayland"):  # wayland-egl too
            # A Wayland compositor shows a popup only in answer to a real
            # input event; the driver's clicks are synthetic, so each port
            # picker closes the moment it opens and no link is made (#154).
            raise RuntimeError(
                "port pickers can't open on Wayland from the driver's synthetic clicks; "
                "run with QT_QPA_PLATFORM=offscreen (the default) or xcb under xvfb-run")
        before = len(self.ctl.plan.links)
        items = [self._device_item(a), self._device_item(b)]  # fail before clicking anything
        self.cmd_tool(media)
        self.answers += [a_port, b_port]
        try:
            for item in items:
                p = self._device_click_point(item)
                self._click_scene(p.x(), p.y())
        finally:
            # A port that did not match leaves an answer queued; it must not
            # leak into whatever popup or dialog comes next.
            self.answers.clear()
            self.win.palette_dock.reset_to_select()
        made = len(self.ctl.plan.links) - before
        print(f"  links created: {made}")

    def cmd_answer(self, *text: str) -> None:
        self.answers.append(" ".join(text))

    def cmd_menu(self, *words: str) -> None:
        """Trigger the menu entry at a path like 'Plan/Auto layout/Circular'.

        At each level an entry's exact text is tried first, so an Open
        Recent entry (an absolute path: slashes, any case, '&') works as
        the last part when given in full. Otherwise one '/'-separated part
        is matched, ignoring case, the spaces around it and a trailing '…'
        (not '...'): a whole name first, then a prefix that fits exactly one
        entry. A recent file must be given as stored: its resolved absolute
        path. Each submenu is
        opened (aboutToShow) before it is read, since some fill themselves
        only then. Hidden entries are skipped. A path that ends at a
        submenu, runs through a plain action, has an empty part, or reaches
        a disabled entry is an error, never a silent ok.
        """
        path = " ".join(words).strip()
        rest = path
        actions = self.win.menuBar().actions()
        in_recent = False
        while True:
            shown = [a for a in actions if a.text() and a.isVisible()]
            # Path entries (Open Recent) are shown as stored, '&' and all,
            # so one copied from the list matches.
            choices = ", ".join(repr(_shown(a)) for a in shown) or "(empty)"
            exact = [a for a in shown if rest == _label(a) or rest.startswith(_label(a) + "/")]
            if exact:
                act = max(exact, key=lambda a: len(_label(a)))
                rest = rest[len(_label(act)):]
            else:
                part, _, after = rest.partition("/")
                key = part.strip().rstrip("…").lower()
                if not key:
                    # A leading '/' names a file in Open Recent; anywhere
                    # else it is an empty part ('Plan//Validate').
                    if in_recent and rest.strip():
                        raise ValueError(f"no recent file {rest.strip()!r} among {choices}")
                    raise ValueError(f"empty part in menu path {path!r}")
                names = [(_plain(a.text()).rstrip("…").lower(), a) for a in shown]
                hits = ([a for n, a in names if n == key]
                        or [a for n, a in names if n.startswith(key)])
                if len(hits) != 1:
                    raise ValueError(
                        f"{'ambiguous' if hits else 'no'} menu entry {part.strip()!r} "
                        f"among {choices}")
                act, rest = hits[0], ("/" + after if _ else "")
            if not act.isEnabled():
                raise ValueError(f"{_shown(act)!r} is disabled")
            if not rest:
                break
            sub = act.menu()
            if sub is None:
                raise ValueError(f"{_shown(act)!r} is an action, not a menu")
            rest = rest[1:].lstrip(" ")  # the '/' after this entry, and any spaces
            in_recent = sub is self.win._recent_menu
            sub.aboutToShow.emit()  # Open Recent lists its files only when opened
            actions = sub.actions()
        if act.menu() is not None:
            # A submenu's own entry does nothing when triggered (#114).
            act.menu().aboutToShow.emit()
            entries = ", ".join(
                repr(_shown(a)) for a in act.menu().actions()
                if a.text() and a.isVisible()) or "(empty)"
            raise ValueError(f"{path!r} is a submenu; pick one of {entries}")
        act.trigger()

    def cmd_ss(self, name: str = "window") -> None:
        print(f"  saved {self._shot(self.win, name)}")

    def cmd_ss_canvas(self, name: str = "canvas") -> None:
        print(f"  saved {self._shot(self.win.canvas.viewport(), name)}")

    def cmd_devices(self) -> None:
        plan = self.ctl.plan
        for d in plan.devices:
            ports = ", ".join(i.name for i in d.interfaces[:6])
            more = f" +{len(d.interfaces) - 6}" if len(d.interfaces) > 6 else ""
            print(f"  {d.name:10} {d.device_type.value:22} ({d.x:.0f},{d.y:.0f}) "
                  f"{d.device_model or '-'} [{ports}{more}]")
        for link in plan.links:
            a, b = plan.get_device(link.a_device_id), plan.get_device(link.b_device_id)
            print(f"  link {a.name}:{self.ctl.interface_name(a.id, link.a_interface_id)} -> "
                  f"{b.name}:{self.ctl.interface_name(b.id, link.b_interface_id)} "
                  f"{link.link_type.value} {link.bandwidth_mbps} Mbps")

    def cmd_validate(self) -> None:
        issues = self.ctl.validate_plan()
        for issue in issues:
            print(f"  [{issue.severity.value}] {issue.message}")
        print(f"  {len(issues)} issue(s)")

    def cmd_export(self, kind: str, path: str) -> None:
        target = Path(path)
        if not target.is_absolute():
            target = SHOTS / target  # keep artifacts together, out of the repo
        {"png": self.ctl.export_to_png, "pdf": self.ctl.export_to_pdf,
         "netplan": self.ctl.export_project}[kind](target)
        print(f"  wrote {target} ({target.stat().st_size} bytes)")

    def cmd_undo(self) -> None:
        self.win._undo()

    def cmd_redo(self) -> None:
        self.win._redo()

    def cmd_layout(self, algorithm: str = "spring") -> None:
        self.ctl.run_auto_layout(algorithm)
        self.win._refresh_all()

    def cmd_zoom(self, how: str) -> None:
        {"in": self.win.canvas.zoom_in, "out": self.win.canvas.zoom_out,
         "reset": self.win.canvas.reset_zoom}[how]()

    def cmd_fit(self) -> None:
        # The view never scrolls to new items by itself, so anything placed
        # at negative or far coordinates is off-screen in a screenshot.
        view = self.win.canvas
        rect = self.scene.itemsBoundingRect().adjusted(-40, -40, 40, 40)
        view.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)

    def cmd_eval(self, *code: str) -> None:
        src = " ".join(code)
        scope = {"win": self.win, "ctl": self.ctl, "plan": self.ctl.plan,
                 "app": self.app, "scene": self.scene, "driver": self}
        # Deliberate: this is a local debugging REPL fed only by the agent
        # or person running it, the same trust level as `python -c`.
        try:
            # nosemgrep: python.lang.security.audit.eval-detected.eval-detected
            print(f"  {eval(src, scope)!r}")  # noqa: S307
        except SyntaxError:
            # nosemgrep: python.lang.security.audit.exec-detected.exec-detected
            exec(src, scope)  # noqa: S102

    def cmd_wait(self, ms: str) -> None:
        QTest.qWait(int(ms))

    def cmd_quit(self) -> None:
        # Unsaved edits make the window ask to save on close, and with no
        # answer queued the watcher's reply is Cancel, so quit would never
        # exit (#158). Then the edits are discarded, and said so; a queued
        # answer (answer Save, answer Discard) is left to the question.
        if self.ctl.has_unsaved_changes and not self.answers:
            print("  unsaved edits discarded (queue 'answer Save' first to keep them)")
            self.ctl.commands.mark_clean()
        self.quitting.set()  # before the loop exits, so the feeder sees it in time
        self.app.quit()  # aboutToQuit then closes the database (see __init__)


def _unwrapped(code: str) -> str:
    """An eval argument with one pair of quotes around the whole of it
    taken off, as shlex took them off before #214, so an older script's
    eval "assert ..." still runs its assert rather than naming a string."""
    if len(code) >= 2 and code[0] in "'\"" and code[-1] == code[0] and code[0] not in code[1:-1]:
        return code[1:-1]
    return code


def _shown(action) -> str:
    """An entry as error messages name it: an Open Recent entry by its
    path, anything else by its text without accelerator marks."""
    data = action.data()
    return data if isinstance(data, str) else _plain(action.text())


def _label(action) -> str:
    """An entry's own name: an Open Recent entry's path, which its data
    holds ('&' escaped as '&&' in the shown text), or else its text."""
    data = action.data()
    return data if isinstance(data, str) else action.text()


def _plain(text: str) -> str:
    """Menu/button text without accelerators, glyph prefixes or the rate suffix."""
    # "&&" is a literal "&"; a single "&" marks the accelerator.
    text = text.replace("&&", "\0").replace("&", "").replace("\0", "&")
    return text.lstrip("⧉🗨▭— ").strip()


def main() -> NoReturn:
    setup_logging()
    app = QApplication(sys.argv[:1])
    driver = Driver(app)
    source = sys.argv[1] if len(sys.argv) > 1 else "-"
    interactive = source == "-" and sys.stdin.isatty()
    print(f"netplanner driver ready (platform={app.platformName()}, shots={SHOTS}, home={_HOME})")
    sys.stdout.flush()

    def pump(stream) -> bool:
        """Feed `stream` line by line; True once the app is quitting."""
        while True:
            if interactive:
                print("np> ", end="", flush=True)
            line = stream.readline()
            if not line:
                return False
            driver.done.clear()
            try:
                driver.line_ready.emit(line)
            except RuntimeError:  # the app has quit and Qt deleted the driver
                return True
            driver.done.wait()  # one command at a time, even across nested loops
            if driver.quitting.is_set():
                return True  # the app is closing; feed nothing more

    def feed() -> None:
        if source == "-":
            quit_sent = pump(sys.stdin)
        else:
            try:
                stream = open(source, encoding="utf-8")  # noqa: SIM115 - the with below closes it
            except OSError as exc:
                # Raised here, the thread would die and the app wait forever.
                print(f"error: cannot read script: {exc}", flush=True)
                driver.failed += 1
                quit_sent = False
            else:
                with stream:
                    quit_sent = pump(stream)
        if quit_sent or driver.quitting.is_set():
            return  # emitting again would reach a driver Qt has already deleted
        # A QTimer started on this thread would never fire (no event loop
        # here), so quit goes through the same queued signal as commands.
        # The app may quit between the check and here: nothing left to stop.
        with contextlib.suppress(RuntimeError):
            driver.line_ready.emit("quit")

    threading.Thread(target=feed, daemon=True).start()
    code = app.exec() or (1 if driver.failed else 0)
    # Leave without interpreter teardown (#124). Normal exit destroys the
    # QApplication, the window and their Qt children in whatever order
    # Python's collector reaches them, while the feeder thread may still
    # be alive, and that crashed one run in three or so (exit 134 or 139)
    # after every command had succeeded. By here aboutToQuit has closed
    # the database, so only buffered output is left: flush it and go.
    # A run with any failed command exits 1, so a script that went wrong
    # doesn't read as a success.
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


if __name__ == "__main__":
    main()
