"""
Findings from an Excel workbook, as an auditor or a tester sends them: a row per finding.

As for controls, `plan` says what each row would become and `apply` stores it, all or none. Numbers in such a list
are often 1, 2, 3, so a prefix that says which list it is (AUD-2026) keeps two lists apart, and makes the next edition
of the same list find its own findings.

A list can say that a finding is closed, in words or with a grey row. Closing one here needs evidence, so it is
stored as remedied, for someone to verify. An accepted risk needs who accepted it and until when, which a list does
not say, so the finding stays open. Both are said for the row. A list never moves a finding back.
"""

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

from coremesh import sql as audit_sql
from coremesh.errors import ValidationError
from coremesh.values import date_of, one_of
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models, sheets
from .models import AssuranceReport, Control, Finding
from .service import AssuranceMesh
from .sheets import MAX_BYTES, Item, Row, Sheet, code_of, day_of, headers, plain, text_of, title_from

__all__ = ["FIELDS", "MAX_BYTES", "Item", "Row", "Sheet", "apply", "headers", "plan", "read"]

FIELDS = ("key", "title", "description", "recommendation", "comment", "severity", "state", "found_on", "due", "owner",
          "control", "source")
HEADERS: Dict[str, Tuple[str, ...]] = {
    "key": ("reference", "ref", "finding id", "finding no", "finding number", "issue id", "id", "no", "nr", "number",
            "fund nr", "fund id", "observation nr", "observationsnr", "løbenummer", "nummer", "referencenummer"),
    "title": ("title", "finding", "observation", "issue", "headline", "name", "titel", "fund", "iagttagelse",
              "overskrift", "emne", "navn"),
    "description": ("description", "description of finding", "details", "beskrivelse", "beskrivelse af fund",
                    "uddybning"),
    "recommendation": ("recommendation", "recommendations", "anbefaling", "anbefalinger"),
    "comment": ("management comment", "management response", "comment", "comments", "ledelsens kommentar",
                "ledelsens svar", "kommentar", "kommentarer", "bemærkninger"),
    "severity": ("severity", "rating", "risk rating", "criticality", "priority", "risk", "level", "alvorlighed",
                 "alvor", "kritikalitet", "prioritet", "risiko", "vurdering"),
    "state": ("status", "state", "tilstand"),
    "found_on": ("found on", "found", "found at", "date found", "identified", "reported", "report date", "raised",
                 "date", "fundet", "konstateret", "rapportdato", "dato"),
    "due": ("due", "due date", "deadline", "target date", "remediation date", "frist", "forfaldsdato", "tidsfrist"),
    "owner": ("owner", "responsible", "assignee", "ejer", "ansvarlig"),
    "control": ("our control", "control id", "control reference", "control ref", "control", "control name",
                "report reference", "report ref", "iso control", "iso 27001", "annex a", "kontrolreference",
                "kontrol reference", "kontrol nr", "kontrol id", "kontrol"),
    "source": ("source", "source type", "finding type", "type", "kilde"),
}
LIMITS = {"title": 300, "description": 30_000, "owner": 200}
SEVERITIES = {
    "critical": "CRITICAL", "urgent": "CRITICAL", "kritisk": "CRITICAL", "high": "HIGH", "serious": "HIGH",
    "important": "HIGH", "høj": "HIGH", "alvorlig": "HIGH", "medium": "MEDIUM", "moderate": "MEDIUM",
    "middel": "MEDIUM", "mellem": "MEDIUM", "low": "LOW", "minor": "LOW", "lav": "LOW", "mindre": "LOW"}
STATES = {
    "open": "OPEN", "new": "OPEN", "åben": "OPEN", "åbent": "OPEN", "ny": "OPEN", "in progress": "IN_REMEDIATION",
    "ongoing": "IN_REMEDIATION", "in remediation": "IN_REMEDIATION", "i gang": "IN_REMEDIATION",
    "igangværende": "IN_REMEDIATION", "remediated": "REMEDIATED", "fixed": "REMEDIATED", "udbedret": "REMEDIATED",
    "closed": "CLOSED", "resolved": "CLOSED", "done": "CLOSED", "lukket": "CLOSED", "afsluttet": "CLOSED",
    "løst": "CLOSED", "accepted": "RISK_ACCEPTED", "risk accepted": "RISK_ACCEPTED", "accepteret": "RISK_ACCEPTED",
    "risiko accepteret": "RISK_ACCEPTED"}
