"""The pages: controls, what needs attention, findings, assurance reports and evidence."""

import datetime as dt
import html
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLineEdit, QSplitter, QTextBrowser, QVBoxLayout, QWidget

from ..service import AssuranceMesh
from . import dialogs
from .i18n import tr
from .widgets import (
    ACCEPTANCE,
    COLOUR,
    CONCLUSION,
    CONTROL_STATE,
    DIMENSION,
    EVIDENCE,
    FINDING_STATE,
    FREQUENCY,
    IMPLEMENTATION_STATE,
    KIND,
    METHOD,
    OPINION,
    REPORT_KIND,
    REPORT_TYPE,
    RESULT,
    SEVERITY,
    SOURCE,
    STATEMENT,
    Table,
    button,
    choice,
    guarded,
    label,
    listing,
    natural,
)

DONE = ("VERIFIED", "CLOSED")                 # a finding that is no longer open
WARN = "#b45309"


class Page(QWidget):
    changed = Signal()                        # something was stored
    open_item = Signal(str, str)              # the page's key in PAGES, and the id to show there

    def __init__(self, am: AssuranceMesh, title: str, intro: str):
        super().__init__()
        self.am = am
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 16, 20, 16)
        self.body.setSpacing(10)
        self.body.addWidget(label(title, name="PageTitle"))
        self.body.addWidget(label(intro, "muted"))

    def refresh(self) -> None:
        raise NotImplementedError

    def ask(self, form: QDialog) -> Any:
        """Shows a form; what it stored, or None."""
        if not form.exec():
            return None
        self.changed.emit()
        return getattr(form, "result_value", None)


def heading(text: str) -> str:
    return f'<p style="font-weight:600; margin:14px 0 4px 0">{html.escape(text)}</p>'


def title_of(text: str) -> str:
    return f'<p style="font-size:12pt; font-weight:600; margin:0">{html.escape(text)}</p>'


def wording(text: Optional[str]) -> str:
    return f'<p style="white-space:pre-wrap; margin:2px 0">{html.escape(text)}</p>' if text else ""


def noted(text: str, colour: str = "#64748b") -> str:
    return f'<p style="color:{colour}; margin:2px 0">{html.escape(text)}</p>'


def period(x: Any) -> str:
    return f"{x.period_start or ''} – {x.period_end or ''}" if x.period_start or x.period_end else ""


