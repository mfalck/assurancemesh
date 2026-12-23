"""
Reading an assurance report (ISAE 3402, ISAE 3000, SOC 1, 2 or 3) from its PDF, on this computer: nothing is sent.

Every audit firm lays its reports out in its own way, so what is read is a draft for a person to correct. What is not
found is left empty with a note, never guessed, and `found` says the page a value is from and whether the reading is
sure. The wording that is known is English and Danish. import_report checks and stores a draft that has been reviewed.
"""

import datetime as dt
import hashlib
import io
import re
from pathlib import PurePath
from typing import Any, Callable, Dict, List, Optional, Tuple

from coremesh.errors import ValidationError

FORMAT = "assurancemesh-report-draft"
VERSION = 1
MAX_BYTES = 20_000_000
MAX_PAGES = 600
MAX_CONTROLS = 2_000
MAX_OWN_CONTROLS = 200

Progress = Callable[[int, int], None]                 # pages read, pages in all; may raise to stop

_MONTHS = {
    "january": 1, "januar": 1, "jan": 1, "february": 2, "februar": 2, "feb": 2, "march": 3, "marts": 3, "mar": 3,
    "april": 4, "apr": 4, "may": 5, "maj": 5, "june": 6, "juni": 6, "jun": 6, "july": 7, "juli": 7, "jul": 7,
    "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9, "october": 10, "oktober": 10, "oct": 10, "okt": 10,
    "november": 11, "nov": 11, "december": 12, "dec": 12}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = (rf"(?:\d{{1,2}}\.?\s+(?:{_MONTH})\.?\s+\d{{4}}|(?:{_MONTH})\.?\s+\d{{1,2}},?\s+\d{{4}}"
         r"|\d{4}-\d{2}-\d{2}|\d{1,2}[.-]\d{1,2}[.-]\d{4})")
_PERIOD = re.compile(rf"(?:period|perioden)\s+(?:of\s+)?(?:from\s+|fra\s+og\s+med\s+|fra\s+)?(?:den\s+)?({_DATE})\s*"
                     rf"(?:to|through|until|til\s+og\s+med|til|-|–)\s*(?:den\s+)?({_DATE})", re.I)
_STANDARDS = {"ISAE_3402": r"ISAE\s*3402", "ISAE_3000": r"ISAE\s*3000", "SOC_1": r"SOC\s*1\b", "SOC_2": r"SOC\s*2\b",
              "SOC_3": r"SOC\s*3\b"}
_TYPES = {"TYPE_1": r"type\s*(?:1|I)\b", "TYPE_2": r"type\s*(?:2|II)\b"}
# "unqualified opinion" must not be read as a qualified one, nor an exception in a control's test as one in the opinion
# a full stop before a small letter or a digit ("1. januar") does not end the sentence
_SENTENCE = r"(?:[^.]|\.(?=\s*(?-i:[a-zæøå0-9]))){0,300}?"
_EXCEPT = r"\b(?:except for|with the exception of|bortset fra|med undtagelse af)\b"
_OUR_OPINION = r"\b(?:in our opinion|vores opfattelse)\b"
_RESERVED = {
    "ADVERSE": r"adverse opinion|afkræftende konklusion",
    "DISCLAIMER": r"disclaimer of opinion|manglende konklusion",
    "QUALIFIED": r"(?<!un)(?<!un-)(?<!un- )qualified opinion|konklusion med forbehold|grundlag for forbehold|"
                 rf"{_OUR_OPINION}{_SENTENCE}{_EXCEPT}|{_EXCEPT}{_SENTENCE}{_OUR_OPINION}"}
_CLEAN = {"UNQUALIFIED": r"un(?:- ?)?qualified opinion|konklusion uden forbehold|in our opinion|"
                        r"efter vores opfattelse|det er vores opfattelse"}
# a report with an opinion also says this, of a section it does not cover: it only counts when there is no opinion
_NONE = {"DISCLAIMER": r"do(?:es)? not express an opinion|afstår fra at (?:give|udtrykke) en konklusion|"
                       r"udtrykker (?:derfor |således )?ingen konklusion"}
