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
from sqlalchemy.exc import SQLAlchemyError, StatementError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from netplanner.errors import PersistenceError
from netplanner.permissions import (
    PRIVATE_DIR_MODE,
    PRIVATE_FILE_MODE,
    restrict_to_owner,
)

from .checks import REASON_LIMIT, brief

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
    logger.debug("Opening SQLite engine at %s", path)
    # hide_parameters leaves a failed statement's values out of the
    # exception text, so the log shows the statement without them.
    engine = create_engine(f"sqlite:///{path}", hide_parameters=True)
    try:
        Base.metadata.create_all(engine)
        _add_missing_columns(engine)
    except (SQLAlchemyError, OSError) as exc:
        # The engine exists even though the schema step failed, and it
        # may already hold a connection. Dispose it before unwinding or
        # it leaks an open file handle on the way out.
        engine.dispose()
        logger.exception("Could not open the database at %s", path)
        raise PersistenceError(
            f"Could not open the database {path}: {describe_failure(exc)}"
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


def _add_missing_columns(engine: Engine) -> None:
    """Bring an older database's tables up to the current columns."""
    have = {table: {c["name"] for c in inspect(engine).get_columns(table)}
            for table in {t for t, _, _ in _ADDED_COLUMNS}}
    with engine.begin() as connection:
        for table, column, statement in _ADDED_COLUMNS:
            if column not in have[table]:
                logger.info("Adding column %s.%s to the database", table, column)
                connection.execute(text(statement))


def make_session_factory(db_path: Path | None = None) -> sessionmaker:
    """Session factory over a fresh engine.

    Convenience for callers that do not need the engine handle; anything
    long-lived should use make_engine and dispose it (see PlanRepository).
    """
    return sessionmaker(bind=make_engine(db_path), expire_on_commit=False)
