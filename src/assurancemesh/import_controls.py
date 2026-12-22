"""
Controls from an Excel workbook: a row per control, with its number and what it does.

`read` finds the header row and the columns (English and Danish headers are recognised, and any column can be
named by hand). `plan` says what each row would become, without writing anything: a new control, a change of one
that is here, the same as it is, a row that is left out, or one that cannot be used, with every reason. `apply`
stores it in one transaction.

What the sheet does not say clearly is not guessed. Nothing is concluded about a control: a column that says that
one is implemented or effective is not read, and is named with the other columns that were not.
"""

import datetime as dt
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from coremesh import sql as audit_sql
from coremesh.errors import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models, xlsx
from .models import Control, ControlVersion
from .service import AssuranceMesh

MAX_BYTES = 20_000_000
MAX_ROWS = 10_000
MAX_HEADER_ROW = 30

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
    "quarterly": "QUARTERLY", "kvartalsvis": "QUARTERLY", "kvartalsvist": "QUARTERLY", "yearly": "YEARLY",
    "annual": "YEARLY", "annually": "YEARLY", "årlig": "YEARLY", "årligt": "YEARLY", "ad hoc": "AD_HOC",
    "when needed": "AD_HOC", "efter behov": "AD_HOC", "ved behov": "AD_HOC"}
YES_NO = {"yes": True, "y": True, "true": True, "x": True, "ja": True, "automated": True, "automatic": True,
          "automatisk": True, "no": False, "n": False, "false": False, "nej": False, "manual": False, "manuel": False}
WORDS: Dict[str, Dict[str, Any]] = {"kind": KINDS, "frequency": FREQUENCIES, "automated": YES_NO}
# the fields an import can change on a control that is here, beside what it does and its objective
CHANGEABLE = ("title", "kind", "frequency", "automated", "owner", "framework_refs", "notes")


def _key(text: Any) -> str:
    return re.sub(r"[^a-z0-9æøå]+", " ", str(text if text is not None else "").lower()).strip()


@dataclass
class Row:
    number: int                                       # in the sheet, as Excel shows it
    values: Dict[str, Any] = field(default_factory=dict)
    problems: List[str] = field(default_factory=list)       # why it cannot be used
    warnings: List[str] = field(default_factory=list)       # what a person should look at


@dataclass
class Sheet:
    filename: str
    sha256: str
    name: str
    header_row: int
    columns: Dict[str, str]                           # field -> the header it was read from
    unused: List[str]                                 # the headers nothing was read from
    rows: List[Row]


@dataclass
class Item:
    """What one row would become. action: create | change | same | skip | error."""
    row: int
    action: str
    key: str = ""
    title: str = ""
    fields: Dict[str, Any] = field(default_factory=dict)
    changes: Dict[str, Tuple[Any, Any]] = field(default_factory=dict)      # field -> (here, in the sheet)
    problems: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


# -- reading ------------------------------------------------------------------------------------------------

def _open(content: bytes) -> Any:
    if len(content) > MAX_BYTES:
        raise ValidationError(f"The workbook is larger than {MAX_BYTES // 1_000_000} MB.")
    return xlsx.open_workbook(content)


def read(content: bytes, filename: str = "", sheet: Optional[str] = None,
         columns: Optional[Dict[str, str]] = None) -> Sheet:
    """The named sheet, or the one with the most controls. `columns` names the header of a field by hand; an empty
    header leaves the field out."""
    columns = dict(columns or {})
    unknown = set(columns) - set(FIELDS)
    if unknown:
        raise ValidationError(f"Unknown column fields: {', '.join(sorted(unknown))}. Use {', '.join(FIELDS)}.")
    try:
        book = _open(content)
        names = [w.title for w in book.worksheets]
        if sheet and sheet not in names:
            raise ValidationError(f"There is no sheet called {sheet!r}; the workbook has {', '.join(names)}.")
        found = [s for n in ([sheet] if sheet else names) if (s := _read_sheet(book[n], columns)) is not None]
    except ValidationError:
        raise
    except ValueError as e:
        raise ValidationError(f"The workbook could not be used: {e}") from e
    if not found:
        raise ValidationError("No sheet has a header row with the control's number and what it does. Name the "
                              "columns by hand.")
    best = max(found, key=lambda s: len(s.rows))
    best.filename = PurePath(filename.replace("\\", "/")).name[:200]
    best.sha256 = hashlib.sha256(content).hexdigest()
    return best


def headers(content: bytes) -> Dict[str, List[str]]:
    """Each sheet with what may be its headers, for a person to choose from: the fullest of its first rows."""
    try:
        out = {}
        for sheet in _open(content).worksheets:
            best: List[str] = []
            for _, cells in zip(range(MAX_HEADER_ROW), xlsx.rows(sheet), strict=False):
                labels = list(dict.fromkeys(" ".join(str(c).split()) for c in cells if _filled(c)))
                if len(labels) > len(best):
                    best = labels
            out[sheet.title] = best
        return out
    except ValidationError:
        raise
    except ValueError as e:
        raise ValidationError(f"The workbook could not be used: {e}") from e