_CARVE_OUT = re.compile(r"carve[\s-]?out|carved out|partielle? metode", re.I)
# a firm is known by the company form or by what only auditors are called, not from a list of firms
_NAME = r"((?:[A-ZÆØÅ][\w&.'-]*)(?:[ ,]+(?:&|og|and|[A-ZÆØÅ][\w&.'-]*)){0,5}?)"
_AUDITOR = re.compile(rf"{_NAME},?\s+(?:(?:Statsautoriseret|Godkendt|Registreret)\s+Revisions\w*|LLP\b|"
                      r"Certified Public Accountants)")

_NO_EXCEPTION = re.compile(r"\bno (?:relevant |significant )?(?:exceptions?|deviations?)"
                           r"(?: (?:or|and) (?:exceptions?|deviations?))?(?: (?:were |was )?(?:noted|"
                           r"identified|found))?|ingen (?:væsentlige )?(?:afvigelser|afvigelse|bemærkninger)"
                           r"(?: (?:konstateret|noteret|fundet))?", re.I)
_BUT = re.compile(r"\bexcept\b|\bhowever\b|\bother than\b|\bbortset\b|\bundtagen\b|\bdog\b|\bmen\b|\bbut\b|"
                  r"\balthough\b|\bthough\b|\bud over\b|\bapart from\b|\bundtagelse\b|\bimidlertid\b|\bpå nær\b", re.I)
_COUNT = re.compile(r"(\d+)\s+(?:out of|of|ud af|af)\s+(?:the\s+|de\s+)?(\d+)", re.I)
_EXCEPTION = re.compile(r"exception|deviation|afvigelse|not operat|not effective|ikke fungeret|ikke effektiv", re.I)

_OWN = re.compile(r"complementary user[\s-]+entity controls|user[\s-]+entity controls|komplementerende kontroller|"
                  r"kontroller hos (?:brugervirksomhed|kunden)", re.I)
_CONTENTS = re.compile(r"(?:\.\s?){3,}|\s\d{1,3}\s*$")          # a line in the table of contents
_BULLET = re.compile(r"^\s*(?:[•·▪◦*–-]|\d{1,2}[.)]|[a-z][.)])\s+")


def date_in(text: str) -> Optional[dt.date]:
    """'1 January 2025', 'January 1, 2025', '1. januar 2025', '2025-01-01' or '01.01.2025' (day first)."""
    t = " ".join(text.split()).strip().rstrip(".,").lower()
    try:
        if m := re.fullmatch(rf"(\d{{1,2}})\.?\s+({_MONTH})\.?\s+(\d{{4}})", t):
            return dt.date(int(m[3]), _MONTHS[m[2]], int(m[1]))
        if m := re.fullmatch(rf"({_MONTH})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})", t):
            return dt.date(int(m[3]), _MONTHS[m[1]], int(m[2]))
        if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t):
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        if m := re.fullmatch(r"(\d{1,2})[.-](\d{1,2})[.-](\d{4})", t):
            return dt.date(int(m[3]), int(m[2]), int(m[1]))
    except ValueError:
        pass
    return None


def deviates(result: Optional[str]) -> Optional[bool]:
    """Whether a tested control's result says there was an exception; None when it does not say it clearly."""
    text = " ".join((result or "").split())
    clean = _NO_EXCEPTION.search(text)
    rest = _NO_EXCEPTION.sub("", text)
    counted = [int(m[1]) for m in _COUNT.finditer(rest)]
    if any(counted):
        return None if clean and not _BUT.search(rest) else True
    if clean:
        return None if _BUT.search(rest) or _EXCEPTION.search(rest) else False
    if counted:
        return False
    return True if _EXCEPTION.search(rest) else None


# -- the pages ----------------------------------------------------------------------------------------------