class ListPage(Page):
    """A list to search and filter, and beside it all of the chosen one, with what can be done to it."""

    def __init__(self, am: AssuranceMesh, title: str, intro: str, headers: Sequence[str], search: str,
                 filters: Sequence[QComboBox], new: Tuple[str, Callable[..., Any]],
                 actions: Sequence[Tuple[str, Callable[..., Any]]]):
        super().__init__(am, title, intro)
        self.rows: List[Any] = []
        self.search = QLineEdit()
        self.search.setPlaceholderText(search)
        self.search.setClearButtonEnabled(True)
        self.filters = list(filters)
        self.new = button(new[0], new[1], primary=True)
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)
        for w in (*self.filters, self.new):
            bar.addWidget(w)
        self.body.addLayout(bar)
        self.table = Table(headers)
        self.text = QTextBrowser()             # shows text; opens no links and loads nothing
        self.text.setOpenLinks(False)
        self.buttons = [button(name, slot) for name, slot in actions]
        side = QWidget()
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.text, 1)
        for start in range(0, len(self.buttons), 3):
            line = QHBoxLayout()
            for b in self.buttons[start:start + 3]:
                line.addWidget(b)
            line.addStretch(1)
            column.addLayout(line)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(side)
        split.setSizes([740, 380])
        self.body.addWidget(split, 1)
        self.count = label("", "muted")
        self.body.addWidget(self.count)
        self.search.textChanged.connect(self.show_rows)
        for f in self.filters:
            f.currentIndexChanged.connect(self.show_rows)
        self.table.itemSelectionChanged.connect(self.show_chosen)
        QShortcut(QKeySequence.StandardKey.Find, self, self.search.setFocus)

    # what each page says
    def read(self) -> List[Any]:
        raise NotImplementedError

    def id_of(self, row: Any) -> str:
        return str(row.id)

    def words(self, row: Any) -> str:
        raise NotImplementedError

    def fits(self, row: Any) -> bool:
        raise NotImplementedError

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        """Each cell's text and colour ("" for none)."""
        raise NotImplementedError

    def describe(self, row: Any) -> str:
        raise NotImplementedError

    def refresh(self) -> None:
        ok, rows = guarded(self, self.read)
        self.rows = rows if ok else []
        self.show_rows()

    def show_rows(self, *_: Any) -> None:
        words = self.search.text().casefold().split()
        out = [r for r in self.rows if self.fits(r) and all(w in self.words(r).casefold() for w in words)]
        cells = [self.cells(r) for r in out]
        self.table.fill([[text for text, _ in row] for row in cells], [self.id_of(r) for r in out],
                        {(i, j): tint for i, row in enumerate(cells) for j, (_, tint) in enumerate(row) if tint})
        self.count.setText(tr("Showing {n} of {total}", n=len(out), total=len(self.rows)) if self.rows
                           else tr("Nothing here yet."))
        self.show_chosen()

    def chosen(self) -> Any:
        key = self.table.key()
        return next((r for r in self.rows if self.id_of(r) == key), None) if key is not None else None

    def choose(self, item_id: str) -> None:
        """Shows one, whatever was filtered before."""
        self.search.clear()
        for f in self.filters:
            f.setCurrentIndex(max(0, f.findData("ALL")))
        self.table.choose(item_id)

    def show_chosen(self) -> None:
        row = self.chosen()
        ok, text = guarded(self, lambda: self.describe(row)) if row is not None else (False, "")
        self.text.setHtml(text if ok else noted(tr("Choose a row to read it.")))
        for b in self.buttons:
            b.setEnabled(ok)

    def add(self, form: QDialog) -> None:
        made = self.ask(form)
        if made is not None:
            self.choose(made.id)


# -- controls -------------------------------------------------------------------------------------------------

