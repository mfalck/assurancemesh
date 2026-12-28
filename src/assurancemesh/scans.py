"""
Vulnerability scans: what is open, for how long, and when someone last looked.

- A scan source is one scan that is made again and again: a scanner and what it covers. It says which controls it is
  about.
- A scan is one export from it, added in the order they were made and never changed. The file itself is not kept, only
  its name and SHA-256.
- A vulnerability is followed from scan to scan, by its host and the scanner's number for it. It is fixed when a scan
  says so, or when a complete scan no longer has it. A scan that is not complete only adds.
- A host that had open vulnerabilities and is not in a complete scan at all may be gone, or may not have been scanned.
  Its vulnerabilities become fixed, but no rule is met until the host is seen again or someone confirms that it is gone.
  The same goes for a scan with nothing in it.
- How long it has been open counts from the first day it was found. When neither the file nor an earlier complete scan
  says that, its age is not known, and a rule does not call it new.
"""

import datetime as dt
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

from coremesh.errors import ConflictError, NotFoundError, ValidationError
from coremesh.values import date_of, one_of
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .models import Scan, ScanSource, Vulnerability
from .read_scan import ScanFile

DROP = 10                                   # so many gone from a host at once, with few left, is worth a question
MAX_FOLLOWED = 50_000                       # vulnerabilities in one file, without those that are only information
NOTES = {
    "GONE": "{count} hosts with open vulnerabilities are not in the file, and theirs become fixed. Were they scanned? "
            "{examples}",
    "DROP": "{count} hosts have far fewer vulnerabilities than in the last scan. Could the scanner still log in? "
            "{examples}",
    "EMPTY": "The file has no vulnerabilities: everything that is open becomes fixed",
    "NOT_COMPLETE": "The scan is not complete: nothing becomes fixed because it is missing from the file",
    "SAME_FILE": "The same file was stored before, as the scan of {date}",
    "OLDER": "The newest date in the file is {date}, which is before the scan's",
    "NO_DATES": "The file does not say when {count} new vulnerabilities were first found, so their age is not known",
    "QUALYS": "The severities are numbers, read as Qualys levels: 5 is critical and 1 is information",
    "CVSS": "The severities are numbers, read as CVSS scores: from 9 is critical, from 7 is high",
    "LEFT_OUT": "{count} rows without a host or a vulnerability are left out",
}


def _today() -> dt.date:
    return dt.date.today()


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _note(code: str, **values: Any) -> Dict[str, Any]:
    said = {k: str(v) if isinstance(v, dt.date) else v for k, v in values.items()}
    return {"code": code, **said, "text": NOTES[code].format(**said)}


def _lacked(fixed: Sequence[Vulnerability], file: ScanFile) -> List[str]:
    """The hosts whose vulnerabilities become fixed because the file does not mention the host at all."""
    return sorted({v.host for v in fixed if v.key not in file.found and v.host.casefold() not in file.hosts})


