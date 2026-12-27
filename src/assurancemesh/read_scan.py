"""
Reading a vulnerability scan: a CSV or Excel export from Qualys, Nessus, OpenVAS, Defender or anything else that has a
host, a vulnerability and a severity in each row.

Nothing is guessed that could make a scan look better than it is. A row whose severity or date cannot be read stops the
import, and 03/04/2026 is read only when another date in the file, or a person, says which comes first.
"""

import csv
import datetime as dt
import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

from coremesh.errors import ValidationError

from . import models, sheets, xlsx
from .sheets import SEVERITIES, filled, plain, text_of

MAX_BYTES = 20_000_000
MAX_ROWS = 200_000
MAX_COLUMNS = 300
MAX_HEADER_ROW = 60                       # Qualys puts a report header above the column names
FIELDS = ("host", "ip", "code", "title", "severity", "cve", "first_found", "last_found", "status")
HEADERS: Dict[str, Tuple[str, ...]] = {
    "host": ("dns", "host", "hostname", "host name", "fqdn", "netbios", "asset", "asset name", "device name",
             "devicename", "computer name", "ip", "ip address", "host ip", "maskine", "server", "vært", "enhed"),
    "ip": ("ip", "ip address", "host ip", "ip adresse"),
    "code": ("qid", "plugin id", "plugin", "nvt oid", "oid", "vulnerability id", "vuln id", "check id"),
    "title": ("title", "vulnerability", "vulnerability name", "plugin name", "name", "nvt name", "summary",
              "vulnerability title", "sårbarhed", "titel", "navn"),
    "severity": ("severity", "risk", "severity level", "risk rating", "risk factor", "cvss severity",
                 "vulnerability severity level", "vulnerabilityseveritylevel", "threat", "cvss", "cvss base score",
                 "cvss3 base score", "alvorlighed", "alvor"),
    "cve": ("cve id", "cveid", "cve", "cves", "cve ids"),
    "first_found": ("first detected", "first found", "first seen", "first discovered", "firstseentimestamp",
                    "discovered", "found", "først fundet", "fundet"),
    "last_found": ("last detected", "last found", "last seen", "last scanned", "lastseentimestamp", "timestamp",
                   "sidst fundet", "sidst set"),
    "status": ("vuln status", "status", "state", "vulnerability state"),
}
FIXED = {"fixed", "closed", "resolved", "remediated", "mitigated", "lukket", "rettet", "udbedret", "løst"}
INFO = {"info", "informational", "information", "none", "log", "debug", "ingen"}
QUALYS = {5: "CRITICAL", 4: "HIGH", 3: "MEDIUM", 2: "LOW", 1: "INFO", 0: "INFO"}
DATE_ORDERS = ("DMY", "MDY")


@dataclass
class Found:
    """One vulnerability on one host, as the file says it."""
    host: str
    code: str
    title: str
    severity: str
    cve: str = ""
    first_found: Optional[dt.date] = None
    fixed: bool = False

    @property
    def key(self) -> str:
        """The same vulnerability on the same host has the same key in the next scan."""
        what = self.code or f"{self.cve} {self.title}"
        return hashlib.sha256(f"{self.host}\n{what}".casefold().encode()).hexdigest()


@dataclass
class ScanFile:
    filename: str
    sha256: str
    columns: Dict[str, str]                               # field -> the header it was read from
    found: Dict[str, Found]                               # by key; without those that are only information
    hosts: Set[str]                                       # every host in the file, in small letters
    rows: int
    informational: int = 0
    left_out: int = 0                                     # rows without a host or a vulnerability: footers
    scale: str = "WORDS"                                  # WORDS | QUALYS | CVSS: how the severities are read
    last_found: Optional[dt.date] = None


def read(content: bytes, filename: str = "", date_order: Optional[str] = None) -> ScanFile:
    """The scan in a CSV or Excel file. `date_order`, DMY or MDY, says how 03/04/2026 is read."""
    if len(content) > MAX_BYTES:
        raise ValidationError(f"The file is larger than {MAX_BYTES // 1_000_000} MB.")
    try:
        table = _workbook(content) if content[:2] == b"PK" else _csv(content)
        return _scan(table, PurePath(filename.replace("\\", "/")).name[:200], hashlib.sha256(content).hexdigest(),
                     date_order)
    except ValidationError:
        raise
    except (ValueError, csv.Error) as e:
        raise ValidationError(f"The file could not be used: {e}") from e