def _pages(content: bytes, progress: Optional[Progress]) -> List[Dict[str, Any]]:
    try:
        import pdfplumber
    except ImportError as e:
        raise ValidationError("Reading a PDF needs pdfplumber: pip install pdfplumber") from e
    if len(content) > MAX_BYTES:
        raise ValidationError(f"The PDF is larger than {MAX_BYTES // 1_000_000} MB.")
    if content.lstrip()[:5] != b"%PDF-":
        raise ValidationError("This is not a PDF file.")
    pages: List[Dict[str, Any]] = []
    try:
        pdf = pdfplumber.open(io.BytesIO(content))
        count = len(pdf.pages)
    except Exception as e:                    # encrypted, damaged ...
        raise ValidationError("The PDF cannot be read; it may be damaged or need a password "
                              f"({type(e).__name__}).") from e
    with pdf:
        if count > MAX_PAGES:
            raise ValidationError(f"The PDF has more than {MAX_PAGES} pages.")
        for number in range(1, count + 1):
            if progress:
                progress(number - 1, count)
            try:
                page = pdf.pages[number - 1]
                lines = [(ln["top"], ln["text"]) for ln in page.extract_text_lines()]
                tables = [(t.bbox[1], t.extract()) for t in page.find_tables()]
                page.close()                  # a long report would otherwise be in memory as a whole
            except Exception as e:
                raise ValidationError(f"Page {number} of the PDF cannot be read ({type(e).__name__}).") from e
            pages.append({"page": number, "lines": [t for _, t in lines], "tables": [rows for _, rows in tables],
                          "text": " ".join(t for _, t in lines)})
    if not any(p["lines"] for p in pages):
        raise ValidationError("The PDF has no text: it is probably scanned. Run it through text recognition first.")
    return pages


def _most(pages: List[Dict[str, Any]], patterns: Dict[str, str]) -> Tuple[Optional[str], Optional[int], bool]:
    """What is said most often, the first page it is on, and whether nothing else is said."""
    counts: Dict[str, int] = {}
    first: Dict[str, int] = {}
    for p in pages:
        for key, pattern in patterns.items():
            n = len(re.findall(pattern, p["text"], re.I))
            if n:
                counts[key] = counts.get(key, 0) + n
                first.setdefault(key, p["page"])
    if not counts:
        return None, None, False
    best = max(counts, key=lambda k: counts[k])
    return best, first[best], len(counts) == 1


def _first(pages: List[Dict[str, Any]], pattern: "re.Pattern[str]") -> Tuple[Optional["re.Match[str]"], Optional[int]]:
    return next(((m, p["page"]) for p in pages if (m := pattern.search(p["text"]))), (None, None))


# -- the tested controls ------------------------------------------------------------------------------------

_NUMBER = r"(?:no|nr|id|ref|number|nummer|reference)\.?"


def _columns(header: List[str]) -> Dict[str, int]:
    """Which column of a table of tested controls holds what; empty when it is not such a table."""
    cols: Dict[str, int] = {}
    for i, name in enumerate(header):
        what = ("result" if "result" in name else                           # also Danish "resultat"
                "response" if "management" in name or "ledelse" in name else
                "test" if "test" in name or "revisor" in name else
                "reference" if re.fullmatch(rf"#|(?:(?:control|kontrol)\s*)?{_NUMBER}", name) else
                "control" if "control" in name or "kontrol" in name else None)
        if what:
            cols.setdefault(what, i)
    return cols if "result" in cols and ("control" in cols or "test" in cols) else {}


def _cell(value: Any) -> Optional[str]:
    return " ".join(str(value or "").split()) or None