class Scans:
    """The part of AssuranceMesh (service.py) that is about vulnerability scans."""

    # what the rest of the service gives
    read: Any
    write: Any
    _new: Any
    _apply: Any
    _control: Any

    def _source(self, s: Session, name_or_id: str) -> ScanSource:
        found = self._source_or_none(s, name_or_id)
        if found is None:
            raise NotFoundError(f"Scan source {name_or_id!r} not found.")
        return found

    @staticmethod
    def _source_or_none(s: Session, name_or_id: str) -> Optional[ScanSource]:
        by_id: Optional[ScanSource] = s.get(ScanSource, name_or_id)
        return by_id or s.scalar(select(ScanSource).where(ScanSource.name == _text(name_or_id)))

    @staticmethod
    def _scans(s: Session, source_id: str) -> List[Scan]:
        return list(s.scalars(select(Scan).where(Scan.source_id == source_id).order_by(Scan.number)))

    def plan_scan(self, file: ScanFile, source: str, scanned_on: Any, *, complete: bool = False,
                  control_ids: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """What storing the scan would do. Nothing is written."""
        with self.read() as s:
            return self._plan_scan(s, file, source, scanned_on, complete, control_ids)[0]

    def store_scan(self, file: ScanFile, source: str, scanned_on: Any, *, complete: bool = False,
                   control_ids: Optional[Sequence[str]] = None) -> Dict[str, Any]:
        """Adds the scan and brings the source's vulnerabilities up to date. A new source needs the controls it is
        about; `complete` says that the scan covered everything the source covers, so that what it no longer has
        is fixed."""
        with self.write(f"Scan {file.filename}".strip()) as s:
            said, day, todo = self._plan_scan(s, file, source, scanned_on, complete, control_ids)
            controls = None if control_ids is None else self._controls(s, control_ids)
            src = self._source_or_none(s, source)
            if src is None:
                src = self._new(s, ScanSource(name=_text(source), control_ids=controls))
            elif controls is not None and set(controls) != set(src.control_ids):
                src.control_ids = controls
            for one, was in todo["seen"]:
                if was is None:
                    s.add(Vulnerability(
                        source_id=src.id, key=one.key, host=one.host, code=one.code or None, title=one.title,
                        cve=one.cve or None, severity=one.severity, first_found=one.first_found or day,
                        dated=bool(one.first_found or todo["earlier_complete"]), state="OPEN"))
                    continue
                if one.first_found and (not was.dated or one.first_found < was.first_found):
                    was.first_found, was.dated = min(one.first_found, was.first_found), True
                if was.state != "OPEN":                       # it came back: it counts from when it was first found
                    was.state, was.fixed_on = "OPEN", None
                for name, value in (("severity", one.severity), ("title", one.title), ("cve", one.cve or None)):
                    if getattr(was, name) != value:
                        setattr(was, name, value)
            doubts = self._doubts_after(src.doubts, file, day, complete, todo["fixed"])
            if doubts != (src.doubts or None):
                src.doubts = doubts
            for was in todo["fixed"]:
                was.state, was.fixed_on = "FIXED", day
            self._new(s, Scan(
                source_id=src.id, number=said["number"], scanned_on=day, complete=bool(complete),
                filename=file.filename, sha256=file.sha256, control_ids=list(src.control_ids),
                hosts=len(file.hosts), open=said["open"],
                result={k: said[k] for k in ("new", "reopened", "still_open", "fixed", "informational", "left_out")}))
            return {**said, "source_id": src.id}

    @staticmethod
    def _doubts_after(before: Optional[Dict[str, Any]], file: ScanFile, day: dt.date, complete: bool,
                      fixed: Sequence[Vulnerability]) -> Optional[Dict[str, Any]]:
        hosts = {h: on for h, on in ((before or {}).get("hosts") or {}).items() if h.casefold() not in file.hosts}
        empty = None if file.hosts else (before or {}).get("empty")
        if complete:
            hosts.update({h: str(day) for h in _lacked(fixed, file)})
            empty = None if file.hosts else empty or str(day)
        return {"hosts": hosts, "empty": empty} if hosts or empty else None

    def confirm_scan(self, source: str, reason: str) -> ScanSource:
        """Someone has looked into it: the hosts that a complete scan lacked are gone, or an empty scan was right.
        The reason is kept in the audit log with what was confirmed."""
        if not _text(reason):
            raise ValidationError("Say how you know, e.g. that the servers were taken down.")
        with self.write(reason) as s:
            src = self._source(s, source)
            if not src.doubts:
                raise ConflictError("Nothing in this scan waits for a confirmation.")
            src.doubts = None
            s.flush()
            return src

    def _controls(self, s: Session, ids: Sequence[str]) -> List[str]:
        if not ids:
            raise ValidationError("Say which controls the scan is about.")
        return list(dict.fromkeys(self._control(s, c).id for c in ids))

    def _plan_scan(self, s: Session, file: ScanFile, source: str, scanned_on: Any, complete: bool,
                   control_ids: Optional[Sequence[str]]) -> Tuple[Dict[str, Any], dt.date, Dict[str, Any]]:
        if not isinstance(complete, bool):       # "false" as text would count as true, and everything become fixed
            raise ValidationError("complete must be true or false.")
        day = date_of(scanned_on, "scanned_on")
        if day is None:
            raise ValidationError("Say which day the scan was made.")
        if day > _today():
            raise ValidationError("The scan's date is in the future.")
        if not _text(source):
            raise ValidationError("Say which scan it is, e.g. Nessus, operation.")
        if len(_text(source)) > 200:
            raise ValidationError("The scan's name is longer than 200 characters.")
        if len(file.found) > MAX_FOLLOWED:
            raise ValidationError(f"The file has more than {MAX_FOLLOWED:,} vulnerabilities. Divide it between several "
                                  "scan sources.")
        late = next((f for f in file.found.values() if f.first_found and f.first_found > day), None)
        if late is not None:
            raise ValidationError(f"{late.title} was first found {late.first_found}, which is after the scan's date.")
        if not file.found and not complete:
            raise ValidationError("The file has no vulnerabilities, and the scan is not complete, so it says nothing.")
        src = self._source_or_none(s, source)
        if src is None:
            self._controls(s, control_ids or ())
        elif src.state != "ACTIVE":
            raise ConflictError("The scan source is retired; take it up again to add a scan.")
        elif control_ids is not None:
            self._controls(s, control_ids)
        scans = self._scans(s, src.id) if src else []
        if scans and day < scans[-1].scanned_on:
            raise ConflictError(f"There is a scan of {scans[-1].scanned_on} already. Add scans in the order they "
                                "were made.")
        followed = s.scalars(select(Vulnerability).where(Vulnerability.source_id == src.id)) if src else ()
        here = {v.key: v for v in followed}
        seen = [(f, here.get(f.key)) for f in file.found.values() if not f.fixed]
        fixed = [v for v in here.values() if v.state == "OPEN" and (
            f.fixed if (f := file.found.get(v.key)) is not None else complete)]
        new = [f for f, was in seen if was is None]
        earlier_complete = any(x.complete for x in scans)
        kept = [(f.severity, f.key) for f, _ in seen] + [
            (v.severity, v.key) for v in here.values()
            if v.state == "OPEN" and v.key not in file.found and not complete]
        said = {
            "source": _text(source), "new_source": src is None, "number": len(scans) + 1, "scanned_on": day,
            "complete": bool(complete), "new": len(new),
            "reopened": sum(1 for _, was in seen if was is not None and was.state != "OPEN"),
            "still_open": sum(1 for _, was in seen if was is not None and was.state == "OPEN"), "fixed": len(fixed),
            "informational": file.informational, "left_out": file.left_out, "hosts": len(file.hosts),
            "open": {x: sum(1 for severity, _ in kept if severity == x) for x in reversed(models.SEVERITY)},
            "columns": file.columns}
        said["notes"] = self._notes(file, day, complete, scans, fixed,
                                    0 if earlier_complete else sum(1 for f in new if not f.first_found))
        return said, day, {"seen": seen, "fixed": fixed, "earlier_complete": earlier_complete}

    @staticmethod
    def _notes(file: ScanFile, day: dt.date, complete: bool, scans: Sequence[Scan], fixed: Sequence[Vulnerability],
               undated: int) -> List[Dict[str, Any]]:
        out = []
        same = next((x for x in reversed(scans) if x.sha256 == file.sha256), None)
        if same is not None:
            out.append(_note("SAME_FILE", date=same.scanned_on))
        if not complete:
            out.append(_note("NOT_COMPLETE"))
        elif not file.found:
            out.append(_note("EMPTY"))
        gone = _lacked(fixed, file) if complete else []
        if gone:
            out.append(_note("GONE", count=len(gone), examples=", ".join(gone[:5])))
        less = Counter(v.host for v in fixed if v.key not in file.found and v.host not in gone) if complete else {}
        left = Counter(f.host.casefold() for f in file.found.values() if not f.fixed)
        dropped = sorted(h for h, n in less.items() if n >= DROP and n >= 4 * left[h.casefold()])
        if dropped:
            out.append(_note("DROP", count=len(dropped), examples=", ".join(dropped[:5])))
        if file.last_found and file.last_found < day:
            out.append(_note("OLDER", date=file.last_found))
        if undated:
            out.append(_note("NO_DATES", count=undated))
        if file.scale != "WORDS":
            out.append(_note(file.scale))
        if file.left_out:
            out.append(_note("LEFT_OUT", count=file.left_out))
        return out

    def update_scan_source(self, source: str, reason: Optional[str] = None, **fields: Any) -> ScanSource:
        """Its name, the controls it is about, its notes, and whether it is still made (state)."""
        with self.write(reason) as s:
            src = self._source(s, source)
            state = src.state
            if "control_ids" in fields:
                fields["control_ids"] = self._controls(s, fields["control_ids"])
            self._apply(src, fields, ("name", "control_ids", "state", "notes"))
            src.name = _text(src.name)
            if not src.name:
                raise ValidationError("A scan source needs a name.")
            one_of(src.state, models.CONTROL_STATES, "The state")
            if src.state != state and not _text(reason):
                raise ValidationError("Say why the scan source is retired or taken up again.")
            s.flush()
            return src

    def scan_sources(self) -> List[Dict[str, Any]]:
        """Every source with its newest scan, and what is open."""
        with self.read() as s:
            return [self._source_status(s, x) for x in s.scalars(select(ScanSource).order_by(ScanSource.name))]

    def scan_source(self, source: str, worst: int = 200) -> Dict[str, Any]:
        """A source with its scans, oldest first, and the `worst` open vulnerabilities: by severity, then oldest."""
        with self.read() as s:
            src = self._source(s, source)
            rows = sorted(self._open(s, src.id), key=lambda v: (
                -models.SEVERITY.index(v.severity), v.first_found, v.host, v.title))
            return {"source": src, "status": self._source_status(s, src), "scans": self._scans(s, src.id),
                    "vulnerabilities": rows[:max(0, worst)]}

    @staticmethod
    def _open(s: Session, source_id: str) -> List[Vulnerability]:
        return list(s.scalars(select(Vulnerability).where(
            Vulnerability.source_id == source_id, Vulnerability.state == "OPEN")))

    def _source_status(self, s: Session, src: ScanSource) -> Dict[str, Any]:
        scans = self._scans(s, src.id)
        whole = [x for x in scans if x.complete]
        rows = s.execute(select(Vulnerability.severity, Vulnerability.first_found).where(
            Vulnerability.source_id == src.id, Vulnerability.state == "OPEN")).all()
        return {"id": src.id, "name": src.name, "state": src.state, "control_ids": src.control_ids, "notes": src.notes,
                "scans": len(scans), "newest": scans[-1].scanned_on if scans else None,
                "newest_complete": whole[-1].scanned_on if whole else None, "doubts": src.doubts,
                "open": {x: sum(1 for severity, _ in rows if severity == x) for x in reversed(models.SEVERITY)},
                "oldest": min((first for _, first in rows), default=None)}