class ControlsPage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.conclusion = choice(CONCLUSION, everything=tr("Any conclusion"))
        self.state = choice({**CONTROL_STATE, "ALL": "Active and retired"}, "ACTIVE")
        super().__init__(
            am, tr("Controls"), tr("What each control does, where it is in place, and what has been concluded about "
                                   "its design, its implementation and whether it works."),
            [tr("Number"), tr("Title"), tr("Design"), tr("Implementation"), tr("Works"), tr("Open findings"),
             tr("Owner")],
            tr("Search number, title, owner and reference"), [self.conclusion, self.state],
            (tr("New control"), lambda: self.add(dialogs.ControlForm(self, self.am))),
            [(tr("Assess…"), self.assess), (tr("Record test…"), self.test), (tr("New finding…"), self.finding),
             (tr("In place where?…"), self.implement), (tr("New description…"), self.revise),
             (tr("Edit…"), self.edit)])
        self.shown: Dict[str, Any] = {}

    def read(self) -> List[Any]:
        found = {x["control"]["id"]: x for x in self.am.statuses()}
        rows = [{"control": c, "status": found[c.id]} for c in self.am.controls() if c.id in found]
        return sorted(rows, key=lambda r: natural(r["control"].key))

    def id_of(self, row: Any) -> str:
        return str(row["control"].id)

    def words(self, row: Any) -> str:
        c = row["control"]
        return f"{c.key} {c.title} {c.owner or ''} {dialogs.reference_text(c.framework_refs)}"

    def fits(self, row: Any) -> bool:
        wanted = self.conclusion.currentData()
        return (self.state.currentData() in ("ALL", row["control"].state)
                and (wanted is None or any(d["conclusion"] == wanted for d in row["status"]["dimensions"].values())))

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        c, status = row["control"], row["status"]
        open_findings = status["open_findings"]
        worst = next((s for s in ("CRITICAL", "HIGH") if open_findings[s]), "")
        return [(c.key, ""), (c.title if c.state == "ACTIVE" else f"{c.title} ({tr('retired')})", ""),
                *((tr(CONCLUSION[d["conclusion"]]) + (" · " + tr("look again") if self.warnings(d) else ""),
                   "warn" if self.warnings(d) else COLOUR[d["conclusion"]]) for d in status["dimensions"].values()),
                (sum(open_findings.values()) or None, COLOUR.get(worst, "")), (c.owner, "")]

    @staticmethod
    def warnings(d: Dict[str, Any]) -> List[str]:
        """Why a conclusion may no longer hold."""
        out = []
        if d.get("failed_tests_since"):
            out.append(tr("{n} failed tests since", n=d["failed_tests_since"]))
        if d.get("on_current_version") is False:
            out.append(tr("concluded on an earlier description"))
        if d.get("overdue_review"):
            out.append(tr("to be assessed again"))
        return out

    def describe(self, row: Any) -> str:
        d = self.shown = self.am.control(row["control"].id)
        c, v, status = d["control"], d["versions"][-1], row["status"]
        places = {i.id: i.scope for i in d["implementations"]}
        evidence = {e.id: e.title for e in self.am.evidence()}
        tests = {t.id: f"{t.performed_on} {tr(METHOD[t.method])}: {tr(RESULT[t.result])}" for t in d["tests"]}
        out = [title_of(f"{c.key} {c.title}"), heading(tr("What it does, version {n}", n=v.number)),
               wording(v.description), listing([
                   (tr("Objective"), v.objective), (tr("Kind"), tr(KIND[c.kind])),
                   (tr("How often"), tr(FREQUENCY[c.frequency]) if c.frequency else None),
                   (tr("Automated"), tr("Yes") if c.automated else None),
                   (tr("State"), tr(CONTROL_STATE[c.state]) if c.state != "ACTIVE" else None),
                   (tr("References"), ", ".join(dialogs.reference_text(c.framework_refs).splitlines())),
                   (tr("Notes"), c.notes)])]
        for name, x in status["dimensions"].items():
            out += [heading(tr(DIMENSION[name])), noted(tr(CONCLUSION[x["conclusion"]]), "#111827")]
            out += [noted(w[:1].upper() + w[1:], WARN) for w in self.warnings(x)]
            a = next((a for a in d["assessments"] if a.id == x.get("assessment_id")), None)
            if a is not None:
                rests = [tests[i] for i in a.test_ids or [] if i in tests]
                rests += [evidence[i] for i in a.evidence_ids or [] if i in evidence]
                out += [wording(a.rationale), listing([
                    (tr("Where"), places.get(a.implementation_id or "")), (tr("It is a"), tr(STATEMENT[a.statement])),
                    (tr("Rests on"), ", ".join(rests)), (tr("Period"), period(a)), (tr("Limitations"), a.limitations),
                    (tr("Assess again by"), a.review_by)]), noted(f"{a.assessed_by}, {a.assessed_on}")]
        if d["implementations"]:
            out.append(heading(tr("Where it is in place")))
        for i in d["implementations"]:
            people = [(tr("Owner"), i.owner), (tr("Performed by"), i.operator), (tr("Assessed by"), i.assessor)]
            out += [noted(f"{i.scope}: {tr(IMPLEMENTATION_STATE[i.state])}", "#111827"), listing([
                (tr("Implemented on"), i.implemented_on), (tr("Environment"), i.environment),
                (tr("Function"), i.function), (tr("Service"), (i.service or {}).get("label")),
                (tr("Supplier"), (i.supplier or {}).get("label")), *people, (tr("How"), i.description)])]
        if d["tests"]:
            out.append(heading(tr("Tests")))
        for t in sorted(d["tests"], key=lambda t: (t.performed_on, t.created_at), reverse=True):
            counted = (tr("{exceptions} exceptions in {n} tested", exceptions=t.exceptions, n=t.sample_size)
                       if t.sample_size else "")
            of = "" if t.dimension == "OPERATING_EFFECTIVENESS" else tr(DIMENSION[t.dimension])
            said = (tests[t.id], of, places.get(t.implementation_id or "", ""), counted, t.performed_by)
            out += [noted(" · ".join(x for x in said if x), "#b91c1c" if t.result == "FAILED" else "#111827"),
                    wording(t.description)]
        findings = [f"{f.key} {f.title} ({tr(FINDING_STATE[f.state])})" for f in d["findings"]]
        for name, lines in ((tr("Findings"), findings), (tr("Reports"), [r.title for r in d["reports"]])):
            if lines:
                out += [heading(name), *map(wording, lines)]
        current = {x.get("assessment_id") for x in status["dimensions"].values()}
        earlier = [a for a in reversed(d["assessments"]) if a.id not in current]
        if earlier or len(d["versions"]) > 1:
            out.append(heading(tr("Earlier")))
        out += [noted(f"{a.assessed_on} {tr(DIMENSION[a.dimension])}: {tr(CONCLUSION[a.conclusion])} "
                      f"({a.assessed_by}): {a.rationale}") for a in earlier]
        for x in reversed(d["versions"][:-1]):
            out += [noted(tr("Version {n}", n=x.number)), wording(x.description)]
        return "".join(out)

    def edit(self) -> None:
        self.ask(dialogs.ControlForm(self, self.am, self.shown["control"]))

    def revise(self) -> None:
        self.ask(dialogs.DescriptionForm(self, self.am, self.shown["control"], self.shown["versions"][-1]))

    def implement(self) -> None:
        self.ask(dialogs.ImplementationForm(self, self.am, self.shown["control"], self.shown["implementations"]))

    def test(self) -> None:
        self.ask(dialogs.TestForm(self, self.am, self.shown["control"], self.shown["implementations"]))

    def assess(self) -> None:
        self.ask(dialogs.AssessmentForm(self, self.am, self.shown["control"], self.shown["implementations"],
                                        self.shown["tests"]))

    def finding(self) -> None:
        self.ask(dialogs.FindingForm(self, self.am, control_id=self.shown["control"].id))


