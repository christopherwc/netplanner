"""Application entry point."""

from __future__ import annotations

import logging
import sys
from types import TracebackType

logger = logging.getLogger(__name__)


def _report_unhandled(
    exc_type: type[BaseException],
    exc: BaseException,
    tb: TracebackType | None,
) -> None:
    """Log an unhandled exception and tell the user where to look.

    PyQt6 calls sys.excepthook for an exception escaping a slot; with
    no hook of its own installed it would abort the process, but with
    this one the event loop carries on. So the dialog says the app is
    still running and that the action may not have finished, rather
    than leaving the user to guess whether the plan is intact.

    Menu actions are already wrapped by MainWindow._guarded and recover
    in place; this is the net under everything else, chiefly canvas and
    dialog event handlers.
    """
    from netplanner.errors import CLOSING_NOTE, UNFINISHED_NOTE, failure_text
    from netplanner.gui.qtutil import PlainMessageBox
    from netplanner.log import details_text

    # The log keeps the whole traceback; the dialog quotes the error's
    # first line, escaped and cut (see errors.error_text). Only inside
    # the event loop does the app carry on: an error escaping main()
    # itself, before app.exec() or in its cleanup, ends the process.
    logger.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
    note = UNFINISHED_NOTE if _event_loop_running else CLOSING_NOTE
    PlainMessageBox.critical(
        None,
        "NetPlanner",
        failure_text(exc, "An unexpected error occurred:", details_text(),
                     note=note, unforeseen=True),
    )


# True while app.exec() runs, when an exception reaching the hook leaves
# the app running; see _report_unhandled.
_event_loop_running = False


def main() -> int:
    """Start the GUI, with logging configured before anything else runs."""
    import platform

    from PyQt6.QtWidgets import QApplication

    from netplanner.app.controller import AppController
    from netplanner.errors import error_text
    from netplanner.gui.main_window import MainWindow, files_not_private_text
    from netplanner.gui.qtutil import PlainMessageBox
    from netplanner.log import details_text, log_file_path, setup_logging

    setup_logging()
    logger.info(
        "NetPlanner starting (python %s on %s); log file: %s",
        platform.python_version(), platform.system(), log_file_path(),
    )

    app = QApplication(sys.argv)
    sys.excepthook = _report_unhandled

    # Startup touches the filesystem — the data directory, the database,
    # its schema — and any of it can fail on a read-only home or a
    # corrupt file. Before this, that surfaced as a traceback on a
    # stderr nobody reads when launching from a desktop menu, and no
    # window ever appeared.
    try:
        controller = AppController()
        window = MainWindow(controller)
    except Exception as exc:
        logger.exception("Startup failed")
        # The window that would have shown the notice about files that
        # couldn't be made private never opens, so this message says it.
        not_private = files_not_private_text()
        PlainMessageBox.critical(
            None,
            "NetPlanner could not start",
            f"{type(exc).__name__}: {error_text(exc)}\n\n{details_text()}"
            + (f"\n\n{not_private}" if not_private else ""),
        )
        return 1

    window.show()
    try:
        # After show(), so the window is up behind the notice. Every
        # startup chmod has run by now: the log, the data folder, the
        # database. Inside the try, so the controller is closed even if
        # the notice fails.
        window.warn_files_not_private()
        global _event_loop_running
        _event_loop_running = True
        try:
            return app.exec()
        finally:
            _event_loop_running = False
    finally:
        # The repository pools SQLite connections and holds the database
        # file open; closing it here means shutdown releases the handles
        # deterministically instead of leaving them to the collector.
        controller.close()


if __name__ == "__main__":
    raise SystemExit(main())
