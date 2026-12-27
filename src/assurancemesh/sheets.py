"""
Reading a list from an Excel workbook: finding its header row and columns, and what a cell says. What the rows mean
is up to the kind of list: import_controls and import_findings.
"""

import datetime as dt
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from coremesh.errors import ValidationError

from . import xlsx

MAX_BYTES = 20_000_000
MAX_ROWS = 10_000
MAX_HEADER_ROW = 30
SEVERITIES = {
    "critical": "CRITICAL", "urgent": "CRITICAL", "kritisk": "CRITICAL", "high": "HIGH", "serious": "HIGH",
    "important": "HIGH", "høj": "HIGH", "alvorlig": "HIGH", "medium": "MEDIUM", "moderate": "MEDIUM",
    "middel": "MEDIUM", "mellem": "MEDIUM", "low": "LOW", "minor": "LOW", "lav": "LOW", "mindre": "LOW"}


@dataclass
class Row:
    number: int                                       # in the sheet, as Excel shows it
    values: Dict[str, Any] = field(default_factory=dict)
    problems: List[str] = field(default_factory=list)       # why it cannot be used
    warnings: List[str] = field(default_factory=list)       # what a person should look at
    grey: bool = False                                # most of its cells have a grey background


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


@dataclass(frozen=True)
class Kind:
    """A kind of list: the fields it can have and the headers they are recognised by."""
    fields: Tuple[str, ...]
    headers: Dict[str, Tuple[str, ...]]               # compared without case, spaces and punctuation; first match wins
    found: Callable[[Dict[str, int]], bool]           # whether these columns make it the header row
    row: Callable[[int, Dict[str, Any]], Row]         # what a row's filled cells say
    missing: str                                      # said when no sheet has such a header row
    settle: Callable[[Dict[str, int], Dict[str, str]], None] = lambda found, by_hand: None
    endings: Dict[str, Tuple[str, ...]] = field(default_factory=dict)     # headers known by their last word
    colours: bool = False                             # whether a grey row means something


def _open(content: bytes) -> Any:
    if len(content) > MAX_BYTES:
        raise ValidationError(f"The workbook is larger than {MAX_BYTES // 1_000_000} MB.")
    return xlsx.open_workbook(content)


def read(kind: Kind, content: bytes, filename: str = "", sheet: Optional[str] = None,
         columns: Optional[Dict[str, str]] = None) -> Sheet:
    """The named sheet, or the one with the most rows of this kind. `columns` names the header of a field by hand; an
    empty header leaves the field out."""
    columns = dict(columns or {})
    unknown = set(columns) - set(kind.fields)
    if unknown:
        raise ValidationError(f"Unknown column fields: {', '.join(sorted(unknown))}. Use {', '.join(kind.fields)}.")
    try:
        book = _open(content)
        names = [w.title for w in book.worksheets]
        if sheet and sheet not in names:
            raise ValidationError(f"There is no sheet called {sheet!r}; the workbook has {', '.join(names)}.")
        found = [s for n in ([sheet] if sheet else names) if (s := _read_sheet(kind, book[n], columns)) is not None]
    except ValidationError:
        raise
    except ValueError as e:
        raise ValidationError(f"The workbook could not be used: {e}") from e
    if not found:
        raise ValidationError(kind.missing)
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
                labels = list(dict.fromkeys(" ".join(str(c).split()) for c in cells if filled(c)))
                if len(labels) > len(best):
                    best = labels
            out[sheet.title] = best
        return out
    except ValidationError:
        raise
    except ValueError as e:
        raise ValidationError(f"The workbook could not be used: {e}") from e


def _find_columns(kind: Kind, header: Sequence[Any], by_hand: Dict[str, str]) -> Dict[str, int]:
    index: Dict[str, int] = {}
    for i, h in enumerate(header):
        k = plain(h)
        if k:
            index.setdefault(k, i)
    found: Dict[str, int] = {}
    for f in by_hand:                                      # what was named by hand is taken first
        if plain(by_hand[f]) in index:
            found[f] = index[plain(by_hand[f])]
    for f in kind.fields:
        if f not in by_hand:
            at = next((index[plain(h)] for h in kind.headers[f] if plain(h) in index
                       and index[plain(h)] not in found.values()), None)
            if at is not None:
                found[f] = at
    for f, words in kind.endings.items():
        if f not in by_hand and f not in found:
            at = next((i for h, i in index.items() if i not in found.values()
                       and any(h.endswith(" " + w) for w in words)), None)
            if at is not None:
                found[f] = at
    kind.settle(found, by_hand)
    return found