def from_records(records: Sequence[Dict[str, Any]], date_order: Optional[str] = None) -> ScanFile:
    """The same from a program that sends it: a list of {host, title, severity, code, cve, first_found, status}."""
    if not isinstance(records, (list, tuple)) or not all(isinstance(r, dict) for r in records):
        raise ValidationError("The vulnerabilities are a list with an object for each.")
    unknown = sorted({str(k) for r in records for k in r} - set(FIELDS))
    if unknown:
        raise ValidationError(f"Unknown fields: {', '.join(unknown)}. Use {', '.join(FIELDS)}.")
    names = [f.replace("_", " ") for f in FIELDS]
    body = repr([[str(r.get(f)) for f in FIELDS] for r in records]).encode()
    rows = [["DNS", *names[1:]], *([r.get(f) for f in FIELDS] for r in records)]
    return _scan(iter(rows), "", hashlib.sha256(body).hexdigest(), date_order, list(FIELDS))


# -- the table -------------------------------------------------------------------------------------------------

def _workbook(content: bytes) -> Iterator[Sequence[Any]]:
    return iter(xlsx.rows(xlsx.open_workbook(content).worksheets[0]))


def _csv(content: bytes) -> Iterator[Sequence[Any]]:
    if content[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = content.decode("utf-16")
    else:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")            # older Windows exports
    if "\0" in text:
        raise ValidationError("The file is neither a CSV file nor an Excel workbook.")
    sample = "\n".join(text[:65_536].splitlines()[:MAX_HEADER_ROW])

    def widest(mark: str) -> int:
        return max((len(r) for r in csv.reader(io.StringIO(sample), delimiter=mark)), default=0)
    return iter(csv.reader(io.StringIO(text, newline=""), delimiter=max(",;\t|", key=widest)))


def _has_what_it_needs(found: Dict[str, int]) -> bool:
    return {"host", "severity"} <= set(found) and bool({"title", "cve"} & set(found))


_COLUMNS = sheets.Kind(FIELDS, HEADERS, _has_what_it_needs, lambda number, got: sheets.Row(number), "")


def _scan(rows: Iterator[Sequence[Any]], filename: str, sha256: str, date_order: Optional[str],
          fields: Optional[List[str]] = None) -> ScanFile:
    if date_order is not None and date_order not in DATE_ORDERS:
        raise ValidationError(f"The date order is one of {', '.join(DATE_ORDERS)}.")
    header: Sequence[Any] = ()
    cols: Dict[str, int] = {}
    number = 0
    for number, header in enumerate(rows, start=1):
        cols = {f: i for i, f in enumerate(fields)} if fields else sheets._find_columns(_COLUMNS, header, {})
        if _has_what_it_needs(cols):
            break
        if number >= MAX_HEADER_ROW:
            cols = {}
            break
    if not _has_what_it_needs(cols):
        raise ValidationError("No row has the column names that are needed: the host, the vulnerability and its "
                              "severity, e.g. Host, Title and Severity.")
    body: List[Tuple[int, Dict[str, Any]]] = []
    for n, cells in enumerate(rows, start=number + 1):
        if n - number > MAX_ROWS:
            raise ValidationError(f"The file has more than {MAX_ROWS:,} rows.")
        if len(cells) > MAX_COLUMNS:
            raise ValidationError(f"The file has more than {MAX_COLUMNS} columns.")
        got = {f: cells[i] for f, i in cols.items() if i < len(cells) and filled(cells[i])}
        if got:
            body.append((n, got))
    out = ScanFile(filename, sha256, {f: " ".join(str(header[i]).split()) for f, i in cols.items()}, {}, set(),
                   len(body))
    out.scale = _scale((g["severity"] for _, g in body if "severity" in g), out.columns["severity"])
    order = date_order or _date_order(g[f] for _, g in body for f in ("first_found", "last_found") if f in g)
    problems: List[Tuple[int, str]] = []

    for n, got in body:
        host = " ".join(text_of(got.get("host") or got.get("ip") or "").split())
        cve = " ".join(text_of(got.get("cve", "")).split())
        title = " ".join(text_of(got.get("title") or cve).split())
        if not host or not title:
            out.left_out += 1
            continue
        try:
            severity = _severity(got.get("severity"), out.scale)
            first = _day(got.get("first_found"), order)
            last = _day(got.get("last_found"), order)
        except ValueError as e:
            problems.append((n, str(e)))
            continue
        out.hosts.add(host.casefold()[:255])
        if last and (out.last_found is None or last > out.last_found):
            out.last_found = last
        if severity == "INFO":
            out.informational += 1
            continue
        one = Found(host[:255], text_of(got.get("code", ""))[:100], title[:500], severity, cve[:500], first,
                    plain(got.get("status")) in FIXED)
        _merge(out.found, one)
    if problems:
        raise ValidationError(f"{len(problems)} rows cannot be read, and nothing was stored. The first is row "
                              f"{problems[0][0]}: {problems[0][1]}.")
    return out


def _merge(found: Dict[str, Found], one: Found) -> None:
    """The same vulnerability on several ports is one: the worst severity, the first date, and open if one is."""
    was = found.get(one.key)
    if was is None:
        found[one.key] = one
        return
    if was.fixed != one.fixed:                              # what was fixed on one port says nothing of the open one
        if was.fixed:
            found[one.key] = one
        return
    was.severity = max(was.severity, one.severity, key=models.SEVERITY.index)
    was.first_found = min((d for d in (was.first_found, one.first_found) if d), default=None)


# -- what a cell says ------------------------------------------------------------------------------------------

def _number(value: Any) -> Optional[float]:
    try:
        return float(str(value).strip().replace(",", "."))
    except ValueError:
        return None


def _scale(values: Iterable[Any], header: str) -> str:
    """Whether numbers are CVSS scores, 0-10, or Qualys levels, 1-5: the header says so, or one of them has decimals or
    is above 5. Then 5 is a score too."""
    numbers = [(n, str(v)) for v in values if (n := _number(v)) is not None]
    if not numbers:
        return "WORDS"
    if "cvss" in header.casefold() or any(n > 5 or (n % 1) for n, _ in numbers):
        return "CVSS"
    return "QUALYS"


def _severity(value: Any, scale: str) -> str:
    if value is None:
        raise ValueError("it has no severity")
    word = plain(value)
    if word in INFO:
        return "INFO"
    if word in SEVERITIES:
        return SEVERITIES[word]
    n = _number(value)
    if n is None or not 0 <= n <= 10:
        raise ValueError(f"the severity {text_of(value)!r} is not known")
    if scale == "QUALYS":
        return QUALYS[int(n)]
    return "CRITICAL" if n >= 9 else "HIGH" if n >= 7 else "MEDIUM" if n >= 4 else "LOW" if n > 0 else "INFO"


_SLASHED = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)")