def _tested(pages: List[Dict[str, Any]], notes: List[str]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    cols: Dict[str, int] = {}
    width = 0
    for p in pages:
        for table in p["tables"]:
            rows = [[_cell(c) for c in r] for r in table if r]
            start = 0
            for i, r in enumerate(rows[:3]):
                if found := _columns([(c or "").lower() for c in r]):
                    cols, width, start = found, len(r), i + 1
                    break
            else:
                if not cols or not rows or len(rows[0]) != width:
                    continue                  # another table, and not one that continues from the page before
            for r in rows[start:]:
                if _columns([(c or "").lower() for c in r]):
                    continue                  # the header again
                cell = {k: r[i] if i < len(r) else None for k, i in cols.items()}
                if not cell.get("result"):
                    continue
                if not cell.get("reference") and not cell.get("control") and out:
                    cell.update(reference=out[-1]["reference"], control=out[-1]["control"])     # one more test of it
                out.append({"reference": cell.get("reference"), "control": cell.get("control"),
                            "test": cell.get("test"), "result": cell["result"], "response": cell.get("response"),
                            "deviation": deviates(cell["result"]), "page": p["page"]})
                if len(out) == MAX_CONTROLS:
                    notes.append(f"Only the first {MAX_CONTROLS} tested controls were read.")
                    return out
    if not out:
        notes.append("No table of tested controls was found. Write the exceptions by hand.")
    return out


def _own_controls(pages: List[Dict[str, Any]], notes: List[str]) -> List[str]:
    """What the report says the customer must do itself: the list after that heading."""
    lines = [t.strip() for p in pages for t in p["lines"] if t.strip()]
    starts = [i for i, t in enumerate(lines) if _OWN.search(t) and len(t) < 160 and not _CONTENTS.search(t)
              and not _BULLET.match(t)]
    for start in starts:
        out: List[str] = []
        for n, t in enumerate(lines[start + 1:]):
            if _BULLET.match(t):
                out.append(_BULLET.sub("", t, count=1).strip())
            elif not out:
                if n > 12:
                    break                     # only mentioned here, with no list
            elif len(t) < 80 and t[:1].isupper() and out[-1].endswith((".", ";", ":")):
                break                         # a heading or new text after a finished item: the list has ended
            else:
                out[-1] += " " + t
            if len(out) == MAX_OWN_CONTROLS:
                break
        if out:
            return out
    notes.append("What you must do yourself (complementary user entity controls) was not found. Look for it in the "
                 "report.")
    return []


# -- the draft ----------------------------------------------------------------------------------------------

def extract(content: bytes, filename: str = "report.pdf", progress: Optional[Progress] = None) -> Dict[str, Any]:
    """A draft of what the report says, to review before it is stored."""
    pages = _pages(content, progress)
    notes: List[str] = []
    found: Dict[str, Dict[str, Any]] = {}

    def keep(name: str, page: Optional[int], sure: bool) -> None:
        if page is not None:
            found[name] = {"page": page, "sure": sure}

    kind, page, sure = _most(pages, _STANDARDS)
    keep("kind", page, sure)
    report_type, page, sure = _most(pages, _TYPES)
    keep("report_type", page, sure)
    period, page = _first(pages, _PERIOD)
    start, end = (date_in(period[1]), date_in(period[2])) if period else (None, None)
    if start and end:
        keep("period", page, True)
    else:
        start = end = None
        notes.append("The period was not found.")
    opinion, page, _ = _most(pages, _RESERVED)
    sure = False                              # any reservation counts, and a person must see what it is about
    if opinion is None:
        opinion, page, sure = _most(pages, _CLEAN)
        withheld, withheld_page, _ = _most(pages, _NONE)
        if opinion is None:
            opinion, page = withheld, withheld_page
        elif withheld:
            sure = False
            notes.append(f"The auditor expresses no opinion on something (page {withheld_page}). Check that it is only "
                         "a part that was not examined.")
    keep("opinion", page, sure)
    if opinion is None:
        notes.append("The auditor's opinion was not found.")
    auditor, page = _first(pages, _AUDITOR)
    keep("issuer", page, False)
    if auditor is None:
        notes.append("Who issued the report was not found.")
    left_out, page = _first(pages, _CARVE_OUT)
    if left_out:
        keep("carve_outs", page, False)
        notes.append(f"The report leaves out subservice organisations (page {page}). Write which.")
    tested = _tested(pages, notes)
    unclear = sum(1 for c in tested if c["deviation"] is None)
    if unclear:
        notes.append(f"{unclear} tested controls have a result that does not say clearly whether there was an "
                     "exception. Read them.")
    title = next((" ".join(t.split()) for t in pages[0]["lines"] if t.strip()), None)
    return {
        "format": FORMAT, "version": VERSION,
        "source": {"filename": PurePath(filename.replace("\\", "/")).name[:200],
                   "sha256": hashlib.sha256(content).hexdigest(), "pages": len(pages)},
        "title": title[:300] if title else None, "kind": kind, "report_type": report_type, "opinion": opinion,
        "issuer": auditor[1].strip(" ,")[:200] if auditor else None, "reference": None,
        "supplier": {"id": None, "label": None},
        "period_start": start.isoformat() if start else None, "period_end": end.isoformat() if end else None,
        "issued": None, "expires": None, "scope": None, "carve_outs": None,
        "user_entity_controls": _own_controls(pages, notes), "tested_controls": tested,
        "finding_prefix": f"{kind.replace('_', '')}-{end.year}" if kind and end else None,
        "found": found, "notes": notes}