def _read_sheet(kind: Kind, sheet: Any, by_hand: Dict[str, str]) -> Optional[Sheet]:
    rows = xlsx.rows(sheet)
    for number, header in enumerate(rows, start=1):
        if number > MAX_HEADER_ROW:
            return None
        cols = _find_columns(kind, header, by_hand)
        if kind.found(cols):
            missing = [f"{f}={h!r}" for f, h in by_hand.items() if h.strip() and f not in cols]
            if missing:
                raise ValidationError(f"The sheet {sheet.title!r} has no column for {', '.join(missing)}.")
            labels = [" ".join(str(h).split()) if h is not None else "" for h in header]
            grey = xlsx.grey_rows(sheet) if kind.colours else []
            read_rows = list(_read_rows(kind, rows, number, cols))
            for row in read_rows:
                row.grey = row.number <= len(grey) and grey[row.number - 1]
            return Sheet("", "", sheet.title, number, {f: labels[i] for f, i in cols.items()},
                         [h for i, h in enumerate(labels) if h and i not in cols.values()], read_rows)
    return None


def _read_rows(kind: Kind, rows: Iterator[Tuple[Any, ...]], header_row: int, cols: Dict[str, int]) -> Iterator[Row]:
    for number, cells in enumerate(rows, start=header_row + 1):
        got = {f: cells[i] for f, i in cols.items() if i < len(cells) and filled(cells[i])}
        if not got:
            continue
        if number - header_row > MAX_ROWS:
            raise ValidationError(f"The sheet has more than {MAX_ROWS:,} rows. Import it in parts.")
        yield kind.row(number, got)


# -- what a cell says ----------------------------------------------------------------------------------------

def plain(value: Any) -> str:
    """Lower case, with one space for whatever is not a letter or a digit."""
    return re.sub(r"[^a-z0-9æøå]+", " ", str(value if value is not None else "").lower()).strip()


def filled(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def text_of(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, dt.datetime) and value.time() == dt.time():
        value = value.date()
    return "\n".join(line.rstrip() for line in str(value).strip().splitlines())


def code_of(row: Row, what: str, value: Any) -> str:
    """A number or a reference as text, or "" when Excel has made it something else."""
    if isinstance(value, (dt.date, dt.time)):
        row.problems.append(f"Excel has made the {what} a date ({text_of(value)}): format the column as text and "
                            "write it again")
        return ""
    if isinstance(value, float) and not value.is_integer():
        row.warnings.append(f"the {what} {value} is a number in Excel, which drops a last 0: 4.10 reads as 4.1. "
                            "Format the column as text")
    return text_of(value)


def day_of(value: Any) -> Optional[dt.date]:
    """A date cell, 2026-03-31, 31.3.2026 or 31-3-2026. 03/04/2026 could be either of two, and is None as anything
    else that is not a date."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = text_of(value)
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
            return dt.date.fromisoformat(text)
        m = re.fullmatch(r"(\d{1,2})([./-])(\d{1,2})\2(\d{4})", text)
        if m is None:
            return None
        day, month = int(m[1]), int(m[3])
        return None if m[2] == "/" and day <= 12 and month != day else dt.date(int(m[4]), month, day)
    except ValueError:
        return None


def words(row: Row, field_name: str, known: Dict[str, Any], value: Any) -> None:
    """A cell that must say one of the known words; another is left out and said."""
    found = known.get(plain(value))
    if found is not None:
        row.values[field_name] = found
    else:
        row.warnings.append(f"the {field_name} {text_of(value)!r} is not known and is left out")


def limit(row: Row, limits: Dict[str, int]) -> None:
    for f, longest in limits.items():
        if len(row.values.get(f) or "") > longest:
            row.problems.append(f"the {f} is longer than {longest:,} characters")


def title_from(text: str, longest: int = 100) -> str:
    """The first sentence or line, when the sheet has no title: cut between two words if it is long."""
    first = re.split(r"(?<=[.;:!?])\s", text.splitlines()[0], maxsplit=1)[0].strip().rstrip(".:;") or text[:longest]
    if len(first) <= longest:
        return first
    return first[:longest].rsplit(" ", 1)[0].rstrip(" ,;:") + " …"


def refuse_errors(items: Sequence[Item], skip_errors: bool) -> None:
    errors = [i for i in items if i.action == "error"]
    if errors and not skip_errors:
        raise ValidationError(f"{len(errors)} rows cannot be used, and nothing was written. The first is row "
                              f"{errors[0].row}: {'; '.join(errors[0].problems)}.")
