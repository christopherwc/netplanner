"""SQLite database setup (SQLAlchemy 2.0 style).

The schema stores plans as a row per entity. For simplicity the
scaffold serializes device/link payloads as JSON columns; promote
fields to real columns as querying needs grow.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from sqlalchemy import JSON, ForeignKey, String, create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError, StatementError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from netplanner.errors import PersistenceError
from netplanner.permissions import (
    PRIVATE_DIR_MODE,
    PRIVATE_FILE_MODE,
    restrict_to_owner,
)

from .checks import REASON_LIMIT, brief, path_text

logger = logging.getLogger(__name__)


def describe_failure(exc: BaseException) -> str:
    """The error class and its short reason, for a PersistenceError.

    SQLAlchemy's text for a failed statement appends the SQL and its
    parameter list. The message names what failed instead: the class
    and the database driver's reason, e.g. "IntegrityError: UNIQUE
    constraint failed: devices.id". The reason is one line of at most
    REASON_LIMIT characters, its control characters escaped (see
    brief): the driver's own text can
    quote a stored column in full, as sqlite3's "Could not decode to
    UTF-8 column ... with text ..." does. The repository logs this too,
    in place of the original exception.
    """
    if isinstance(exc, StatementError) and exc.orig is not None:
        # An exception with no message of its own still has a class.
        reason = str(exc.orig) or type(exc.orig).__name__
    else:
        reason = str(exc)
    # A StatementError with no orig still appends the SQL on later lines.
    return f"{type(exc).__name__}: {brief(reason, REASON_LIMIT)}"


def default_db_path() -> Path:
    """Where plans live, creating the directory if it is missing.

    This runs during startup, before there is a window to show an error
    in, so a read-only or full home directory has to arrive as a
    PersistenceError naming the path rather than a bare OSError.
    """
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    data_dir = base / "netplanner"
    try:
        data_dir.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
        # mkdir's mode applies only when it creates the directory, and
        # is masked by the umask even then. A data directory left over
        # from a build that predates this needs narrowing too.
        restrict_to_owner(data_dir, PRIVATE_DIR_MODE)
    except OSError as exc:
        logger.exception("Could not create the data directory %s", data_dir)
        raise PersistenceError(
            f"Could not create the data directory {data_dir}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    return data_dir / "plans.db"


class Base(DeclarativeBase):
    pass


class PlanRow(Base):
    __tablename__ = "plans"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(255))

    devices: Mapped[list[DeviceRow]] = relationship(
        back_populates="plan", cascade="all, delete-orphan"
    )
    links: Mapped[list[LinkRow]] = relationship(
        back_populates="plan", cascade="all, delete-orphan"
    )
    meta: Mapped[dict] = mapped_column(JSON, default=dict)  # subnets, vlans, sites
    # When the plan was last saved, as UTC ISO 8601 text (#213). Rows
    # saved before the column existed hold NULL until they are saved again.
    saved_at: Mapped[str | None] = mapped_column(String(32), nullable=True, default=None)


class DeviceRow(Base):
    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"))
    payload: Mapped[dict] = mapped_column(JSON)

    plan: Mapped[PlanRow] = relationship(back_populates="devices")


class LinkRow(Base):
    __tablename__ = "links"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"))
    payload: Mapped[dict] = mapped_column(JSON)

    plan: Mapped[PlanRow] = relationship(back_populates="links")


def make_engine(db_path: Path | None = None) -> Engine:
    """Open the database and ensure the schema exists.

    create_all() is where an unwritable directory, a file that is not a
    database, or a schema from an incompatible build actually surfaces.
    All three are the same thing to the caller — the database could not
    be opened — so they are reported as one PersistenceError naming it.

    The caller owns the returned engine and must dispose() it; the pool
    holds open SQLite connections until it does.
    """
    path = db_path or default_db_path()
    logger.debug("Opening SQLite engine at %s", path_text(path))
    # hide_parameters leaves a failed statement's values out of the
    # exception text, so the log shows the statement without them.
    engine = create_engine(f"sqlite:///{path}", hide_parameters=True)
    try:
        Base.metadata.create_all(engine)
        _add_missing_columns(engine)
    except PersistenceError:
        engine.dispose()  # as below; the message already says what failed
        logger.exception("Could not update the database at %s", path_text(path))
        raise
    except (SQLAlchemyError, OSError) as exc:
        # The engine exists even though the schema step failed, and it
        # may already hold a connection. Dispose it before unwinding or
        # it leaks an open file handle on the way out.
        engine.dispose()
        logger.exception("Could not open the database at %s", path_text(path))
        raise PersistenceError(
            f"Could not open the database {path_text(path)}: {describe_failure(exc)}"
        ) from exc
    # After create_all, so the file exists to be chmod'ed on first run.
    restrict_to_owner(path, PRIVATE_FILE_MODE)
    return engine


# Columns added to a table after databases were already in use, each with
# the statement that adds it. create_all() makes missing tables but never
# alters one that exists, so each is added here, empty, to an older file.
_ADDED_COLUMNS = (
    ("plans", "saved_at", "ALTER TABLE plans ADD COLUMN saved_at VARCHAR(32)"),
)


def _missing_columns(engine: Engine) -> list[tuple[str, str, str]]:
    """The entries of _ADDED_COLUMNS the database doesn't have yet."""
    have = {table: {c["name"] for c in inspect(engine).get_columns(table)}
            for table in {t for t, _, _ in _ADDED_COLUMNS}}
    return [entry for entry in _ADDED_COLUMNS if entry[1] not in have[entry[0]]]


def _add_missing_columns(engine: Engine) -> None:
    """Bring an older database's tables up to the current columns.

    Two instances opening the same older file can both find a column
    missing; the second ALTER then fails, so a failure is checked again
    and passes if the column is there now. A file that can't be written
    (read-only, say) can't gain it, and every query names it, so that is
    reported as the database needing an update this build can't make.
    """
    missing = _missing_columns(engine)
    if not missing:
        return
    try:
        with engine.begin() as connection:
            for table, column, statement in missing:
                logger.info("Adding column %s.%s to the database", table, column)
                connection.execute(text(statement))
    except OperationalError:
        still = _missing_columns(engine)
        if still:
            names = ", ".join(f"{table}.{column}" for table, column, _ in still)
            raise PersistenceError(
                f"The database was made by an older version and needs a new column "
                f"({names}), but it could not be updated; check that it can be written"
            ) from None


def make_session_factory(db_path: Path | None = None) -> sessionmaker:
    """Session factory over a fresh engine.

    Convenience for callers that do not need the engine handle; anything
    long-lived should use make_engine and dispose it (see PlanRepository).
    """
    return sessionmaker(bind=make_engine(db_path), expire_on_commit=False)