def _find_columns(header: Sequence[Any], by_hand: Dict[str, str]) -> Dict[str, int]:
    index: Dict[str, int] = {}
    for i, h in enumerate(header):
        k = _key(h)
        if k:
            index.setdefault(k, i)
    found: Dict[str, int] = {}
    for f in by_hand:                                      # what was named by hand is taken first
        if _key(by_hand[f]) in index:
            found[f] = index[_key(by_hand[f])]
    for f in FIELDS:
        if f not in by_hand:
            at = next((index[_key(h)] for h in HEADERS[f] if _key(h) in index
                       and index[_key(h)] not in found.values()), None)
            if at is not None:
                found[f] = at
    if "description" not in found and "title" in found and "description" not in by_hand:
        found["description"] = found.pop("title")          # one column of words: it is what the control does
    return found


def _read_sheet(sheet: Any, by_hand: Dict[str, str]) -> Optional[Sheet]:
    rows = xlsx.rows(sheet)
    for number, header in enumerate(rows, start=1):
        if number > MAX_HEADER_ROW:
            return None
        cols = _find_columns(header, by_hand)
        if "key" in cols and "description" in cols:
            missing = [f"{f}={h!r}" for f, h in by_hand.items() if h.strip() and f not in cols]
            if missing:
                raise ValidationError(f"The sheet {sheet.title!r} has no column for {', '.join(missing)}.")
            labels = [" ".join(str(h).split()) if h is not None else "" for h in header]
            return Sheet("", "", sheet.title, number, {f: labels[i] for f, i in cols.items()},
                         [h for i, h in enumerate(labels) if h and i not in cols.values()],
                         list(_read_rows(rows, number, cols)))
    return None


def _read_rows(rows: Iterator[Tuple[Any, ...]], header_row: int, cols: Dict[str, int]) -> Iterator[Row]:
    for number, cells in enumerate(rows, start=header_row + 1):
        got = {f: cells[i] for f, i in cols.items() if i < len(cells) and _filled(cells[i])}
        if not got:
            continue
        if number - header_row > MAX_ROWS:
            raise ValidationError(f"The sheet has more than {MAX_ROWS:,} rows. Import it in parts.")
        yield _row(number, got)


def _filled(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def _row(number: int, got: Dict[str, Any]) -> Row:
    row = Row(number)
    for f, what in (("key", "number"), ("references", "reference")):
        if f in got:
            text = _code(row, what, got[f])
            if text:
                row.values[f] = " ".join(text.split()) if f == "key" else _parts(text)
    for f in ("title", "description", "objective", "owner", "notes"):
        if f in got:
            value = _text(got[f])
            row.values[f] = " ".join(value.split()) if f in ("title", "owner") else value
    for f, words in WORDS.items():
        if f in got:
            known = words.get(_key(got[f]))
            if known is not None:
                row.values[f] = known
            else:
                row.warnings.append(f"the {f} {_text(got[f])!r} is not known and is left out")
    if "key" not in row.values and not row.problems:
        row.problems.append("it has no number")
    for f, limit in LIMITS.items():
        if len(row.values.get(f) or "") > limit:
            row.problems.append(f"the {f} is longer than {limit:,} characters")
    return row


def _text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, dt.datetime) and value.time() == dt.time():
        value = value.date()
    return "\n".join(line.rstrip() for line in str(value).strip().splitlines())


def _code(row: Row, what: str, value: Any) -> str:
    """A number or a reference as text, or "" when Excel has made it something else."""
    if isinstance(value, (dt.date, dt.time)):
        row.problems.append(f"Excel has made the {what} a date ({_text(value)}): format the column as text and "
                            "write it again")
        return ""
    if isinstance(value, float) and not value.is_integer():
        row.warnings.append(f"the {what} {value} is a number in Excel, which drops a last 0: 4.10 reads as 4.1. "
                            "Format the column as text")
    return _text(value)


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
        item.title = _title_from(v["description"])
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


def _title_from(text: str, longest: int = 100) -> str:
    """The first sentence or line, when the sheet has no title: cut between two words if it is long."""
    first = re.split(r"(?<=[.;:!?])\s", text.splitlines()[0], maxsplit=1)[0].strip().rstrip(".:;") or text[:longest]
    if len(first) <= longest:
        return first
    return first[:longest].rsplit(" ", 1)[0].rstrip(" ,;:") + " …"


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
        errors = [i for i in items if i.action == "error"]
        if errors and not skip_errors:
            raise ValidationError(f"{len(errors)} rows cannot be used, and nothing was written. The first is row "
                                  f"{errors[0].row}: {'; '.join(errors[0].problems)}.")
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
