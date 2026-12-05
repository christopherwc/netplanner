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

from netplanner.persistence.checks import shown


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
