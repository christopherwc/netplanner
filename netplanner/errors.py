"""NetPlanner's exception hierarchy.

Every boundary failure (database, filesystem, export, config import)
is re-raised as one of these, with a message that states what was being
attempted, on which object, and why it failed — so an error dialog or a
log line is diagnosable on its own, without reproducing the problem.

The original exception is chained with ``raise ... from exc`` so the
full underlying traceback stays in the log. The exceptions are a stored
plan that can't be rebuilt, a failed database operation and an export
that fails while drawing: their error text can quote stored content in
full, so the loaders, the repository and the exporters log a short
reason, where it failed and the traceback's frames instead, and raise
the error with no original attached. Plan and other names, which have
no length limit, are quoted through ``shown()``.
"""

from __future__ import annotations

from netplanner.persistence.checks import brief, shown


class NetPlannerError(Exception):
    """Base for all NetPlanner-raised errors.

    The GUI's slot guard treats these as "expected" failures: their
    messages are written for humans and shown verbatim in the dialog.
    """


class PersistenceError(NetPlannerError):
    """Saving or loading a plan failed (SQLite or .netplan file)."""


class ProjectFileError(PersistenceError):
    """A .netplan file couldn't be read, or isn't a plan: a fault of the
    file itself, unlike a failure to store the plan once read (#138)."""


class NewerFormatError(ProjectFileError):
    """A .netplan file from a newer format version than this build reads.
    Not a fault of the file: it opens once NetPlanner is updated (#237)."""


class IdConflictError(PersistenceError):
    """A plan's devices or links reuse ids another stored plan owns.

    Device and link rows are keyed by their own id, so saving would move
    the other plan's rows into this one. The repository refuses instead.
    """


class PlanExistsError(PersistenceError):
    """An imported plan's id is that of a plan already stored.

    Importing would replace that plan; the caller asks first.
    """

    def __init__(self, plan, stored_name: str):
        self.plan = plan  # the plan as read: adopt this one, not a re-read
        self.stored_name = stored_name
        super().__init__(f"A plan with this id is already saved, as {shown(stored_name)}")


class ExportError(NetPlannerError):
    """Rendering a plan to PDF or PNG failed."""


class ConfigImportError(NetPlannerError):
    """Reading a configuration file from disk failed."""


class UnderlayImportError(NetPlannerError):
    """Reading a PDF or image to use as an underlay failed."""


# How much of an error's text a catch-all dialog quotes. NetPlanner's
# own messages are built short already (names through shown(), paths
# through path_text()), so they get room for the reason at their end;
# any other error's text can quote anything, so it is cut at 160.
_OWN_MESSAGE_MAX = 600
_FOREIGN_MESSAGE_MAX = 160


def error_text(exc: BaseException) -> str:
    """An error as a catch-all dialog shows it: its first line, escaped
    and cut (see brief). The log keeps the whole traceback."""
    limit = _OWN_MESSAGE_MAX if isinstance(exc, NetPlannerError) else _FOREIGN_MESSAGE_MAX
    return brief(str(exc), limit)


# Said after an error NetPlanner didn't foresee: the app is still up, but
# whatever was being done may have stopped partway (#202).
UNFINISHED_NOTE = (
    "NetPlanner is still running, but what you were doing may not have "
    "finished. Check the plan before you save it."
)


# Said when an error escapes while NetPlanner is starting up or shutting
# down, outside the event loop: the process ends after the dialog.
CLOSING_NOTE = "NetPlanner has to close."


def failure_text(exc: BaseException, headline: str, details: str, *,
                 note: str = UNFINISHED_NOTE, unforeseen: bool = False) -> str:
    """A catch-all dialog's text: what failed, why, and where the details are.

    NetPlanner's own errors are written for people, so they are shown as
    written. Any other error is named by its class, as a bug is, and
    followed by note. unforeseen says the error escaped every handler,
    so even one of NetPlanner's own may have stopped an action partway,
    and gets the note too.
    """
    if isinstance(exc, NetPlannerError):
        tail = f"{note}\n\n{details}" if unforeseen else details
        return f"{headline}\n\n{error_text(exc)}\n\n{tail}"
    return (f"{headline}\n\n{type(exc).__name__}: {error_text(exc)}\n\n"
            f"{note}\n\n{details}")