# -- findings ---------------------------------------------------------------------------------------------------

class FindingsPage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.state = choice({"OPEN_ALL": "Not finished", **FINDING_STATE, "ALL": "All states"}, "OPEN_ALL")
        self.severity = choice(SEVERITY, everything=tr("Any severity"))
        self.controls: Dict[str, Any] = {}
        super().__init__(
            am, tr("Findings"), tr("What was found to be wrong, and what is done about it."),
            [tr("Number"), tr("Title"), tr("Severity"), tr("State"), tr("Deadline"), tr("Control"), tr("Owner")],
            tr("Search number, title, control and owner"), [self.state, self.severity],
            (tr("New finding"), lambda: self.add(dialogs.FindingForm(self, self.am))),
            [(tr("Change state…"), self.set_state), (tr("Edit…"), self.edit),
             (tr("Open the control"), self.open_control)])

    def read(self) -> List[Any]:
        self.controls = {c.id: c for c in self.am.controls()}
        self.evidence = {e.id: e.title for e in self.am.evidence()}
        return sorted(self.am.findings(), key=lambda f: natural(f.key))

    def control_key(self, f: Any) -> str:
        c = self.controls.get(f.control_id)
        return str(c.key) if c else ""

    def words(self, row: Any) -> str:
        return f"{row.key} {row.title} {row.owner or ''} {self.control_key(row)}"

    def fits(self, row: Any) -> bool:
        wanted = self.state.currentData()
        return ((wanted in ("ALL", row.state) or (wanted == "OPEN_ALL" and row.state not in DONE))
                and self.severity.currentData() in (None, row.severity))

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        late = row.due and row.due < dt.date.today() and row.state not in DONE
        return [(row.key, ""), (row.title, ""), (tr(SEVERITY[row.severity]), COLOUR.get(row.severity, "")),
                (tr(FINDING_STATE[row.state]), ""), (row.due, "bad" if late else ""), (self.control_key(row), ""),
                (row.owner, "")]

    def describe(self, row: Any) -> str:
        f, a = row, row.acceptance or {}
        c = self.controls.get(f.control_id)
        out = [title_of(f"{f.key} {f.title}"), wording(f.description), listing([
            (tr("State"), tr(FINDING_STATE[f.state])), (tr("Severity"), tr(SEVERITY[f.severity])),
            (tr("Source"), tr(SOURCE[f.source])), (tr("Control"), f"{c.key} {c.title}" if c else None),
            (tr("Owner"), f.owner), (tr("Found on"), f.found_on), (tr("Deadline"), f.due),
            (tr("Closed on"), f.closed_on),
            (tr("Evidence"), ", ".join(self.evidence.get(i, i) for i in f.closure_evidence_ids or []))])]
        if a:
            out += [heading(tr("The risk was accepted")), wording(a.get("justification")), listing([
                (tr("Accepted by whom"), tr(ACCEPTANCE.get(a.get("kind", ""), ""))),
                (tr("Decided by"), a.get("decided_by")),
                (tr("Decided on"), a.get("decided_on")), (tr("Accepted until"), a.get("until"))])]
        self.buttons[1].setToolTip(tr("A closed finding must be reopened first.") if f.state == "CLOSED" else "")
        return "".join(out)

    def show_chosen(self) -> None:
        super().show_chosen()
        f = self.chosen()
        if f is not None:
            self.buttons[1].setEnabled(f.state != "CLOSED")
            self.buttons[2].setEnabled(f.control_id is not None)

    def set_state(self) -> None:
        self.ask(dialogs.FindingStateForm(self, self.am, self.chosen()))

    def edit(self) -> None:
        self.ask(dialogs.FindingForm(self, self.am, self.chosen()))

    def open_control(self) -> None:
        self.open_item.emit("control", self.chosen().control_id)