def _date_order(values: Iterable[Any]) -> Optional[str]:
    """What the dates with slashes themselves show, or None when they do not."""
    seen = set()
    for v in values:
        m = _SLASHED.match(str(v).strip()) if isinstance(v, str) else None
        if m and int(m[1]) > 12:
            seen.add("DMY")
        elif m and int(m[2]) > 12:
            seen.add("MDY")
    return seen.pop() if len(seen) == 1 else None


def _day(value: Any, order: Optional[str]) -> Optional[dt.date]:
    if isinstance(value, dt.datetime):
        return value.date()
    if value is None or isinstance(value, dt.date):
        return value
    text = str(value).strip()
    if text.casefold() in ("-", "n/a", "never"):
        return None
    try:
        if m := re.match(r"(\d{4})-(\d\d)-(\d\d)(?!\d)", text):
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.match(r"(\d{1,2})([.-])(\d{1,2})\2(\d{4})(?!\d)", text):
            return dt.date(int(m[4]), int(m[3]), int(m[1]))
        if m := _SLASHED.match(text):
            a, b, year = int(m[1]), int(m[2]), int(m[3])
            if order is None and a != b:
                raise ValueError(f"the date {text!r} can be read in two ways: say whether the day or the month is "
                                 "first")
            return dt.date(year + 2000 if year < 100 else year, *((a, b) if order == "MDY" else (b, a)))
    except ValueError as e:
        if "two ways" in str(e):
            raise
    raise ValueError(f"the date {text!r} is not known")
