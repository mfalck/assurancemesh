"""The database: SQLite for one person, PostgreSQL for a server. Every change is audited (coremesh.sql)."""

from typing import Any

from coremesh import sql as audit_sql
from sqlalchemy import event, inspect, text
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
    models.EvidenceReview: set(),
    models.ReportReview: set(),
    models.EvidenceCorrection: set(),
    models.ObjectiveVersion: set(),
    models.Measurement: set(),
    models.ObjectiveAssessment: set(),
    models.TaskDecision: set(),
    models.PolicyVersion: set(),
    models.PolicyDecision: set(),
    models.PolicyException: set(),
    models.ExceptionDecision: set(),
    models.RuleVersion: set(),
    models.RuleCheck: set(),
    models.Scan: set(),
}, never_deleted=(models.ControlVersion, models.ControlTest, models.Assessment, models.EvidenceReview,
                  models.ReportReview,
                  models.EvidenceCorrection, models.ObjectiveVersion, models.Measurement,
                  models.ObjectiveAssessment, models.TaskDecision, models.PolicyVersion, models.PolicyDecision,
                  models.PolicyException, models.ExceptionDecision, models.RuleVersion, models.RuleCheck,
                  models.Scan))


WAIT = 60_000            # milliseconds a change waits for another one that is being stored, such as a large scan


def _wait_for_others(connection: Any, _record: Any) -> None:
    cursor = connection.cursor()
    cursor.execute(f"PRAGMA busy_timeout={WAIT}")
    cursor.close()


def prepare(engine: Any) -> None:
    """Adds what a database from an earlier version lacks: tables, and columns that may be empty."""
    models.Base.metadata.create_all(engine)
    found = inspect(engine)
    with engine.begin() as c:
        for table in models.Base.metadata.sorted_tables:
            have = {column["name"] for column in found.get_columns(table.name)}
            for column in table.columns:
                if column.name not in have:
                    if not column.nullable:
                        raise RuntimeError(f"{table.name}.{column.name} cannot be added to an existing database.")
                    kind = column.type.compile(engine.dialect)
                    c.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{column.name}" {kind}'))


def open_database(url: str) -> Any:
    """Opens (and creates or brings up to date) the database at `url`, e.g. sqlite:///assurancemesh.db."""
    sessions = audit_sql.open_database(url, models.Base.metadata, AuditedSession)
    engine = sessions.kw["bind"]
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _wait_for_others)
        engine.dispose()                         # a connection that is open already does not wait
    prepare(engine)
    return sessions
