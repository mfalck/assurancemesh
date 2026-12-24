"""
Controls from an Excel workbook: a row per control, with its number and what it does.

`read` finds the header row and the columns (English and Danish headers are recognised, and any column can be
named by hand). `plan` says what each row would become, without writing anything: a new control, a change of one
that is here, the same as it is, a row that is left out, or one that cannot be used, with every reason. `apply`
stores it in one transaction.

What the sheet does not say clearly is not guessed. Nothing is concluded about a control: a column that says that
one is implemented or effective is not read, and is named with the other columns that were not.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from coremesh import sql as audit_sql
from coremesh.errors import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models, sheets
from .models import Control, ControlVersion
from .service import AssuranceMesh
from .sheets import MAX_BYTES, Item, Row, Sheet, code_of, headers, text_of, title_from

__all__ = ["FIELDS", "MAX_BYTES", "Item", "Row", "Sheet", "apply", "headers", "plan", "read"]

FIELDS = ("key", "title", "description", "objective", "kind", "frequency", "automated", "owner", "references", "notes")
# Headers that are recognised, compared without case, spaces and punctuation; the first match wins.
HEADERS: Dict[str, Tuple[str, ...]] = {
    "key": ("control id", "control no", "control number", "control key", "kontrol id", "kontrolid", "kontrol nr",
            "kontrolnr", "kontrolnummer", "kontrol nummer", "key", "number", "nummer", "no", "nr", "id"),
    "title": ("title", "control title", "control name", "name", "heading", "titel", "kontroltitel", "kontrolnavn",
              "navn", "overskrift", "emne", "control", "kontrol"),
    "description": ("description", "control description", "control activity", "control", "activity", "beskrivelse",
                    "kontrolbeskrivelse", "beskrivelse af kontrol", "kontrolaktivitet", "kontrol", "aktivitet"),
    "objective": ("objective", "control objective", "purpose", "kontrolmål", "formål", "mål"),
    "kind": ("kind", "control type", "type", "control kind", "kontroltype", "kontrolart"),
    "frequency": ("frequency", "how often", "frekvens", "hyppighed", "kontrolfrekvens", "interval"),
    "automated": ("automated", "automatic", "automatisk", "automatiseret"),
    "owner": ("owner", "control owner", "responsible", "kontrolejer", "ejer", "kontrolansvarlig", "ansvarlig"),
    "references": ("references", "reference", "framework references", "framework reference", "ref", "iso reference",
                   "iso ref", "iso 27001", "iso iec 27001", "iso 27002", "iso iec 27002", "annex a", "referencer",
                   "rammereference", "rammereferencer", "iso referencer", "anneks a", "bilag a"),
    "notes": ("notes", "note", "comment", "comments", "remarks", "noter", "kommentar", "kommentarer", "bemærkning",
              "bemærkninger"),
}
LIMITS = {"key": 60, "title": 300, "description": 30_000, "objective": 10_000, "owner": 200, "notes": 10_000}
KINDS = {"preventive": "PREVENTIVE", "forebyggende": "PREVENTIVE", "præventiv": "PREVENTIVE",
         "detective": "DETECTIVE", "opdagende": "DETECTIVE", "detektiv": "DETECTIVE", "corrective": "CORRECTIVE",
         "korrigerende": "CORRECTIVE", "directive": "DIRECTIVE", "styrende": "DIRECTIVE"}
FREQUENCIES = {
    "continuous": "CONTINUOUS", "continuously": "CONTINUOUS", "løbende": "CONTINUOUS", "kontinuerlig": "CONTINUOUS",
    "kontinuerligt": "CONTINUOUS", "daily": "DAILY", "daglig": "DAILY", "dagligt": "DAILY", "weekly": "WEEKLY",
    "ugentlig": "WEEKLY", "ugentligt": "WEEKLY", "monthly": "MONTHLY", "månedlig": "MONTHLY", "månedligt": "MONTHLY",
    "quarterly": "QUARTERLY", "kvartalsvis": "QUARTERLY", "kvartalsvist": "QUARTERLY",
    "half yearly": "HALF_YEARLY", "semi annual": "HALF_YEARLY", "semi annually": "HALF_YEARLY",
    "semiannual": "HALF_YEARLY", "semiannually": "HALF_YEARLY",
    "twice a year": "HALF_YEARLY", "halvårlig": "HALF_YEARLY", "halvårligt": "HALF_YEARLY",
    "hvert halve år": "HALF_YEARLY", "yearly": "YEARLY",
    "annual": "YEARLY", "annually": "YEARLY", "årlig": "YEARLY", "årligt": "YEARLY", "ad hoc": "AD_HOC",
    "when needed": "AD_HOC", "efter behov": "AD_HOC", "ved behov": "AD_HOC"}
YES_NO = {"yes": True, "y": True, "true": True, "x": True, "ja": True, "automated": True, "automatic": True,
          "automatisk": True, "no": False, "n": False, "false": False, "nej": False, "manual": False, "manuel": False}
WORDS: Dict[str, Dict[str, Any]] = {"kind": KINDS, "frequency": FREQUENCIES, "automated": YES_NO}
# the fields an import can change on a control that is here, beside what it does and its objective
CHANGEABLE = ("title", "kind", "frequency", "automated", "owner", "framework_refs", "notes")


def _row(number: int, got: Dict[str, Any]) -> Row:
    row = Row(number)
    for f, what in (("key", "number"), ("references", "reference")):
        if f in got:
            text = code_of(row, what, got[f])
            if text:
                row.values[f] = " ".join(text.split()) if f == "key" else _parts(text)
    for f in ("title", "description", "objective", "owner", "notes"):
        if f in got:
            value = text_of(got[f])
            row.values[f] = " ".join(value.split()) if f in ("title", "owner") else value
    for f, words in WORDS.items():
        if f in got:
            sheets.words(row, f, words, got[f])
    if "key" not in row.values and not row.problems:
        row.problems.append("it has no number")
    sheets.limit(row, LIMITS)
    return row


def _settle(found: Dict[str, int], by_hand: Dict[str, str]) -> None:
    if "description" not in found and "title" in found and "description" not in by_hand:
        found["description"] = found.pop("title")          # one column of words: it is what the control does


KIND = sheets.Kind(FIELDS, HEADERS, lambda found: "key" in found and "description" in found, _row,
                   "No sheet has a header row with the control's number and what it does. Name the columns by hand.",
                   _settle)


def read(content: bytes, filename: str = "", sheet: Optional[str] = None,
         columns: Optional[Dict[str, str]] = None) -> Sheet:
    return sheets.read(KIND, content, filename, sheet, columns)


def _parts(text: str) -> List[str]:
    """The references in one cell, on lines of their own or with a comma or semicolon between."""
    return list(dict.fromkeys(x for x in (" ".join(p.split()) for p in re.split(r"[\n;,]", text)) if x))


def _framework(text: Optional[str]) -> Optional[Dict[str, str]]:
    """"ISO/IEC 27001:2022": which framework a reference without one is to."""
    if not (text or "").strip():
        return None
    name, _, version = str(text).rpartition(":")
    if not name.strip() or not version.strip():
        raise ValidationError("Write the framework with its version, e.g. ISO/IEC 27001:2022.")
    return {"framework": name.strip(), "version": version.strip()}


def _references(item: Item, parts: List[str], framework: Optional[Dict[str, str]]) -> List[Dict[str, str]]:
    out = []
    for part in parts:
        rest, _, ref = part.rpartition(":")
        name, _, version = rest.rpartition(":")
        if name.strip() and version.strip() and ref.strip():
            out.append({"framework": name.strip(), "version": version.strip(), "ref": ref.strip()})
        elif framework and ":" not in part:
            out.append({**framework, "ref": part})
        else:
            item.problems.append(f"the reference {part!r} does not say which framework and version it is to: give "
                                 "the framework")
    return out


# -- what it would do ----------------------------------------------------------------------------------------

def plan(am: AssuranceMesh, sheet: Sheet, *, framework: Optional[str] = None) -> List[Item]:
    """What each row would become, in the sheet's order. Nothing is written. `framework` is what a reference such as
    A.8.13 is to when it does not say, e.g. "ISO/IEC 27001:2022"."""
    with am.read() as s:
        return _plan(s, sheet, framework)


def _plan(s: Session, sheet: Sheet, framework: Optional[str]) -> List[Item]:
    given = _framework(framework)
    here = {c.key: c for c in s.scalars(select(Control))}
    latest: Dict[str, ControlVersion] = {}
    for v in s.scalars(select(ControlVersion).order_by(ControlVersion.number)):
        latest[v.control_id] = v
    capitals = {k.casefold(): k for k in here}
    numbers: Dict[str, List[int]] = {}
    for row in sheet.rows:
        if row.values.get("key") and row.values.get("description"):
            numbers.setdefault(row.values["key"].casefold(), []).append(row.number)
    return [_item(row, here, latest, capitals, numbers, given) for row in sheet.rows]


def _item(row: Row, here: Dict[str, Control], latest: Dict[str, ControlVersion], capitals: Dict[str, str],
          numbers: Dict[str, List[int]], framework: Optional[Dict[str, str]]) -> Item:
    v = dict(row.values)
    item = Item(row.number, "error", v.get("key") or "", v.get("title") or "", problems=list(row.problems),
                warnings=list(row.warnings))
    if not v.get("description"):
        item.action = "skip"               # a heading in the sheet, or an empty line with a number
        item.problems = ["it does not say what the control does"]
        return item
    if "references" in v:
        v["framework_refs"] = _references(item, v.pop("references"), framework)
    same = numbers.get(item.key.casefold(), [])
    if len(same) > 1:
        item.problems.append(f"the number is used in rows {', '.join(map(str, same))}")
    if not v.get("title"):
        item.title = title_from(v["description"])
    item.fields = v
    found = here.get(item.key)
    if found is None:
        near = capitals.get(item.key.casefold())
        if near and item.key:
            item.problems.append(f"there is a control {near!r}, which differs only in capitals")
        v.setdefault("title", item.title)
        item.action = "create"
    else:
        item.title = v.get("title") or found.title
        item.changes = _changes(found, latest[found.id], v)
        item.action = "change" if item.changes else "same"
    if item.problems:
        item.action = "error"
    return item


def _changes(found: Control, version: ControlVersion, v: Dict[str, Any]) -> Dict[str, Tuple[Any, Any]]:
    """What differs from the control that is here. A cell that is empty in the sheet changes nothing."""
    out: Dict[str, Tuple[Any, Any]] = {}
    for f in ("description", "objective"):
        old = getattr(version, f)
        if v.get(f) and " ".join((old or "").split()) != " ".join(v[f].split()):
            out[f] = (old, v[f])
    for f in CHANGEABLE:
        if f in v and v[f] != getattr(found, f):
            out[f] = (getattr(found, f), v[f])
    return out


# -- storing ------------------------------------------------------------------------------------------------

def apply(am: AssuranceMesh, sheet: Sheet, *, framework: Optional[str] = None, update: bool = False,
          reason: Optional[str] = None, skip_errors: bool = False) -> Dict[str, Any]:
    """
    Stores the plan in one transaction, made again on what is here now. Controls that are here are only changed with
    `update` and a reason: a new description is a new version, and what was concluded on the earlier one is shown as
    concluded on an earlier version. Rows that cannot be used stop the import unless they are to be left out.
    """
    reason = (reason or "").strip() or None
    if update and not reason:
        raise ValidationError("Say why the controls change: the reason is kept with each new version.")
    where = f"{sheet.filename or 'a workbook'}, sheet {sheet.name}"
    with am.write(f"{reason or 'Imported'} ({where})") as s:
        items = _plan(s, sheet, framework)
        sheets.refuse_errors(items, skip_errors)
        made = [i for i in items if i.action == "create"]
        for i in made:
            v = i.fields
            am._add_control(s, i.key, v["title"], v["description"], v.get("objective"),
                            {f: v[f] for f in CHANGEABLE if f in v and f != "title"})
        changed = [i for i in items if i.action == "change"] if update else []
        for i in changed:
            c = am._control(s, i.key)
            am._apply(c, {f: new for f, (_, new) in i.changes.items() if f in CHANGEABLE}, am.CONTROL_FIELDS)
            am._check_control(c)
            if _described(i):
                last = am._current_version(s, c.id)
                am._version(s, c, last.number + 1, i.fields["description"], i.fields.get("objective") or last.objective,
                            f"{reason} ({where})")
        result = {"created": len(made), "changed": len(changed),
                  "new_versions": sum(1 for i in changed if _described(i)),
                  "not_changed": 0 if update else sum(1 for i in items if i.action == "change"),
                  "same": sum(1 for i in items if i.action == "same"),
                  "left_out": sum(1 for i in items if i.action in ("skip", "error"))}
        audit_sql.append(s, models.AUDIT_LOG, "IMPORT", "controls", None, {
            "file": sheet.filename, "sha256": sheet.sha256, "sheet": sheet.name, **result})
    return result


def _described(item: Item) -> bool:
    return "description" in item.changes or "objective" in item.changes