# -- reports and evidence ----------------------------------------------------------------------------------------

def expiry(x: Any) -> Tuple[Any, str]:
    return x.expires, "bad" if x.expires and x.expires < dt.date.today() else ""


class ReportsPage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.kind = choice(REPORT_KIND, everything=tr("Any kind"))
        super().__init__(
            am, tr("Reports"), tr("Assurance reports from others. A report shows nothing for a control it is not "
                                  "linked to, and nothing before someone has read it."),
            [tr("Kind"), tr("Title"), tr("Opinion"), tr("Period"), tr("Expires"), tr("Reviewed by")],
            tr("Search title and issuer"), [self.kind],
            (tr("New report"), lambda: self.add(dialogs.ReportForm(self, self.am))),
            [(tr("Review…"), lambda: self.ask(dialogs.ReportReviewForm(self, self.am, self.chosen())))])

    def read(self) -> List[Any]:
        self.controls = {c.id: f"{c.key} {c.title}" for c in self.am.controls()}
        return self.am.reports()

    def words(self, row: Any) -> str:
        return f"{row.title} {row.issuer or ''} {(row.subject or {}).get('label') or ''}"

    def fits(self, row: Any) -> bool:
        return self.kind.currentData() in (None, row.kind)

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        return [(tr(REPORT_KIND[row.kind]), ""), (row.title, ""),
                (tr(OPINION[row.opinion]) if row.opinion != "NOT_APPLICABLE" else None,
                 COLOUR[row.opinion] if row.opinion in ("QUALIFIED", "ADVERSE", "DISCLAIMER") else ""),
                (period(row), ""), expiry(row),
                (row.reviewed_by or tr("Not reviewed"), "" if row.reviewed_by else "warn")]

    def describe(self, row: Any) -> str:
        r = row
        out = [title_of(r.title), listing([
            (tr("Kind"), tr(REPORT_KIND[r.kind])),
            (tr("Type 1 or 2"), tr(REPORT_TYPE[r.report_type]) if r.report_type != "NOT_APPLICABLE" else None),
            (tr("Opinion"), tr(OPINION[r.opinion]) if r.opinion != "NOT_APPLICABLE" else None),
            (tr("Issued by"), r.issuer), (tr("Supplier"), (r.subject or {}).get("label")),
            (tr("Where it is kept"), r.reference), (tr("Period"), period(r)), (tr("Issued on"), r.issued),
            (tr("Expires"), r.expires), (tr("What it covers"), r.scope)]), heading(tr("Review"))]
        out += ([wording(r.conclusion), noted(f"{r.reviewed_by}, {r.reviewed_on}")] if r.reviewed_by
                else [noted(tr("Not reviewed"), WARN)])
        for name, lines in (
                (tr("Controls it covers"), [self.controls.get(i, i) for i in r.control_ids or []]),
                (tr("Left out"), [r.carve_outs] if r.carve_outs else []),
                (tr("What you must do yourself"), r.user_entity_controls or []),
                (tr("Exceptions"), [": ".join(str(x) for x in (e.get("control"), e.get("text")) if x)
                                    for e in r.exceptions or []])):
            if lines:
                out += [heading(name), *map(wording, lines)]
        return "".join(out)