SOURCES = {
    "audit": "EXTERNAL_AUDIT", "external audit": "EXTERNAL_AUDIT", "ekstern revision": "EXTERNAL_AUDIT",
    "internal audit": "INTERNAL_AUDIT", "intern revision": "INTERNAL_AUDIT", "isae 3402": "ASSURANCE_REPORT",
    "isae 3000": "ASSURANCE_REPORT", "soc 1": "ASSURANCE_REPORT", "soc 2": "ASSURANCE_REPORT",
    "assurance report": "ASSURANCE_REPORT", "erklæring": "ASSURANCE_REPORT", "pentest": "PENETRATION_TEST",
    "penetration test": "PENETRATION_TEST", "penetrationstest": "PENETRATION_TEST",
    "vulnerability scan": "VULNERABILITY_SCAN", "sårbarhedsscanning": "VULNERABILITY_SCAN", "incident": "INCIDENT",
    "hændelse": "INCIDENT", "self assessment": "SELF_ASSESSMENT", "selvevaluering": "SELF_ASSESSMENT",
    "control test": "CONTROL_TEST", "kontroltest": "CONTROL_TEST"}
WORDS: Dict[str, Dict[str, Any]] = {"severity": SEVERITIES, "state": STATES, "source": SOURCES}
PROGRESS = ("OPEN", "IN_REMEDIATION", "REMEDIATED")         # as far as a list can take a finding, in order
CHANGEABLE = ("title", "description", "severity", "owner", "found_on", "due", "control_id", "source", "state")


def _row(number: int, got: Dict[str, Any]) -> Row:
    row = Row(number)
    if "key" in got:
        row.values["key"] = " ".join(code_of(row, "number", got["key"]).split())
    for f in ("title", "description", "recommendation", "comment", "owner", "control"):
        if f in got:
            text = text_of(got[f])
            row.values[f] = " ".join(text.split()) if f in ("title", "owner", "control") else text
    for f, known in WORDS.items():
        if f in got:
            sheets.words(row, f, known, got[f])
    for f, name in (("found_on", "date it was found"), ("due", "deadline")):
        if f in got:
            day = day_of(got[f])
            if day is not None:
                row.values[f] = day
            else:
                row.warnings.append(f"the {name} {text_of(got[f])!r} is not a clear date and is left out")
    parts = [row.values.pop("description", None),
             *(f"{label}: {v}" for label, f in (("Recommendation", "recommendation"), ("Comment", "comment"))
               if (v := row.values.pop(f, None)))]
    if any(parts):
        row.values["description"] = "\n\n".join(p for p in parts if p)
    if not row.values.get("title") and row.values.get("description"):
        row.values["title"] = title_from(row.values["description"])
    sheets.limit(row, LIMITS)
    return row


KIND = sheets.Kind(FIELDS, HEADERS, lambda found: "title" in found and len(found) > 1, _row,
                   "No sheet has a header row with the finding's title and more about it. Name the columns by hand.",
                   endings={"owner": ("responsible", "ansvarlig")}, colours=True)


def read(content: bytes, filename: str = "", sheet: Optional[str] = None,
         columns: Optional[Dict[str, str]] = None) -> Sheet:
    return sheets.read(KIND, content, filename, sheet, columns)


# -- what it would do ----------------------------------------------------------------------------------------

class _Here:
    """What is stored already, and how a row is matched with it."""

    def __init__(self, s: Session, options: Dict[str, Any]):
        self.prefix = " ".join((options.get("prefix") or "").split())
        self.source = options.get("source") or "EXTERNAL_AUDIT"
        one_of(self.source, models.FINDING_SOURCES, "The source")
        self.found_on: Optional[dt.date] = date_of(options.get("found_on"), "found_on")
        self.grey = bool(options.get("grey_is_closed", True))
        self.report = AssuranceMesh.get(s, AssuranceReport, options["report"]) if options.get("report") else None
        self.findings = {f.key: f for f in s.scalars(select(Finding))}
        self.capitals = {k.casefold(): k for k in self.findings}
        self.controls = list(s.scalars(select(Control)))

    def control(self, text: str) -> Tuple[Optional[str], str]:
        """Our control with that number or title, or the only one with that reference; and why there is none."""
        wanted = text.casefold()
        for match in (lambda c: c.key.casefold() == wanted, lambda c: c.title.casefold() == wanted):
            hits = [c for c in self.controls if match(c)]
            if len(hits) == 1:
                return hits[0].id, ""
        hits = [c for c in self.controls if any(_same_reference(wanted, r) for r in c.framework_refs or [])]
        if len(hits) == 1:
            return hits[0].id, ""
        if hits:
            return None, (f"the control {text!r} could be any of {', '.join(sorted(c.key for c in hits)[:5])}: "
                          "choose it on the finding")
        return None, f"there is no control {text!r} here; it is kept in the description"

    def key(self, number: str) -> str:
        if not number or not self.prefix or number.casefold().startswith(self.prefix.casefold()):
            return number
        return f"{self.prefix}-{number}"


