"""The database: SQLite for one person, PostgreSQL for a server. Every change is audited (coremesh.sql)."""

from typing import Any

from coremesh import sql as audit_sql
from sqlalchemy.orm import Session

from . import models


class AuditedSession(Session):
    """A session whose changes are written to the audit log in the same transaction."""


audit_sql.audit_changes(AuditedSession, models.AUDIT_LOG, secret_fields=models.SECRET_FIELDS)

# What was described, tested and concluded stays as it was: a new record is added instead.
audit_sql.keep_history(AuditedSession, {
    models.ControlVersion: set(),
    models.ControlTest: set(),
    models.Assessment: set(),
}, never_deleted=(models.ControlVersion, models.ControlTest, models.Assessment))


def open_database(url: str) -> Any:
    """Opens (and creates) the database at `url`, e.g. sqlite:///assurancemesh.db."""
    return audit_sql.open_database(url, models.Base.metadata, AuditedSession)