class EvidencePage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.state = choice(EVIDENCE, everything=tr("Any state"))
        super().__init__(
            am, tr("Evidence"), tr("Where the documents are kept, and whether someone has found them good enough."),
            [tr("State"), tr("Title"), tr("Where it is kept"), tr("Period"), tr("Expires"), tr("Controls")],
            tr("Search title, place and control"), [self.state],
            (tr("Register evidence"), lambda: self.add(dialogs.EvidenceForm(self, self.am))),
            [(tr("Review…"), lambda: self.ask(dialogs.EvidenceReviewForm(self, self.am, self.chosen())))])

    def read(self) -> List[Any]:
        self.controls = {c.id: c.key for c in self.am.controls()}
        return self.am.evidence()

    def keys(self, e: Any) -> str:
        return ", ".join(self.controls.get(i, i) for i in e.control_ids or [])

    def words(self, row: Any) -> str:
        return f"{row.title} {row.reference} {self.keys(row)}"

    def fits(self, row: Any) -> bool:
        return self.state.currentData() in (None, self.am.evidence_state(row))

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        state = self.am.evidence_state(row)
        return [(tr(EVIDENCE[state]), COLOUR.get(state, "")), (row.title, ""), (row.reference, ""), (period(row), ""),
                expiry(row), (self.keys(row), "")]

    def describe(self, row: Any) -> str:
        e = row
        return "".join([title_of(e.title), noted(tr(EVIDENCE[self.am.evidence_state(e)]), "#111827"), listing([
            (tr("Where it is kept"), e.reference), (tr("Source"), e.source), (tr("Period"), period(e)),
            (tr("Expires"), e.expires), (tr("Limitations"), e.limitations), (tr("Controls"), self.keys(e))]),
            noted(f"{e.reviewed_by}, {e.reviewed_on}") if e.reviewed_by else ""])


# -- what needs attention ----------------------------------------------------------------------------------------

# (in the overview, what it is called, the page it opens, the field with its date, whether it is late or wrong)
ATTENTION: Tuple[Tuple[str, str, str, str, bool], ...] = (
    ("ineffective", "Control that does not work", "control", "", True),
    ("failed_tests_since_assessment", "Test failed after the conclusion", "control", "", True),
    ("findings_overdue", "Finding past its deadline", "finding", "due", True),
    ("acceptances_expired", "Accepted risk past its date", "finding", "", True),
    ("reviews_overdue", "Control to be assessed again", "control", "", True),
    ("reports_expired", "Report expired", "report", "expires", True),
    ("evidence_expired", "Evidence expired", "evidence", "", True),
    ("reports_expiring", "Report expires soon", "report", "expires", False),
    ("assessed_on_an_older_version", "Concluded on an earlier description", "control", "", False),
    ("insufficient_evidence", "Control without enough evidence", "control", "", False),
    ("reports_not_reviewed", "Report not reviewed", "report", "", False),
    ("no_operating_evidence", "Not concluded whether it works", "control", "", False),
)