def _same_reference(wanted: str, reference: Dict[str, Any]) -> bool:
    """Whether "A.8.13", "8.13" or "ISO 27001 A.8.13" is this framework reference. Only ISO 27001 has an annex A."""
    ref = str(reference["ref"]).casefold()
    if "27001" not in str(reference["framework"]):
        return wanted == ref
    wanted = re.sub(r"^iso\S*\s+(27001)?(:\d{4})?\s*", "", wanted)
    return re.sub(r"^a\.?\s*(?=\d)", "", wanted) == re.sub(r"^a\.", "", ref)


def plan(am: AssuranceMesh, sheet: Sheet, **options: Any) -> List[Item]:
    """
    What each row would become, in the sheet's order. Nothing is written. Options:
    prefix (put before each number), found_on (for rows without a date), source (EXTERNAL_AUDIT unless the row says
    another), report (the id of the assurance report they are from) and grey_is_closed (True).
    """
    with am.read() as s:
        return _plan(s, sheet, options)


def _plan(s: Session, sheet: Sheet, options: Dict[str, Any]) -> List[Item]:
    here = _Here(s, options)
    _number(sheet, here)
    used: Dict[str, List[int]] = {}
    for row in sheet.rows:
        if row.values.get("title") and here.key(_given(row)):
            used.setdefault(here.key(_given(row)).casefold(), []).append(row.number)
    return [_item(row, here, used) for row in sheet.rows]


def _given(row: Row) -> str:
    return str(row.values.get("key") or row.values.get("made_key") or "")


def _number(sheet: Sheet, here: _Here) -> None:
    """Gives the rows without a number one: that of the finding with the same title from the same list, or the next."""
    for row in sheet.rows:
        row.values.pop("made_key", None)
    if not here.prefix:
        return
    mine = {f.title.casefold(): k for k, f in here.findings.items() if k.startswith(f"{here.prefix}-")}
    taken = {k.casefold() for k in here.findings} | {here.key(_given(r)).casefold() for r in sheet.rows}
    following = 1
    for row in sheet.rows:
        title = row.values.get("title")
        if not title or row.values.get("key") or row.problems:
            continue
        key = mine.get(title.casefold())
        while key is None:
            candidate = f"{here.prefix}-{following}"
            following += 1
            if candidate.casefold() not in taken:
                key = candidate
        mine[title.casefold()] = key           # a second row with the title is said to be the same
        row.values["made_key"] = key


def _item(row: Row, here: _Here, used: Dict[str, List[int]]) -> Item:
    v = {k: x for k, x in row.values.items() if k not in ("key", "made_key")}
    item = Item(row.number, "error", here.key(_given(row)), v.get("title") or "", v, problems=list(row.problems),
                warnings=list(row.warnings))
    if not v.get("title"):
        item.action, item.problems = "skip", ["it does not say what was found"]
        return item
    if not item.key and not item.problems:
        item.problems.append("it has no number: give a prefix, and it gets one")
    elif item.key.isdecimal():
        item.problems.append(f"the number {item.key} does not say which list it is from: give a prefix")
    if row.values.get("made_key"):
        item.warnings.append(f"it has no number and gets {item.key}")
    if len(item.key) > 60:
        item.problems.append("the key is longer than 60 characters")
    same = used.get(item.key.casefold(), []) if item.key else []
    if len(same) > 1:
        item.problems.append(f"the number is used in rows {', '.join(map(str, same))}")
    if "control" in v:
        text = v.pop("control")
        control_id, why = here.control(text)
        if control_id:
            v["control_id"] = control_id
        else:
            item.warnings.append(why)
            v["description"] = "\n\n".join(x for x in (v.get("description"), f"Control: {text}") if x)
    _state(row, item, here)
    found = here.findings.get(item.key)
    if found is None:
        _new(item, here)
    else:
        _known(item, here, found)
    if item.problems:
        item.action = "error"
    return item


