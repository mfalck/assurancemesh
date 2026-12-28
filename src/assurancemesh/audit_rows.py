"""
Whether the records are as the audit log says. The hash chain shows a changed log; this shows a record that was changed,
added or removed in the database itself, past the program.

The log holds every value a record was made with and every change of it, so what each record should be is worked out
from it and compared with what is there. Not compared: secrets, which the log does not hold, and `updated_at`.
Someone who can write in the database can also write a new log with a new chain: keep the newest hash somewhere else.
"""

import datetime as dt
import json
from typing import Any, Dict, List, Tuple

from coremesh import sql as audit_sql
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from . import models

SHOWN = 20                                  # errors that are written out; the rest are counted
SKIPPED = {"updated_at", *models.SECRET_FIELDS}
CHANGES = ("CREATE", "UPDATE", "DELETE")


def _comparable(value: Any) -> Any:
    """As it is after a round through the log: times in UTC, dates as text, tuples as lists."""
    if isinstance(value, dt.datetime):
        aware = audit_sql.aware(value) or value
        return aware.astimezone(dt.timezone.utc).isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _comparable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_comparable(v) for v in value]
    return value


def _same(there: Any, logged: Any) -> bool:
    there = _comparable(there)
    if isinstance(logged, str) and isinstance(there, str) and there != logged and "T" in logged:
        try:                                # a time that was logged without its zone, or in another one
            return bool(there == _comparable(dt.datetime.fromisoformat(logged)))
        except ValueError:
            return False
    return bool(there == logged)


def _unsaid(column: Any, value: Any) -> bool:
    """Whether a value the log says nothing of can be there: empty, or the default a new version gave the column."""
    default = getattr(column.default, "arg", None) if getattr(column.default, "is_scalar", False) else None
    return value in (None, "", [], {}) or value == default


def _expected(s: Session) -> Tuple[Dict[Tuple[str, str], Dict[str, Any]], Dict[Tuple[str, str], int]]:
    """What the log says each record is now, and the entry that deleted those that are gone."""
    log = models.AUDIT_LOG
    now: Dict[Tuple[str, str], Dict[str, Any]] = {}
    gone: Dict[Tuple[str, str], int] = {}
    rows = s.execute(select(log.c.seq, log.c.action, log.c.entity_type, log.c.entity_id, log.c.changes)
                     .where(log.c.action.in_(CHANGES), log.c.entity_id.is_not(None)).order_by(log.c.seq))
    for seq, action, kind, entity_id, changes in rows:
        key = kind, str(entity_id)
        if action == "DELETE":
            now.pop(key, None)
            gone[key] = seq
            continue
        if action == "CREATE":
            now[key] = {}
            gone.pop(key, None)
        try:
            now.setdefault(key, {}).update({k: v[1] for k, v in json.loads(changes).items()})
        except (ValueError, TypeError, AttributeError, IndexError, KeyError):
            continue                        # an entry that was changed: the chain says so
    return now, gone


def errors(s: Session) -> List[str]:
    """What differs between the records and the log, in words. Only what the database has is looked at, so a backup from
    an earlier version can be checked too."""
    expected, gone = _expected(s)
    database = inspect(s.connection())
    tables = set(database.get_table_names())
    out: List[str] = []
    for mapper in models.Base.registry.mappers:
        cls = mapper.class_
        if not getattr(cls, "__audited__", False) or cls.__table__.name not in tables:
            continue
        kind = getattr(cls, "__audit_name__", cls.__name__)
        have = {c["name"] for c in database.get_columns(cls.__table__.name)}
        fields = {a.key: a.columns[0] for a in mapper.column_attrs
                  if a.columns[0].name in have and a.key not in SKIPPED}
        seen = set()
        for row in s.execute(select(*(c.label(k) for k, c in fields.items()))):
            values = dict(row._mapping)
            key = kind, str(values["id"])
            seen.add(key)
            logged = expected.get(key)
            if logged is None:
                said = f"says it was deleted (entry {gone[key]})" if key in gone else "does not say it was made"
                out.append(f"{kind} {key[1]} is in the database, but the log {said}")
                continue
            wrong = [k for k, column in fields.items() if not (
                _same(values[k], logged[k]) if k in logged else _unsaid(column, values[k]))]
            if wrong:
                out.append(f"{kind} {key[1]} was changed in the database, not in the log: {', '.join(sorted(wrong))}")
        out += [f"{kind} {i} is gone from the database, but the log does not say it was deleted"
                for k, i in expected if k == kind and (k, i) not in seen]
    return out


def verify(s: Session) -> Dict[str, Any]:
    """Whether the log's chain is intact and the records are as it says: {"ok", "entries", "head_hash", "errors"}."""
    result = audit_sql.verify(s, models.AUDIT_LOG)
    changed = errors(s)
    more = [f"and {len(changed) - SHOWN} more records"] if len(changed) > SHOWN else []
    found = [*result["errors"], *changed[:SHOWN], *more]
    return {**result, "ok": not found, "errors": found}