class AttentionPage(Page):
    def __init__(self, am: AssuranceMesh):
        super().__init__(am, tr("Needs attention"), tr(
            "What is late, does not work or must be looked at again. Double-click a row to open it."))
        self.board: Dict[str, Any] = {}
        self.names: Dict[str, str] = {}
        self.within = QComboBox()
        for n in (30, 90, 180):
            self.within.addItem(tr("Soon is within {n} days", n=n), n)
        self.summary = label()
        bar = QHBoxLayout()
        bar.addWidget(self.summary, 1)
        bar.addWidget(self.within)
        self.body.addLayout(bar)
        self.kinds = Table([tr("What"), tr("Count")], stretch=0)
        self.items = Table([tr("Number"), tr("Title"), tr("Date")])
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.addWidget(self.kinds)
        split.addWidget(self.items)
        split.setSizes([380, 740])
        self.body.addWidget(split, 1)
        self.within.currentIndexChanged.connect(self.refresh)
        self.kinds.itemSelectionChanged.connect(self.show_items)
        self.items.doubleClicked.connect(self.open_chosen)
        QShortcut(QKeySequence(Qt.Key.Key_Return), self.items, self.open_chosen,
                  context=Qt.ShortcutContext.WidgetShortcut)

    def refresh(self, *_: Any) -> None:
        def read() -> Tuple[Dict[str, Any], Dict[str, str]]:
            names = {c.id: c.title for c in self.am.controls()}
            names.update({f.id: f.title for f in self.am.findings()})
            return self.am.overview(self.within.currentData()), names
        ok, found = guarded(self, read)
        self.board, self.names = found if ok else ({}, {})
        b = self.board
        rows = [(key, name, late) for key, name, _, _, late in ATTENTION if b.get(key)]
        self.kinds.fill([[tr(name), len(b[key])] for key, name, _ in rows], [key for key, _, _ in rows],
                        {(i, 1): "bad" for i, (_, _, late) in enumerate(rows) if late})
        if not b:
            self.summary.setText("")
        elif not b["controls"]:
            self.summary.setText(tr("There are no controls yet."))
        else:
            works = b["by_dimension"]["OPERATING_EFFECTIVENESS"]
            self.summary.setText(tr("Of {n} controls: ", n=b["controls"]) + " · ".join(
                f"{tr(name)} {works[key]}" for key, name in CONCLUSION.items() if key in works))
        if self.kinds.key() is None and rows:
            self.kinds.setCurrentCell(0, 0)
        self.show_items()

    def _entry(self) -> Any:
        chosen = self.kinds.key()
        return next((x for x in ATTENTION if x[0] == chosen), None)

    def show_items(self) -> None:
        entry = self._entry()
        date = entry[3] if entry else ""
        rows = sorted(self.board.get(entry[0], []) if entry else [],
                      key=lambda x: (str(x[date]) if date else "", natural(x.get("key") or x.get("title") or "")))
        self.items.fill([[x.get("key"), x.get("title") or self.names.get(x["id"]), x.get(date) if date else None]
                         for x in rows], [x["id"] for x in rows])

    def open_chosen(self, *_: Any) -> None:
        entry, key = self._entry(), self.items.key()
        if entry is not None and key is not None:
            self.open_item.emit(entry[2], key)


PAGES: Tuple[Tuple[str, str, Callable[[AssuranceMesh], Page]], ...] = (
    ("control", "Controls", ControlsPage), ("attention", "Needs attention", AttentionPage),
    ("finding", "Findings", FindingsPage), ("report", "Reports", ReportsPage), ("evidence", "Evidence", EvidencePage))
