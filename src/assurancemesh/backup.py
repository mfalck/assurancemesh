"""
Backup and restore of a SQLite database, also while the program is running. A backup is a whole, checked
copy: SQLite finds it sound, and its audit log's hash chain is intact. It is not encrypted: keep it where the
database itself could be kept. PostgreSQL has its own tools (pg_dump and pg_restore).
"""

import contextlib
import datetime as dt
import os
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict

from coremesh import sql as audit_sql
from coremesh.errors import ConflictError, NotFoundError, ValidationError
from coremesh.files import make_private
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from . import models


def database_file(sessions: Any) -> str:
    url = sessions.kw["bind"].url
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValidationError("Only a SQLite file is backed up here; use pg_dump and pg_restore for PostgreSQL.")
    return str(url.database)


def _copy(source: str, target: str) -> None:
    """Copies page by page through SQLite, so that a change being written is wholly in the copy or not at all."""
    with contextlib.closing(sqlite3.connect(source)) as a, contextlib.closing(sqlite3.connect(target)) as b:
        a.backup(b)


def check(path: str) -> Dict[str, Any]:
    """Refuses a file that is damaged, is not this program's, or whose audit log has been changed."""
    if not os.path.isfile(path):
        raise NotFoundError(f"There is no file {path}.")
    try:
        with contextlib.closing(sqlite3.connect(path)) as c:
            sound = c.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.DatabaseError:
        raise ValidationError(f"{path} is not a SQLite database.") from None
    if sound != "ok":
        raise ValidationError(f"{path} is damaged: {sound}")
    if not models.OWN_TABLES <= tables:
        raise ValidationError(f"{path} is not a database of this program.")
    engine = create_engine(f"sqlite:///{path}")
    try:
        with Session(engine) as s:
            log = audit_sql.verify(s, models.AUDIT_LOG)
    finally:
        engine.dispose()
    if not log["ok"]:
        raise ValidationError(f"The audit log in {path} has been changed: {log['errors'][0]}")
    if not log["entries"]:
        raise ValidationError(f"The audit log in {path} is empty: nothing was recorded, or the log was removed.")
    return {"file": path, "audit_entries": log["entries"], "head_hash": log["head_hash"]}


def backup(sessions: Any, target: str) -> Dict[str, Any]:
    source = database_file(sessions)
    if os.path.lexists(target):
        raise ConflictError(f"{target} already exists; a backup never replaces a file.")
    part = f"{target}.part"
    Path(part).parent.mkdir(parents=True, exist_ok=True)
    with open(part, "xb"):      # made private before anything is in it
        pass
    try:
        make_private(part)
        _copy(source, part)
        result = check(part)
        os.rename(part, target)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)
    return {**result, "file": target}


def restore(sessions: Any, source: str, prepare: Callable[[Any], None], replace: bool = False) -> Dict[str, Any]:
    """Puts a backup in place of the database. What was there is itself backed up first, beside it."""
    live = database_file(sessions)
    if os.path.exists(source) and os.path.samefile(source, live):
        raise ValidationError("That is the database itself, not a backup of it.")
    result = check(source)
    with contextlib.closing(sqlite3.connect(live)) as c:
        used = c.execute("SELECT count(*) FROM audit_log").fetchone()[0]
    kept = None
    if used:
        if not replace:
            raise ConflictError(f"{live} already has data; restore with --replace to put the backup in its place.")
        kept = f"{live}.before-restore-{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        backup(sessions, kept)
    engine = sessions.kw["bind"]
    engine.dispose()
    try:                        # sqlite3's backup would wait for ever for a database in use
        with contextlib.closing(sqlite3.connect(live, timeout=5)) as c:
            c.execute("BEGIN EXCLUSIVE")
            c.rollback()
    except sqlite3.OperationalError:
        raise ConflictError(f"{live} is in use; stop the program first.") from None
    _copy(source, live)
    make_private(live)
    prepare(engine)
    return {**result, "restored_to": live, "previous_kept_as": kept}