def _state(row: Row, item: Item, here: _Here) -> None:
    """What the list says of the state, and what that can be here."""
    v, said = item.fields, item.fields.get("state")
    if row.grey and here.grey:
        if said in ("OPEN", "IN_REMEDIATION"):
            item.warnings.append("the row is grey, but its status is not closed; it is read as closed")
        said = "CLOSED"
    found = here.findings.get(item.key)
    if said == "CLOSED":
        v["state"] = "REMEDIATED"
        if found is None or found.state in ("OPEN", "IN_REMEDIATION"):
            item.warnings.append("the list says it is closed; it is stored as remedied until someone names the "
                                 "evidence")
    elif said == "RISK_ACCEPTED":
        v.pop("state")
        if found is None or found.state != "RISK_ACCEPTED":
            item.warnings.append("the list says the risk is accepted; that is not stored before it is recorded who "
                                 "accepted it, and until when")


def _new(item: Item, here: _Here) -> None:
    v = item.fields
    near = here.capitals.get(item.key.casefold())
    if near and item.key:
        item.problems.append(f"there is a finding {near!r}, which differs only in capitals")
    if "found_on" not in v and here.found_on:
        v["found_on"] = here.found_on
    if "found_on" not in v:
        item.problems.append("it does not say when it was found: give the date of the list")
    if "severity" not in v:
        item.warnings.append("it has no severity and is stored as medium")
        v["severity"] = "MEDIUM"
    v.setdefault("state", "OPEN")
    v.setdefault("source", here.source)
    if here.report:
        v["report_id"] = here.report.id
    item.action = "create"


def _known(item: Item, here: _Here, found: Finding) -> None:
    """What the list changes on a finding that is here. A cell that is empty in the list changes nothing."""
    v = item.fields
    if here.report and found.report_id != here.report.id:
        item.problems.append("a finding with this number is here from another place: give another prefix")
    state = v.pop("state", None)
    if state in PROGRESS:
        if found.state in PROGRESS and PROGRESS.index(state) > PROGRESS.index(found.state):
            v["state"] = state
        elif state != found.state and state != "REMEDIATED":
            item.warnings.append(f"the list says {plain(state)}, but it is {plain(found.state)} here; that is kept")
    for f in CHANGEABLE:
        old = getattr(found, f)
        if f in v and v[f] != old and not (isinstance(old, str) and " ".join(old.split()) == " ".join(v[f].split())):
            item.changes[f] = (old, v[f])
    if item.changes and found.state == "CLOSED":
        item.warnings.append("the finding is closed here and is not changed")
        item.changes = {}
    item.action = "change" if item.changes else "same"


# -- storing ------------------------------------------------------------------------------------------------

def apply(am: AssuranceMesh, sheet: Sheet, *, update: bool = False, reason: Optional[str] = None,
          skip_errors: bool = False, **options: Any) -> Dict[str, Any]:
    """Stores the plan in one transaction, made again on what is here now. Findings that are here are only changed with
    `update` and a reason. Rows that cannot be used stop the import unless they are to be left out."""
    reason = (reason or "").strip() or None
    if update and not reason:
        raise ValidationError("Say why the findings change, e.g. which edition of the list it is.")
    where = f"{sheet.filename or 'a workbook'}, sheet {sheet.name}"
    with am.write(f"{reason or 'Imported'} ({where})") as s:
        items = _plan(s, sheet, options)
        sheets.refuse_errors(items, skip_errors)
        made = [i for i in items if i.action == "create"]
        for i in made:
            am._add_finding(s, i.key, i.fields["title"], {k: v for k, v in i.fields.items() if k not in
                                                         ("title", "state")}, i.fields["state"])
        changed = [i for i in items if i.action == "change"] if update else []
        for i in changed:
            f = s.scalars(select(Finding).where(Finding.key == i.key)).one()
            new = {name: value for name, (_, value) in i.changes.items()}
            f.state = new.pop("state", f.state)
            if "control_id" in new:            # they were of the control it was on before
                new.update(implementation_id=None, test_id=None)
            am._apply(f, new, am.FINDING_FIELDS)
            am._check_finding(s, f)
        result = {"created": len(made), "changed": len(changed),
                  "not_changed": 0 if update else sum(1 for i in items if i.action == "change"),
                  "same": sum(1 for i in items if i.action == "same"),
                  "left_out": sum(1 for i in items if i.action in ("skip", "error"))}
        audit_sql.append(s, models.AUDIT_LOG, "IMPORT", "findings", None, {
            "file": sheet.filename, "sha256": sheet.sha256, "sheet": sheet.name, **result})
    return result
