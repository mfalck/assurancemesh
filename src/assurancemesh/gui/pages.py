"""The pages: controls, control objectives, policies and exceptions, what needs attention, findings, assurance
reports and evidence."""

import datetime as dt
import html
from itertools import zip_longest
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from coremesh import sql as audit_sql
from coremesh.files import read_at_most
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QProgressDialog,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import import_controls, import_findings, periods, report_pdf, rules, sheets
from ..service import AssuranceMesh
from . import dialogs
from .i18n import tr, tr_message
from .widgets import (
    ACCEPTANCE,
    COLOUR,
    CONCLUSION,
    CONTROL_STATE,
    DIMENSION,
    EVIDENCE,
    EXCEPTION_DECISION,
    FINDING_STATE,
    FREQUENCY,
    IMPLEMENTATION_STATE,
    KIND,
    METHOD,
    OBJECTIVE,
    OPINION,
    POLICY_DECISION,
    POLICY_EXCEPTION,
    POLICY_VERSION,
    REPORT_KIND,
    REPORT_TYPE,
    RESULT,
    RULE_KIND,
    RULE_OUTCOME,
    SEVERITY,
    SOURCE,
    STATEMENT,
    TASK_DECISION,
    TASK_STATE,
    Table,
    button,
    choice,
    day_of,
    guarded,
    label,
    listing,
    natural,
    words_of,
)

DONE = ("VERIFIED", "CLOSED")                 # a finding that is no longer open
WARN = "#b45309"
COUNTS = ("REQUESTED", "APPROVED", "IN_FORCE")       # an exception that is asked for, or counts now or later
PLACED = {"scope": "Where", "service": "Service", "supplier": "Supplier", "environment": "Environment",
          "function": "Function", "description": "How", "owner": "Owner", "operator": "Performed by",
          "assessor": "Assessed by", "state": "State", "implemented_on": "Implemented on"}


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


SAME_LOGIN = "Both sides were recorded from the same login, so the names are all that says they are two people."


def signed(by: Any, day: Any, row: Any) -> str:
    """Who said it and when; and when it was recorded, if that was another day."""
    recorded = audit_sql.aware(row.created_at)
    there = recorded.astimezone().date() if recorded else day
    return f"{by}, {day}" + (" · " + tr("recorded {date}", date=there) if there != day else "")


WEAK = {"FAILED_TEST": "it rests on a test that failed",
        "EVIDENCE_INSUFFICIENT": "it rests on evidence that a review found insufficient",
        "EVIDENCE_NOT_REVIEWED": "it rests on evidence that nobody has reviewed",
        "EVIDENCE_EXPIRED": "it rests on evidence that had expired",
        "EVIDENCE_NOT_LINKED": "it rests on evidence that is not linked to the control",
        "NO_PERIOD": "nothing it rests on says which period it is about",
        "PERIOD_NOT_COVERED": "what it rests on does not cover the whole period"}


def exception_line(x: Dict[str, Any]) -> str:
    e = x["exception"]
    return tr("{key}: {what} ({state}, last day {date})", key=x["key"], what=" ".join(e.what.split()),
              state=tr(POLICY_EXCEPTION[x["state"]]).lower(), date=e.until)


def period(x: Any) -> str:
    return f"{x.period_start or ''} – {x.period_end or ''}" if x.period_start or x.period_end else ""


def period_name(name: str) -> str:
    """2026-03 and 2026 as they are; 2026-Q1 and 2026-H1 in the user's language."""
    year, _, part = name.partition("-")
    text = {"Q": "Q{n} {year}", "H": "H{n} {year}"}.get(part[:1])
    return tr(text, n=part[1:], year=year) if text else name


def without_proof(missing: Sequence[Dict[str, Any]]) -> List[str]:
    """The periods of one implementation, those that follow each other as one: 2026-03 – 2026-05. One that is partly
    covered stands alone, with the days that lack."""
    out: List[str] = []
    first: Optional[Dict[str, Any]] = None
    for x, after in zip_longest(missing, missing[1:]):
        if x["partly"]:
            days = ", ".join(str(d["start"]) if d["start"] == d["end"] else f"{d['start']} – {d['end']}"
                             for d in x["lacks"])
            out.append(tr("{period} in part (lacks {days})", period=period_name(x["period"]), days=days))
            continue
        first = first or x
        if after is None or after["partly"] or after["start"] != x["end"] + dt.timedelta(days=1):
            names = [period_name(first["period"]), period_name(x["period"])]
            out.append(names[0] if first is x else " – ".join(names))
            first = None
    return out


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
        bar = self.bar = QHBoxLayout()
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
        return out + [tr(WEAK[w]) for w in d.get("weak_basis") or []]

    @staticmethod
    def placed(name: str, value: Any) -> str:
        if name == "state" and value:
            value = tr({**IMPLEMENTATION_STATE, **CONTROL_STATE}[value])
        elif name == "frequency" and value:
            value = tr(FREQUENCY[value])
        elif isinstance(value, dict):
            value = value.get("label") or value.get("id")
        return str(value or tr("nothing"))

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
                   (tr("Serves the objectives"), ", ".join(f"{o.key} {o.title}" for o in d["objectives"])),
                   (tr("Carries out the policies"), ", ".join(f"{p.key} {p.title}" for p in d["policies"])),
                   (tr("Notes"), c.notes)])]
        for name, x in status["dimensions"].items():
            out += [heading(tr(DIMENSION[name])), noted(tr(CONCLUSION[x["conclusion"]]), "#111827")]
            out += [noted(w[:1].upper() + w[1:], WARN) for w in self.warnings(x)]
            if x.get("not_assessed_in"):
                out.append(noted(tr("Not assessed in: {places}", places=", ".join(x["not_assessed_in"])), WARN))
            a = next((a for a in d["assessments"] if a.id == x.get("assessment_id")), None)
            if a is not None:
                rests = [tests[i] for i in a.test_ids or [] if i in tests]
                rests += [evidence[i] for i in a.evidence_ids or [] if i in evidence]
                out += [wording(a.rationale), listing([
                    (tr("Where"), places.get(a.implementation_id or "")), (tr("It is a"), tr(STATEMENT[a.statement])),
                    (tr("Rests on"), ", ".join(rests)), (tr("Period"), period(a)), (tr("Limitations"), a.limitations),
                    (tr("Assess again by"), a.review_by)]), noted(signed(a.assessed_by, a.assessed_on, a))]
        if d["implementations"]:
            out.append(heading(tr("Where it is in place")))
        for i in d["implementations"]:
            people = [(tr("Owner"), i.owner), (tr("Performed by"), i.operator), (tr("Assessed by"), i.assessor)]
            out += [noted(f"{i.scope}: {tr(IMPLEMENTATION_STATE[i.state])}", "#111827"), listing([
                (tr("Implemented on"), i.implemented_on), (tr("Environment"), i.environment),
                (tr("Function"), i.function), (tr("Service"), (i.service or {}).get("label")),
                (tr("Supplier"), (i.supplier or {}).get("label")), *people, (tr("How"), i.description)])]
            if d["implementation_changes"][i.id]:
                out.append(noted(tr("Changes, newest first"), "#111827"))
            for x in reversed(d["implementation_changes"][i.id]):
                out += [listing([(tr(PLACED[name]), f"{self.placed(name, old)} → {self.placed(name, new)}")
                                 for name, (old, new) in x["changes"].items()]),
                        wording(x["reason"]), noted(f"{x['by']}, {x['on']}")]
        out += self.proof(d)
        if d["control_changes"]:
            out.append(heading(tr("How often it runs, and whether it is in use, was changed")))
        for x in reversed(d["control_changes"]):
            out += [listing([(tr("How often") if name == "frequency" else tr("State"),
                              f"{self.placed(name, old)} → {self.placed(name, new)}")
                             for name, (old, new) in x["changes"].items()]),
                    wording(x["reason"]) or noted(tr("No reason was given."), WARN), noted(f"{x['by']}, {x['on']}")]
        if d["tests"]:
            out.append(heading(tr("Tests")))
        for t in sorted(d["tests"], key=lambda t: (t.performed_on, t.created_at), reverse=True):
            counted = (tr("{exceptions} exceptions in {n} tested", exceptions=t.exceptions, n=t.sample_size)
                       if t.sample_size else "")
            of = "" if t.dimension == "OPERATING_EFFECTIVENESS" else tr(DIMENSION[t.dimension])
            said = (tests[t.id], of, places.get(t.implementation_id or "", ""), counted,
                    signed(t.performed_by, t.performed_on, t))
            out += [noted(" · ".join(x for x in said if x), "#b91c1c" if t.result == "FAILED" else "#111827"),
                    wording(t.description)]
            if t.sample_size and t.dimension == "OPERATING_EFFECTIVENESS":
                out.append(noted(dialogs.sample_text(t.sample_size, t.exceptions, t.population, t.selection,
                                                     t.confidence)))
                out.append(listing([
                    (tr("How they were picked"), tr(dialogs.SELECTION[t.selection]) if t.selection else tr("Not said")),
                    (tr("Picked from"), t.population_source),
                    (tr("Planned for"), tr("at most {tolerable}% wrong, {expected} exceptions expected",
                                           tolerable=dialogs.percent(t.tolerable), expected=t.expected_exceptions or 0)
                     if t.tolerable else None)]))
        findings = [f"{f.key} {f.title} ({tr(FINDING_STATE[f.state])})" for f in d["findings"]]
        excepted = [exception_line(x) for x in d["exceptions"] if x["state"] in COUNTS or x["state"] == "EXPIRED"]
        for name, lines in ((tr("Policy exceptions"), excepted), (tr("Findings"), findings),
                            (tr("Reports"), [r.title for r in d["reports"]])):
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

    @staticmethod
    def proof(d: Dict[str, Any]) -> List[str]:
        """Whether there is proof that the control ran in every period, and which evidence runs out."""
        c, out = d["control"], []
        if c.state == "ACTIVE" and c.frequency in periods.MONTHS:
            out.append(heading(tr("Proof that it ran")))
            places = periods.counted(d["implementations"])
            for i in places:
                lacks = without_proof([x for x in d["missing_periods"] if x["implementation_id"] == i.id])
                since = tr("{place}, since {date}", place=i.scope, date=i.implemented_on)
                said = (tr("no proof for {periods}", periods=", ".join(lacks)) if lacks
                        else tr("no finished period lacks proof"))
                out.append(noted(f"{since}: {said}", WARN if lacks else "#111827"))
            if not places:
                out.append(noted(tr("Not counted: it is not implemented anywhere yet.")))
            elif d["missing_periods"]:
                out.append(noted(tr("Look into it: the control may have run without the proof being registered. "
                                    "Evidence and tests count for the period they state.")))
            changed = [x["on"] for x in d["control_changes"] if "frequency" in x["changes"]]
            if changed:
                out.append(noted(tr("All periods are counted by how often it runs now. That was changed {date}.",
                                    date=changed[-1]), WARN))
            unread = sum(1 for e in d["evidence"] if e.state == "REGISTERED" and e.period_end)
            if unread:
                out.append(noted(tr("Nobody has reviewed {n} of the evidence that counts here.", n=unread), WARN))
            if len(places) > 1:
                out.append(noted(tr("Evidence counts for every place, as it does not say which one it is about.")))
        out += [noted(tr("Evidence expires soon: {title}, {date}", title=e["title"], date=e["expires"]), WARN)
                for e in d["evidence_expiring"]]
        return out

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


# -- control objectives -------------------------------------------------------------------------------------------

class ObjectivesPage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.conclusion = choice(OBJECTIVE, everything=tr("Any conclusion"))
        self.state = choice({**CONTROL_STATE, "ALL": "Active and retired"}, "ACTIVE")
        super().__init__(
            am, tr("Control objectives"), tr("What the controls must achieve, the target it is measured against, and "
                                             "whether someone has concluded that it is met."),
            [tr("Number"), tr("Title"), tr("Target"), tr("Last measured"), tr("Conclusion"), tr("Controls"),
             tr("Responsible")],
            tr("Search number, title, responsible, provision and control"), [self.conclusion, self.state],
            (tr("New control objective"), lambda: self.add(dialogs.ObjectiveForm(self, self.am))),
            [(tr("Assess…"), self.assess), (tr("Record measurement…"), self.measure), (tr("New target…"), self.revise),
             (tr("Edit…"), self.edit)])
        self.shown: Dict[str, Any] = {}

    def read(self) -> List[Any]:
        return sorted(self.am.objective_statuses(), key=lambda x: natural(x["key"]))

    def id_of(self, row: Any) -> str:
        return str(row["objective"]["id"])

    def words(self, row: Any) -> str:
        return " ".join([row["objective"]["label"], row["owner"] or "", dialogs.reference_text(row["provisions"]),
                         *(c["label"] for c in row["controls"])])

    def fits(self, row: Any) -> bool:
        return (self.state.currentData() in ("ALL", row["state"])
                and self.conclusion.currentData() in (None, row["conclusion"]))

    @staticmethod
    def warnings(x: Dict[str, Any]) -> List[str]:
        """Why the conclusion may no longer hold."""
        out = []
        if x["missed_since"]:
            out.append(tr("off the target since then: {n} measured", n=x["missed_since"]))
        if x["on_current_version"] is False:
            out.append(tr("concluded on an earlier target"))
        if x["overdue_review"]:
            out.append(tr("to be assessed again"))
        if x["conclusion"] in ("MET", "PARTIALLY_MET"):
            out += [tr("{control} was concluded not to be effective", control=c["key"]) for c in x["controls"]
                    if "INEFFECTIVE" in c["dimensions"].values()]
        return out

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        last, title = row["last_measurement"], row["objective"]["label"][len(row["key"]) + 1:]
        unit = row["unit"] if last and last["on_current_version"] else None      # an earlier target can have another
        warned = self.warnings(row)
        return [(row["key"], ""), (title if row["state"] == "ACTIVE" else f"{title} ({tr('retired')})", ""),
                (dialogs.target_text(row), ""),
                (dialogs.amount(last["value"], unit) if last else tr("Not measured"),
                 "quiet" if last is None else "" if last["reaches_target"] else "warn"),
                (tr(OBJECTIVE[row["conclusion"]]) + (" · " + tr("look again") if warned else ""),
                 "warn" if warned else COLOUR[row["conclusion"]]),
                (", ".join(c["key"] for c in row["controls"]) or tr("None"), "" if row["controls"] else "warn"),
                (row["owner"], "")]

    def describe(self, row: Any) -> str:
        d = self.shown = self.am.objective(self.id_of(row))
        o, x, versions = d["objective"], d["status"], {v.id: v for v in d["versions"]}
        v = d["versions"][-1]
        evidence = {e.id: e.title for e in self.am.evidence()}
        measured = {m.id: f"{period(m) or m.measured_on}: {dialogs.amount(m.value, versions[m.version_id].unit)}"
                    for m in d["measurements"]}

        def basis(a: Any) -> str:
            return ", ".join([*(measured[i] for i in a.measurement_ids or []),
                              *(evidence[i] for i in a.evidence_ids or [] if i in evidence)])
        out = [title_of(f"{o.key} {o.title}"), heading(tr("What must be achieved, version {n}", n=v.number)),
               wording(v.statement), listing([
                   (tr("What is measured"), v.measure), (tr("Target"), dialogs.target_text(v)),
                   (tr("Responsible"), o.owner),
                   (tr("Provisions"), ", ".join(dialogs.reference_text(o.provisions).splitlines())),
                   (tr("State"), tr(CONTROL_STATE[o.state]) if o.state != "ACTIVE" else None),
                   (tr("Notes"), o.notes)]),
               heading(tr("Conclusion")), noted(tr(OBJECTIVE[x["conclusion"]]), "#111827")]
        out += [noted(w[:1].upper() + w[1:], WARN) for w in self.warnings(x)]
        if d["assessments"]:
            a = d["assessments"][-1]
            out += [wording(a.rationale), listing([
                (tr("Rests on"), basis(a)), (tr("Limitations"), a.limitations),
                (tr("Assess again by"), a.review_by)]), noted(f"{a.assessed_by}, {a.assessed_on}")]
        out.append(heading(tr("Controls that serve it")))
        for c in x["controls"]:
            said = ", ".join(f"{tr(DIMENSION[n])}: {tr(CONCLUSION[k]).lower()}" for n, k in c["dimensions"].items())
            retired = f" ({tr('retired')})" if c["state"] != "ACTIVE" else ""
            out += [noted(c["label"] + retired, "#111827"), noted(said)]
        if not x["controls"]:
            out.append(noted(tr("None yet."), WARN))
        out.append(heading(tr("Measurements")))
        if not measured:
            out.append(noted(tr("Not measured")))
        for m in reversed(d["measurements"]):
            reached = d["reaches_target"][m.id]
            against = dialogs.target_text(versions[m.version_id])
            out += [noted(f"{measured[m.id]} · " + (tr("reaches the target") if reached else tr("off the target"))
                          + f" ({against})", "#111827" if reached else WARN), wording(m.note),
                    listing([(tr("Evidence"), ", ".join(evidence.get(i, i) for i in m.evidence_ids or [])
                              or tr("None"))]), noted(f"{m.measured_by}, {m.measured_on}")]
        if len(d["assessments"]) > 1 or len(versions) > 1:
            out.append(heading(tr("Earlier")))
        out += [noted(f"{a.assessed_on} {tr(OBJECTIVE[a.conclusion])} ({a.assessed_by}): {a.rationale}")
                for a in reversed(d["assessments"][:-1])]
        for old, new in reversed(list(zip(d["versions"], d["versions"][1:], strict=False))):
            out += [noted(tr("Version {n}", n=old.number) + f": {dialogs.target_text(old)}"), wording(old.statement),
                    noted(tr("Changed because: {reason}", reason=new.change_reason))]
        return "".join(out)

    def edit(self) -> None:
        self.ask(dialogs.ObjectiveForm(self, self.am, self.shown["objective"]))

    def revise(self) -> None:
        self.ask(dialogs.TargetForm(self, self.am, self.shown["objective"], self.shown["versions"][-1]))

    def measure(self) -> None:
        self.ask(dialogs.MeasurementForm(self, self.am, self.shown["objective"], self.shown["versions"][-1]))

    def assess(self) -> None:
        self.ask(dialogs.ObjectiveAssessmentForm(self, self.am, self.shown["objective"], self.shown))


# -- policies and exceptions -------------------------------------------------------------------------------------

class PoliciesPage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.state = choice({**CONTROL_STATE, "ALL": "Active and retired"}, "ACTIVE")
        super().__init__(
            am, tr("Policies"), tr("What the organisation has decided to require, which version is in force, and when "
                                   "it is to be reviewed."),
            [tr("Number"), tr("Title"), tr("In force"), tr("Newest version"), tr("Review again by"),
             tr("Exceptions from it"), tr("Responsible")],
            tr("Search number, title, responsible and what it requires"), [self.state],
            (tr("New policy"), lambda: self.add(dialogs.PolicyForm(self, self.am))),
            [(tr("Decide…"), self.decide), (tr("New version…"), self.revise), (tr("Edit…"), self.edit),
             (tr("New exception…"), self.exception)])
        self.shown: Dict[str, Any] = {}

    def read(self) -> List[Any]:
        return sorted(self.am.policies(), key=lambda x: natural(x["key"]))

    def id_of(self, row: Any) -> str:
        return str(row["policy"]["id"])

    def words(self, row: Any) -> str:
        return f"{row['key']} {row['title']} {row['owner']} {row['requires'] or ''}"

    def fits(self, row: Any) -> bool:
        return self.state.currentData() in ("ALL", row["state"])

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        active, newest = row["state"] == "ACTIVE", row["newest_state"]
        return [(row["key"], ""), (row["title"] if active else f"{row['title']} ({tr('retired')})", ""),
                (tr("Version {n}", n=row["in_force"]) if row["in_force"] else tr("No"),
                 "good" if row["in_force"] else "bad" if active else "quiet"),
                (f"{row['newest']}: {tr(POLICY_VERSION[newest])}", COLOUR.get(newest, "")),
                (row["review_by"], "bad" if row["review_overdue"] else ""), (len(row["exceptions"]) or "", ""),
                (row["owner"], "")]

    def describe(self, row: Any) -> str:
        d = self.shown = self.am.policy(self.id_of(row))
        p, x = d["policy"], d["status"]
        objectives = {o.id: f"{o.key} {o.title}" for o in self.am.objectives()}
        controls = {c.id: f"{c.key} {c.title}" for c in self.am.controls()}
        out = [title_of(f"{p.key} {p.title}"), listing([
            (tr("Responsible"), p.owner), (tr("Review again by"), x["review_by"]),
            (tr("Provisions"), ", ".join(dialogs.reference_text(p.provisions).splitlines())),
            (tr("State"), tr(CONTROL_STATE[p.state]) if p.state != "ACTIVE" else None), (tr("Notes"), p.notes)])]
        if x["in_force"] is None and p.state == "ACTIVE":
            out.append(noted(tr("No version is in force."), WARN))
        if x["review_overdue"]:
            out.append(noted(tr("It is past the day it was to be reviewed."), WARN))
        for v in reversed(d["versions"]):
            of = v["version"]
            out += [heading(tr("Version {n}", n=of.number) + f": {tr(POLICY_VERSION[v['state']])}"),
                    wording(of.requires), listing([(tr("Where the text is kept"), of.reference),
                                                   (tr("Written by"), of.written_by),
                                                   (tr("Changed because"), of.change_reason)])]
            for a in v["decisions"]:
                out += [noted(f"{tr(POLICY_DECISION[a.decision])}: {signed(a.decided_by, a.decided_on, a)}", "#111827"),
                        *([noted(tr(SAME_LOGIN), WARN)] if a.id in d["same_login"] else []),
                        wording(a.comment), listing([(tr("In force from"), a.in_force_from),
                                                     (tr("Review again by"), a.review_by)])]
        for name, ids, names in ((tr("Control objectives"), p.objective_ids, objectives),
                                 (tr("Controls that carry it out"), p.control_ids, controls)):
            out += [heading(name), *([wording(names.get(i, i)) for i in ids] if ids else [noted(tr("None yet."))])]
        if d["exceptions"]:
            out += [heading(tr("Policy exceptions")), *(wording(exception_line(e)) for e in d["exceptions"])]
        return "".join(out)

    def show_chosen(self) -> None:
        super().show_chosen()
        x = self.chosen()
        if x is not None and self.buttons[0].isEnabled():
            active = x["state"] == "ACTIVE"
            for b, on in zip(self.buttons, (active and (x["newest_state"] == "WAITING" or x["in_force"] is not None),
                                            active, True, x["in_force"] is not None), strict=True):
                b.setEnabled(on)

    def decide(self) -> None:
        """The newest version when it waits, otherwise the one in force."""
        x = self.shown["status"]
        waits = x["newest_state"] == "WAITING"
        n = x["newest"] if waits else x["in_force"]
        self.ask(dialogs.PolicyDecisionForm(self, self.am, self.shown["policy"],
                                            self.shown["versions"][n - 1]["version"], waits))

    def revise(self) -> None:
        self.ask(dialogs.PolicyVersionForm(self, self.am, self.shown["policy"], self.shown["versions"][-1]["version"]))

    def edit(self) -> None:
        self.ask(dialogs.PolicyForm(self, self.am, self.shown["policy"]))

    def exception(self) -> None:
        made = self.ask(dialogs.ExceptionForm(self, self.am, self.shown["policy"].id))
        if made is not None:
            self.open_item.emit("exception", made.id)


class ExceptionsPage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.state = choice({"OPEN_ALL": "Not finished", **POLICY_EXCEPTION, "ALL": "All states"}, "OPEN_ALL")
        self.controls: Dict[str, str] = {}
        super().__init__(
            am, tr("Policy exceptions"), tr("Where a policy is departed from for a time, why, and what is done "
                                            "instead."),
            [tr("Number"), tr("What is departed from"), tr("Policy"), tr("Where"), tr("State"), tr("Last day"),
             tr("Asked for by")],
            tr("Search number, wording, policy, place and control"), [self.state],
            (tr("New exception"), lambda: self.add(dialogs.ExceptionForm(self, self.am))),
            [(tr("Decide…"), self.decide), (tr("Renew…"), self.renew), (tr("Open the policy"), self.open_policy)])

    def read(self) -> List[Any]:
        self.controls = {c.id: f"{c.key} {c.title}" for c in self.am.controls()}
        return sorted(self.am.exceptions(), key=lambda x: natural(x["key"]))

    def id_of(self, row: Any) -> str:
        return str(row["exception"].id)

    def words(self, row: Any) -> str:
        x = row["exception"]
        return " ".join([row["key"], x.what, x.scope, x.requested_by, row["policy"]["key"], row["policy"]["title"],
                         *(self.controls.get(c, "") for c in x.control_ids or [])])

    def fits(self, row: Any) -> bool:
        wanted, state = self.state.currentData(), row["state"]
        return wanted in ("ALL", state) or (wanted == "OPEN_ALL" and (
            state in COUNTS or (state == "EXPIRED" and not row["renewed_by"])))

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        x, state = row["exception"], row["state"]
        return [(row["key"], ""), (" ".join(x.what.split()), ""), (row["policy"]["key"], ""), (x.scope, ""),
                (tr(POLICY_EXCEPTION[state]), COLOUR.get(state, "")), (x.until, "bad" if state == "EXPIRED" else ""),
                (x.requested_by, "")]

    def describe(self, row: Any) -> str:
        x, p = row["exception"], row["policy"]
        earlier = next((r["key"] for r in self.rows if r["exception"].id == x.renews_id), None)
        out = [title_of(row["key"]), wording(x.what), listing([
            (tr("State"), tr(POLICY_EXCEPTION[row["state"]])),
            (tr("Policy"), f"{p['key']} {p['title']}, " + tr("Version {n}", n=row["version"]).lower()),
            (tr("Where"), x.scope), (tr("First day"), x.starts), (tr("Last day"), x.until), (tr("Renews"), earlier),
            (tr("Renewed by"), row["renewed_by"]),
            (tr("Controls it concerns"), ", ".join(self.controls.get(c, c) for c in x.control_ids or []))])]
        if row["state"] == "EXPIRED" and not row["renewed_by"]:
            out.append(noted(tr("The last day has passed. End it if the policy is followed now, or ask for more time."),
                             WARN))
        if row["state"] in COUNTS and not row["on_current_version"]:
            out.append(noted(tr("It was asked for under an earlier version of the policy."), WARN))
        out += [heading(tr("Why it is needed")), wording(x.reason), noted(signed(x.requested_by, x.requested_on, x)),
                heading(tr("What can go wrong")), wording(x.risk) or noted(tr("Not said"), WARN),
                heading(tr("What is done instead")), wording(x.measures) or noted(tr("Nothing"), WARN)]
        for d in row["decisions"]:
            out += [heading(tr(EXCEPTION_DECISION[d.decision])), wording(d.comment),
                    noted(signed(d.decided_by, d.decided_on, d))]
            if d.id in row["same_login"]:
                out.append(noted(tr(SAME_LOGIN), WARN))
        return "".join(out)

    def show_chosen(self) -> None:
        super().show_chosen()
        x = self.chosen()
        if x is not None and self.buttons[0].isEnabled():
            self.buttons[0].setEnabled(x["state"] not in ("REJECTED", "ENDED"))
            self.buttons[1].setEnabled(x["state"] in ("IN_FORCE", "EXPIRED") and not x["renewed_by"])

    def decide(self) -> None:
        self.ask(dialogs.ExceptionDecisionForm(self, self.am, self.chosen()))

    def renew(self) -> None:
        self.add(dialogs.ExceptionForm(self, self.am, renews=self.chosen()["exception"]))

    def open_policy(self) -> None:
        self.open_item.emit("policy", self.chosen()["policy"]["id"])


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
             (tr("Open the control"), self.open_control), (tr("New task…"), self.add_task)])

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
        tasks = self.am.tasks(f.id)
        if tasks:
            out.append(heading(tr("Tasks")))
        for x in tasks:
            t = x["task"]
            out += [wording(f"{t.number}. {t.what}"), noted(" · ".join(
                str(v) for v in (tr(TASK_STATE[t.state]), t.owner, t.due) if v), WARN if x["overdue"] else "#64748b")]
        changes = self.am.finding_changes(f.id)
        if changes:
            out.append(heading(tr("Severity, or when it was found, was changed")))
        for m in reversed(changes):
            out += [listing([(tr("Severity") if name == "severity" else tr("Found on"),
                              " → ".join(tr(SEVERITY[v]) if name == "severity" else str(v) for v in (old, new)))
                             for name, (old, new) in m["changes"].items()]),
                    wording(m["reason"]) or noted(tr("No reason was given."), WARN), noted(f"{m['by']}, {m['on']}")]
        moved = self.am.deadline_changes(f.id)
        if moved:
            out.append(heading(tr("Deadline changed")))
        for m in reversed(moved):
            out += [noted(f"{m['before'] or tr('No deadline')} → {m['after'] or tr('No deadline')}", "#111827"),
                    wording(m["reason"]), noted(f"{m['by']}, {m['on']}")]
        self.buttons[1].setToolTip(tr("A closed finding must be reopened first.") if f.state == "CLOSED" else "")
        return "".join(out)

    def show_chosen(self) -> None:
        super().show_chosen()
        f = self.chosen()
        if f is not None:
            self.buttons[1].setEnabled(f.state != "CLOSED")
            self.buttons[2].setEnabled(f.control_id is not None)
            self.buttons[3].setEnabled(f.state not in DONE)

    def add_task(self) -> None:
        self.ask(dialogs.TaskForm(self, self.am, finding_id=self.chosen().id))

    def set_state(self) -> None:
        self.ask(dialogs.FindingStateForm(self, self.am, self.chosen()))

    def edit(self) -> None:
        self.ask(dialogs.FindingForm(self, self.am, self.chosen()))

    def open_control(self) -> None:
        self.open_item.emit("control", self.chosen().control_id)


# -- tasks ------------------------------------------------------------------------------------------------------

class TasksPage(ListPage):
    """The tasks of all findings: what is late, and what waits for someone's approval."""

    def __init__(self, am: AssuranceMesh):
        self.state = choice({"OPEN_ALL": "Not finished", **TASK_STATE, "ALL": "All states"}, "OPEN_ALL")
        self.findings: Dict[str, Any] = {}
        self.evidence: Dict[str, str] = {}
        super().__init__(
            am, tr("Tasks"), tr(
                "What is to be done about the findings. Someone else than the one who did it approves it."),
            [tr("Number"), tr("What is to be done"), tr("State"), tr("Deadline"), tr("Responsible")],
            tr("Search number, wording, finding and responsible"), [self.state],
            (tr("New task"), lambda: self.add(dialogs.TaskForm(self, self.am))),
            [(tr("Change state…"), self.set_state), (tr("Approve…"), self.decide), (tr("Edit…"), self.edit),
             (tr("Open the finding"), self.open_finding)])

    def read(self) -> List[Any]:
        self.findings = {f.id: f for f in self.am.findings()}
        self.evidence = {e.id: e.title for e in self.am.evidence()}
        return sorted(self.am.tasks(), key=lambda x: natural(x["key"]))

    def id_of(self, row: Any) -> str:
        return str(row["task"].id)

    def words(self, row: Any) -> str:
        return f"{row['key']} {row['task'].what} {row['finding']['title']} {row['task'].owner or ''}"

    def fits(self, row: Any) -> bool:
        wanted, state = self.state.currentData(), row["task"].state
        return wanted in ("ALL", state) or (wanted == "OPEN_ALL" and state not in ("APPROVED", "CANCELLED"))

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        t = row["task"]
        return [(row["key"], ""), (" ".join(t.what.split()), ""), (tr(TASK_STATE[t.state]), COLOUR.get(t.state, "")),
                (t.due, "bad" if row["overdue"] else ""), (t.owner, "")]

    def names(self, ids: Any) -> str:
        return ", ".join(self.evidence.get(i, i) for i in ids or [])

    def describe(self, row: Any) -> str:
        t, f = row["task"], row["finding"]
        out = [title_of(row["key"]), wording(t.what), listing([
            (tr("Finding"), f"{f['key']} {f['title']}"), (tr("State"), tr(TASK_STATE[t.state])),
            (tr("Responsible"), t.owner), (tr("Deadline"), t.due), (tr("Version"), t.version),
            (tr("Done by"), t.done_by), (tr("Done on"), t.done_on), (tr("Evidence"), self.names(t.evidence_ids))])]
        if row["same_login"]:
            out.append(noted(tr(SAME_LOGIN), WARN))
        if t.outcome:
            out += [heading(tr("Why it was cancelled") if t.state == "CANCELLED" else tr("What was done")),
                    wording(t.outcome)]
        for d in reversed(row["decisions"]):
            out += [heading(tr("{decision}: version {n}", decision=tr(TASK_DECISION[d.decision]), n=d.version)),
                    noted(f"{d.decided_by}, {d.decided_on}"), wording(d.comment)]
            if d.version != t.version:
                out += [noted(tr("It said then:")), wording(d.what), wording(d.outcome),
                        wording(self.names(d.evidence_ids))]
        return "".join(out)

    def show_chosen(self) -> None:
        super().show_chosen()
        x = self.chosen()
        if x is not None:
            takes = self.findings[x["finding"]["id"]].state not in DONE
            state = x["task"].state
            for b, on in zip(self.buttons, (takes, takes and state == "DONE", takes and state != "CANCELLED", True),
                             strict=True):
                b.setEnabled(on)
            for b in self.buttons[:3]:
                b.setToolTip("" if takes else tr("The finding is verified or closed; reopen it to change its tasks."))

    def set_state(self) -> None:
        x = self.chosen()
        self.ask(dialogs.TaskStateForm(self, self.am, x, self.findings[x["finding"]["id"]].control_id))

    def decide(self) -> None:
        self.ask(dialogs.TaskDecisionForm(self, self.am, self.chosen()))

    def edit(self) -> None:
        self.ask(dialogs.TaskForm(self, self.am, self.chosen()))

    def open_finding(self) -> None:
        self.open_item.emit("finding", self.chosen()["finding"]["id"])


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
        self.pdf = button(tr("From PDF…"), self.choose_pdf)
        self.bar.addWidget(self.pdf)

    def choose_pdf(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("From PDF…"), "", tr("PDF files") + " (*.pdf)")
        if path:
            self.open_pdf(path)

    def open_pdf(self, path: str) -> None:
        """Reads a report, which can take minutes and be stopped, and shows the draft to be corrected."""
        wait = QProgressDialog(tr("Reading the PDF…"), tr("Cancel"), 0, 0, self)
        wait.setWindowTitle(tr("From PDF…"))
        wait.setWindowModality(Qt.WindowModality.WindowModal)
        wait.setMinimumDuration(500)

        def progress(done: int, total: int) -> None:
            wait.setMaximum(total)
            wait.setValue(done)                 # also lets the window be drawn, and Cancel be clicked
            if wait.wasCanceled():
                raise InterruptedError

        def read() -> Optional[Dict[str, Any]]:
            try:
                return report_pdf.extract(read_at_most(path, report_pdf.MAX_BYTES, "The PDF"), path, progress)
            except InterruptedError:
                return None
            finally:
                wait.reset()
        ok, draft = guarded(self, read)
        if ok and draft is not None:
            self.add(dialogs.ReportDraftForm(self, self.am, draft))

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
        for x in reversed(self.am.report_history(r.id)[:-1]):
            out += [noted(tr("Earlier review")), wording(x.conclusion), noted(f"{x.reviewed_by}, {x.reviewed_on}")]
        if r.bridge_until:
            out += [heading(tr("Bridge letter")), wording(f"{r.bridge_reference}, {r.bridge_until}"),
                    noted(tr("The supplier's own statement, not the auditor's."))]
        for name, lines in (
                (tr("Controls it covers"), [self.controls.get(i, i) for i in r.control_ids or []]),
                (tr("Left out"), [r.carve_outs] if r.carve_outs else []),
                (tr("What you must do yourself"), r.user_entity_controls or []),
                (tr("Exceptions"), [": ".join(str(x) for x in (e.get("control"), e.get("text")) if x)
                                    for e in r.exceptions or []])):
            if lines:
                out += [heading(name), *map(wording, lines)]
        return "".join(out)


CORRECTED = {"title": "Title", "reference": "Where it is kept", "source": "Source", "period_start": "Covers from",
             "period_end": "Covers to", "expires": "Expires", "control_ids": "Controls"}


class EvidencePage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.state = choice(EVIDENCE, everything=tr("Any state"))
        super().__init__(
            am, tr("Evidence"), tr("Where the documents are kept, and whether someone has found them good enough."),
            [tr("State"), tr("Title"), tr("Where it is kept"), tr("Period"), tr("Expires"), tr("Controls")],
            tr("Search title, place and control"), [self.state],
            (tr("Register evidence"), lambda: self.add(dialogs.EvidenceForm(self, self.am))),
            [(tr("Review…"), lambda: self.ask(dialogs.EvidenceReviewForm(self, self.am, self.chosen()))),
             (tr("Correct…"), lambda: self.ask(dialogs.EvidenceCorrectionForm(self, self.am, self.chosen())))])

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
        again = row.corrected_since_review
        return [(tr(EVIDENCE[state]) + (" · " + tr("look again") if again else ""),
                 "warn" if again and state != "EXPIRED" else COLOUR.get(state, "")),
                (row.title, ""), (row.reference, ""), (period(row), ""), expiry(row), (self.keys(row), "")]

    def describe(self, row: Any) -> str:
        found = self.am.evidence_history(row.id)
        e = found["evidence"]
        out = [title_of(e.title), noted(tr(EVIDENCE[self.am.evidence_state(e)]), "#111827")]
        if e.corrected_since_review:
            out.append(noted(tr("Corrected after its review: review it again."), WARN))
        out.append(listing([
            (tr("Where it is kept"), e.reference), (tr("Source"), e.source), (tr("Period"), period(e)),
            (tr("Expires"), e.expires), (tr("Limitations"), e.limitations), (tr("Controls"), self.keys(e))]))
        if found["reviews"]:
            out.append(heading(tr("Reviews")))
        for r in reversed(found["reviews"]):
            then = r.looked_at                      # what it was, where it has been corrected since
            out += [noted(tr(EVIDENCE[r.state]), "#111827"), listing([
                (tr("Limitations"), r.limitations),
                (tr("Looked at"), then["reference"] if then["reference"] != e.reference else None),
                (tr("Period then"), self.dates(then) if self.dates(then) != period(e) else None)]),
                noted(f"{r.reviewed_by}, {r.reviewed_on}")]
        if found["corrections"]:
            out.append(heading(tr("Corrections")))
        for c in reversed(found["corrections"]):
            out += [listing([(tr(CORRECTED[name]), f"{self.value(name, old)} → {self.value(name, new)}")
                             for name, (old, new) in c.changes.items()]),
                    wording(c.reason), noted(f"{c.corrected_by}, {c.created_at.date()}")]
        return "".join(out)

    @staticmethod
    def dates(facts: Dict[str, Any]) -> str:
        start, end = facts["period_start"], facts["period_end"]
        return f"{start or ''} – {end or ''}" if start or end else ""

    def value(self, name: str, value: Any) -> str:
        if name == "control_ids":
            value = ", ".join(self.controls.get(i, i) for i in value)
        return str(value or tr("nothing"))


# -- what needs attention ----------------------------------------------------------------------------------------

# (in the overview, what it is called, the page it opens, the field with its date or periods, whether it is late or
# wrong)
ATTENTION: Tuple[Tuple[str, str, str, str, bool], ...] = (
    ("ineffective", "Control that does not work", "control", "", True),
    ("failed_tests_since_assessment", "Test failed after the conclusion", "control", "", True),
    ("weak_basis", "Conclusion on a weak basis", "control", "", False),
    ("objectives_not_met", "Control objective not met", "objective", "", True),
    ("objectives_missed_since", "Measured off the target since the conclusion", "objective", "", True),
    ("objectives_overdue", "Control objective to be assessed again", "objective", "", True),
    ("rules_not_met", "Rule not met", "rule", "", True),
    ("findings_overdue", "Finding past its deadline", "finding", "due", True),
    ("tasks_overdue", "Task past its deadline", "task", "due", True),
    ("exceptions_expired", "Policy exception past its last day", "exception", "until", True),
    ("policies_review_overdue", "Policy to be reviewed again", "policy", "review_by", True),
    ("policies_not_in_force", "Policy sent back and not in force", "policy", "", True),
    ("acceptances_expired", "Accepted risk past its date", "finding", "", True),
    ("reviews_overdue", "Control to be assessed again", "control", "", True),
    ("reports_expired", "Report expired", "report", "expires", True),
    ("evidence_expired", "Evidence expired", "evidence", "", True),
    ("tasks_to_approve", "Task done, waiting for approval", "task", "due", False),
    ("policies_to_approve", "Policy waiting for approval", "policy", "", False),
    ("exceptions_to_approve", "Policy exception waiting for approval", "exception", "until", False),
    ("exceptions_soon", "Policy exception ends soon", "exception", "until", False),
    ("policies_review_soon", "Policy to be reviewed soon", "policy", "review_by", False),
    ("exceptions_on_an_older_version", "Exception from an earlier version of the policy", "exception", "until", False),
    ("tasks_soon", "Task due soon", "task", "due", False),
    ("findings_soon", "Finding due soon", "finding", "due", False),
    ("missing_periods", "Period without proof", "control", "lacks", False),
    ("evidence_corrected", "Evidence corrected after its review", "evidence", "", False),
    ("reports_expiring", "Report expires soon", "report", "expires", False),
    ("evidence_expiring", "Evidence expires soon", "evidence", "expires", False),
    ("assessed_on_an_older_version", "Concluded on an earlier description", "control", "", False),
    ("objectives_control_fails", "Objective said to be met, with a control that does not work", "objective", "",
     False),
    ("objectives_on_an_older_version", "Objective concluded on an earlier target", "objective", "", False),
    ("objectives_without_control", "Control objective without a control", "objective", "", False),
    ("objectives_not_assessed", "Not concluded whether the objective is met", "objective", "", False),
    ("insufficient_evidence", "Control without enough evidence", "control", "", False),
    ("rules_unknown", "Rule that cannot be answered", "rule", "", False),
    ("reports_not_reviewed", "Report not reviewed", "report", "", False),
    ("no_operating_evidence", "Not concluded whether it works", "control", "", False),
)


def rule_text(x: Dict[str, Any]) -> str:
    """What the rule says, in the user's language."""
    return tr(rules.STATEMENTS[x["kind"]], days=x["days"], severity=tr(SEVERITY[x["severity"]]).lower()
              if x["severity"] else "")


def rule_reason(x: Dict[str, Any]) -> str:
    return tr(rules.REASONS[x["code"]], **{k: v for k, v in x.items() if k not in ("code", "text")})


class RulesPage(ListPage):
    def __init__(self, am: AssuranceMesh):
        self.outcome = choice({**RULE_OUTCOME, "ALL": "Any answer"}, "ALL")
        self.state = choice({**CONTROL_STATE, "ALL": "Active and retired"}, "ACTIVE")
        super().__init__(
            am, tr("Rules"), tr("What must hold all the time. The program works out the answer from what is recorded; "
                                "when that is missing or too old, it is unknown."),
            [tr("Number"), tr("Title"), tr("Answer now"), tr("What is checked"), tr("Responsible")],
            tr("Search number, title, responsible and what it says"), [self.outcome, self.state],
            (tr("New rule"), lambda: self.add(dialogs.RuleForm(self, self.am))),
            [(tr("New limits…"), self.revise), (tr("Edit…"), self.edit)])
        self.keep = button(tr("Keep today's answers"), self.check)
        self.keep.setToolTip(tr("So that it can be shown later what was known when. The command line can do it each "
                                "day."))
        self.bar.insertWidget(self.bar.count() - 1, self.keep)
        self.shown: Dict[str, Any] = {}

    def read(self) -> List[Any]:
        return sorted(self.am.rules(), key=lambda x: natural(x["key"]))

    def id_of(self, row: Any) -> str:
        return str(row["rule"]["id"])

    def words(self, row: Any) -> str:
        return f"{row['key']} {row['title']} {row['owner']} {rule_text(row)}"

    def fits(self, row: Any) -> bool:
        return (self.outcome.currentData() in ("ALL", row["outcome"])
                and self.state.currentData() in ("ALL", row["state"]))

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        answer = row["outcome"]
        return [(row["key"], ""), (row["title"] if answer else f"{row['title']} ({tr('retired')})", ""),
                (tr(RULE_OUTCOME[answer]) if answer else "", COLOUR.get(answer, "")),
                (tr(RULE_KIND[row["kind"]]), ""), (row["owner"], "")]

    def describe(self, row: Any) -> str:
        d = self.shown = self.am.rule(self.id_of(row))
        r, x = d["rule"], d["status"]
        controls = {c.id: f"{c.key} {c.title}" for c in self.am.controls()}
        objectives = {o.id: f"{o.key} {o.title}" for o in self.am.objectives()}
        out = [title_of(f"{r.key} {r.title}"), wording(rule_text(x) + ".")]
        if x["outcome"]:
            out += [heading(tr("Answer now") + f": {tr(RULE_OUTCOME[x['outcome']])}"),
                    *(wording(rule_reason(y)) for y in x["reasons"])]
            if not x["reasons"]:
                out.append(noted(tr("Nothing speaks against it.")))
        out.append(listing([
            (tr("Someone must have looked within days"), x["fresh_days"]), (tr("Responsible"), r.owner),
            (tr("What it is there for"), r.why),
            (tr("State"), tr(CONTROL_STATE[r.state]) if not x["outcome"] else None),
            (tr("Notes"), r.notes)]))
        about = [controls.get(c, c) for c in x["control_ids"]] or [objectives.get(x["objective_id"], "")]
        out += [heading(tr("What it is about")), *(wording(a) for a in about)]
        numbers = {v.id: v.number for v in d["versions"]}
        if d["checks"]:
            out.append(heading(tr("Kept answers")))
            for c in reversed(d["checks"][-60:]):
                out += [noted(f"{c.checked_on}: {tr(RULE_OUTCOME[c.outcome])}"
                              f" ({tr('Version {n}', n=numbers[c.version_id]).lower()}, {c.checked_by})", "#111827"),
                        *(noted(rule_reason(y)) for y in c.reasons)]
        if len(d["versions"]) > 1:
            out.append(heading(tr("Earlier limits")))
            for v, after in zip(d["versions"], d["versions"][1:], strict=False):
                said = {"kind": r.kind, "days": v.days, "severity": v.severity}
                out += [wording(tr("Version {n}", n=v.number) + f": {rule_text(said)}."),
                        noted(tr("Changed because") + f": {after.change_reason}")]
        return "".join(out)

    def show_chosen(self) -> None:
        super().show_chosen()
        x = self.chosen()
        if x is not None and self.buttons[0].isEnabled():
            self.buttons[0].setEnabled(x["state"] == "ACTIVE")

    def revise(self) -> None:
        self.ask(dialogs.RuleForm(self, self.am, self.shown["rule"], self.shown["versions"][-1]))

    def edit(self) -> None:
        self.ask(dialogs.RuleForm(self, self.am, self.shown["rule"]))

    def check(self) -> None:
        ok, kept = guarded(self, self.am.check_rules)
        if ok:
            self.changed.emit()
            self.count.setText(tr("{n} answers kept today; the rest were kept before.",
                                  n=sum(1 for x in kept if x["kept"])))


class ScansPage(ListPage):
    """A row for each scan that is made again and again."""

    def __init__(self, am: AssuranceMesh):
        self.state = choice({**CONTROL_STATE, "ALL": "Active and retired"}, "ACTIVE")
        super().__init__(
            am, tr("Vulnerability scans"), tr(
                "What the scanners found, followed from scan to scan. A rule can say how long a vulnerability may be "
                "open."),
            [tr("Newest scan"), tr("Which scan it is"), tr("Critical"), tr("High"), tr("Medium"), tr("Low"),
             tr("Oldest open")],
            tr("Search the name and the controls"), [self.state],
            (tr("New scan"), lambda: self.scan(None)),
            [(tr("Next scan…"), lambda: self.scan(self.chosen())), (tr("Confirm what is gone…"), self.confirm),
             (tr("Edit…"), self.edit)])
        self.shown: Dict[str, Any] = {}
        self.controls: Dict[str, str] = {}

    def read(self) -> List[Any]:
        self.controls = {c.id: f"{c.key} {c.title}" for c in self.am.controls()}
        return sorted(self.am.scan_sources(), key=lambda x: natural(x["name"]))

    def id_of(self, row: Any) -> str:
        return str(row["id"])

    def words(self, row: Any) -> str:
        return " ".join([row["name"], *(self.controls.get(c, "") for c in row["control_ids"])])

    def fits(self, row: Any) -> bool:
        return self.state.currentData() in ("ALL", row["state"])

    def cells(self, row: Any) -> List[Tuple[Any, str]]:
        name = row["name"] if row["state"] == "ACTIVE" else f"{row['name']} ({tr('retired')})"
        doubt = f" · {tr('look again')}" if row["doubts"] else ""
        return [(f"{row['newest'] or ''}{doubt}", "warn" if doubt else ""), (name, ""),
                *((n, COLOUR.get(severity, "") if n else "") for severity, n in row["open"].items()),
                (row["oldest"] or "", "")]

    def describe(self, row: Any) -> str:
        d = self.shown = self.am.scan_source(row["id"], 100)
        x, total = d["status"], sum(row["open"].values())
        out = [title_of(row["name"]), listing([
            (tr("Newest scan"), x["newest"]), (tr("Newest complete scan"), x["newest_complete"] or tr("none")),
            (tr("Notes"), x["notes"])]), *(noted(t, WARN) for t in dialogs.scan_doubts(x["doubts"])),
            heading(tr("What it is about")), *(wording(self.controls.get(c, c)) for c in x["control_ids"]),
            heading(tr("Open vulnerabilities"))]
        if total > len(d["vulnerabilities"]):
            out.append(noted(tr("The worst {n} of {total}", n=len(d["vulnerabilities"]), total=total)))
        for v in d["vulnerabilities"]:
            since = tr("since {day}", day=v.first_found) if v.dated else tr("since {day} or earlier", day=v.first_found)
            out += [wording(f"{v.title} ({v.host})"),
                    noted(", ".join(str(t) for t in (tr(SEVERITY[v.severity]), since, v.cve) if t))]
        if not total:
            out.append(noted(tr("None are open.")))
        out.append(heading(tr("Scans")))
        for s in reversed(d["scans"][-60:]):
            whole = tr("complete") if s.complete else tr("not complete")
            out += [noted(f"{s.scanned_on}: {s.filename} ({whole})".replace(":  (", ": ("), "#111827"),
                    noted(dialogs.scan_result(s.result))]
        return "".join(out)

    def show_chosen(self) -> None:
        super().show_chosen()
        x = self.chosen()
        if x is not None and self.buttons[0].isEnabled():
            self.buttons[0].setEnabled(x["state"] == "ACTIVE")
            self.buttons[1].setEnabled(bool(x["doubts"]))

    def confirm(self) -> None:
        self.ask(dialogs.ScanConfirmForm(self, self.am, self.shown["status"]))

    def scan(self, source: Optional[Dict[str, Any]]) -> None:
        made = self.ask(dialogs.ScanForm(self, self.am, source))
        if made is not None:
            self.choose(made["source_id"])

    def edit(self) -> None:
        self.ask(dialogs.ScanSourceForm(self, self.am, self.shown["source"]))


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
        self.items = Table([tr("Number"), tr("Title"), tr("Date or period")])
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
            names.update({o.id: o.title for o in self.am.objectives()})
            names.update({f.id: f.title for f in self.am.findings()})
            return self.am.overview(self.within.currentData()), names
        ok, found = guarded(self, read)
        self.board, self.names = found if ok else ({}, {})
        b: Dict[str, Any] = self.board
        for x in b.get("missing_periods", []):
            x["lacks"] = self.lacks(x["periods"])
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

    @staticmethod
    def lacks(missing: Sequence[Dict[str, Any]]) -> str:
        """The first of the periods, in short; the control's own page has them all, and where."""
        seen: Dict[str, Dict[str, Any]] = {}
        for x in sorted(missing, key=lambda x: (x["end"], x["start"])):
            seen.setdefault(x["period"], x)
        names = without_proof([{**x, "partly": False} for x in seen.values()])
        return ", ".join(names[:3]) + (" …" if len(names) > 3 else "")

    def _entry(self) -> Any:
        chosen = self.kinds.key()
        return next((x for x in ATTENTION if x[0] == chosen), None)

    def show_items(self) -> None:
        entry = self._entry()
        date = entry[3] if entry else ""
        rows = sorted(self.board.get(entry[0], []) if entry else [],
                      key=lambda x: (str(x[date] or "9999") if date else "",
                                     natural(x.get("key") or x.get("title") or "")))
        self.items.fill([[x.get("key"), x.get("title") or self.names.get(x["id"]), x.get(date) if date else None]
                         for x in rows], [x["id"] for x in rows])

    def open_chosen(self, *_: Any) -> None:
        entry, key = self._entry(), self.items.key()
        if entry is not None and key is not None:
            self.open_item.emit(entry[2], key)


# -- from a workbook ----------------------------------------------------------------------------------------------

ACTIONS = {"create": "New", "change": "Changed", "same": "As before", "skip": "Skipped", "error": "Cannot be used"}


class WorkbookPage(Page):
    """What each row of a workbook would become, and storing it. The subclasses say what kind of list it is."""
    kind: Any                                             # import_controls or import_findings
    needed: Tuple[str, ...]                               # the columns that must be there
    names: Dict[str, str]                                 # what the fields are called

    def __init__(self, am: AssuranceMesh, title: str, intro: str):
        super().__init__(am, title, intro)
        self.content: Optional[bytes] = None
        self.filename = ""
        self.sheet: Optional[sheets.Sheet] = None
        self.items: List[sheets.Item] = []
        self.file = label(tr("No file chosen"), "muted")
        self.pick = button(tr("Choose file…"), self.choose_file, primary=True)
        self.columns = button(tr("Choose columns…"), self.choose_columns)
        bar = QHBoxLayout()
        for w in (self.pick, self.columns):
            bar.addWidget(w)
        bar.addWidget(self.file, 1)
        self.body.addLayout(bar)
        self.form = QFormLayout()
        self.body.addLayout(self.form)
        self.offer_options()
        self.read_from = label("", "muted")
        self.body.addWidget(self.read_from)
        self.table = Table([tr("Row"), tr("What happens"), tr("Number"), tr("Title"), tr("Look at")], stretch=3)
        self.detail = QTextBrowser()
        self.detail.setOpenLinks(False)
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setSizes([420, 150])
        self.body.addWidget(split, 1)
        self.update_changed = QCheckBox()
        self.skip_errors = QCheckBox()
        self.reason = QLineEdit()
        self.reason.setPlaceholderText(self.why())
        self.summary = label()
        self.store_button = button(tr("Store"), self.store, primary=True)
        line = QHBoxLayout()
        line.addWidget(self.update_changed)
        line.addWidget(self.reason, 1)
        self.body.addLayout(line)
        self.body.addWidget(self.skip_errors)
        end = QHBoxLayout()
        end.addWidget(self.summary, 1)
        end.addWidget(self.store_button)
        self.body.addLayout(end)
        self.table.itemSelectionChanged.connect(self.show_detail)
        self.update_changed.toggled.connect(self.show_choices)
        self.skip_errors.toggled.connect(self.show_choices)
        self.reason.textChanged.connect(self.show_choices)

    def offer_options(self) -> None:
        """What a person says about the whole list, above the table."""
        raise NotImplementedError

    def options(self) -> Dict[str, Any]:
        raise NotImplementedError

    def why(self) -> str:
        """An example of a reason to change what is here."""
        raise NotImplementedError

    def counted(self, n: Dict[str, int]) -> str:
        raise NotImplementedError

    def stored(self, result: Dict[str, Any]) -> str:
        raise NotImplementedError

    def details(self, item: sheets.Item) -> List[str]:
        """All of a row that is new or as before."""
        raise NotImplementedError

    def shown(self, f: str, value: Any) -> str:
        raise NotImplementedError

    def forget(self) -> None:
        self.content, self.sheet, self.items = None, None, []
        self.file.setText(tr("No file chosen"))
        self.reason.clear()

    def refresh(self) -> None:
        self.preview()

    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose file…"), "", tr("Excel workbooks") + " (*.xlsx *.xlsm)")
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> None:
        ok, content = guarded(self, lambda: read_at_most(path, sheets.MAX_BYTES, "The workbook"))
        if not ok:
            return
        self.forget()
        self.content, self.filename = content, path
        self.file.setText(Path(path).name)
        self.read_sheet()

    def read_sheet(self, sheet: Optional[str] = None, columns: Optional[Dict[str, str]] = None) -> None:
        content = self.content
        if content is None:
            return
        ok, found = guarded(self, lambda: self.kind.read(content, self.filename, sheet, columns))
        self.sheet = found if ok else None
        self.update_changed.setChecked(False)
        self.skip_errors.setChecked(False)
        self.preview()

    def choose_columns(self) -> None:
        content = self.content
        if content is None:
            return
        ok, found = guarded(self, lambda: sheets.headers(content))
        if ok:
            form = dialogs.ColumnsForm(self, found, self.sheet.name if self.sheet else None,
                                       self.sheet.columns if self.sheet else {}, self.kind.FIELDS,
                                       self.needed, self.names)
            if form.exec():
                self.read_sheet(*form.result_value)

    def preview(self, *_: Any) -> None:
        sheet, self.items = self.sheet, []
        if sheet is not None:
            ok, items = guarded(self, lambda: self.kind.plan(self.am, sheet, **self.options()))
            self.items = items if ok else []
        self.columns.setEnabled(self.content is not None)
        self.read_from.setText("")
        if sheet is not None:
            text = tr("Sheet {sheet}, headers in row {row}. Read: {columns}.", sheet=sheet.name, row=sheet.header_row,
                      columns=", ".join(f"{tr(self.names[f])} ({h})" for f, h in sheet.columns.items()))
            if sheet.unused:
                text += " " + tr("Not read: {columns}.", columns=", ".join(sheet.unused))
            self.read_from.setText(text)
        colour = {"error": "bad", "change": "warn", "create": "good", "skip": "quiet", "same": "quiet"}
        self.table.fill([[i.row, tr(ACTIONS[i.action]), i.key, i.title, "; ".join(self.remarks(i))]
                         for i in self.items], [i.row for i in self.items],
                        {(n, 1): colour[i.action] for n, i in enumerate(self.items)})
        self.show_detail()
        self.show_choices()

    def remarks(self, i: sheets.Item) -> List[str]:
        changes = [tr("changes: {fields}", fields=", ".join(tr(self.names[f]) for f in i.changes))
                   ] if i.changes else []
        return [*(tr_message(x) for x in (*i.problems, *i.warnings)), *changes]

    def show_detail(self) -> None:
        item = next((i for i in self.items if i.row == self.table.key()), None)
        if item is None:
            self.detail.setHtml(noted(tr("Choose a row to see all of it.")) if self.items else "")
            return
        out = [noted(tr_message(x), "#b45309") for x in (*item.problems, *item.warnings)]
        for f, (old, new) in item.changes.items():
            out += [heading(tr(self.names[f])), noted(tr("Before: {value}", value=self.shown(f, old))),
                    wording(tr("Now: {value}", value=self.shown(f, new)))]
        if not item.changes:
            out += self.details(item)
        self.detail.setHtml("".join(out))

    def counts(self) -> Dict[str, int]:
        return {a: sum(1 for i in self.items if i.action == a) for a in ACTIONS}

    def show_choices(self, *_: Any) -> None:
        n = self.counts()
        self.update_changed.setVisible(n["change"] > 0)
        self.update_changed.setText(tr("Also store the {n} changed", n=n["change"]))
        self.reason.setVisible(n["change"] > 0 and self.update_changed.isChecked())
        self.skip_errors.setVisible(n["error"] > 0)
        self.skip_errors.setText(tr("Leave out the {n} rows that cannot be used", n=n["error"]))
        update = n["change"] > 0 and self.update_changed.isChecked()
        self.summary.setText(self.counted(n) if self.items else "")
        self.store_button.setEnabled(bool((n["create"] or update) and (not n["error"] or self.skip_errors.isChecked())
                                          and (not update or words_of(self.reason))))

    def store(self) -> None:
        sheet = self.sheet
        if sheet is None:
            return
        update = self.update_changed.isVisibleTo(self) and self.update_changed.isChecked()
        skip = self.skip_errors.isVisibleTo(self) and self.skip_errors.isChecked()
        ok, result = guarded(self, lambda: self.kind.apply(self.am, sheet, update=update,
                                                           reason=words_of(self.reason) if update else None,
                                                           skip_errors=skip, **self.options()))
        if ok:
            self.update_changed.setChecked(False)
            self.skip_errors.setChecked(False)
            self.changed.emit()
            self.preview()
            self.summary.setText(self.stored(result))


class ControlsImportPage(WorkbookPage):
    kind, needed, names = import_controls, ("key", "description"), dialogs.FIELD_NAMES

    def __init__(self, am: AssuranceMesh):
        super().__init__(am, tr("Controls from Excel"), tr(
            "Reads controls from a workbook. You see what every row becomes before anything is stored."))

    def offer_options(self) -> None:
        self.framework = QLineEdit()
        self.framework.setPlaceholderText(tr("e.g. ISO/IEC 27001:2022, when the references do not say it themselves"))
        self.framework.editingFinished.connect(self.preview)
        self.form.addRow(tr("Framework"), self.framework)

    def options(self) -> Dict[str, Any]:
        return {"framework": words_of(self.framework)}

    def why(self) -> str:
        return tr("Why they change, e.g. New control catalogue, version 1.3")

    def counted(self, n: Dict[str, int]) -> str:
        return tr("{create} new, {change} changed, {same} as before, {skip} without a description, "
                  "{error} that cannot be used", **n)

    def stored(self, result: Dict[str, Any]) -> str:
        return tr("Stored: {created} new, {changed} changed, {new_versions} with a new description. "
                  "{left_out} rows were left out.", **result)

    def details(self, item: sheets.Item) -> List[str]:
        if not item.fields.get("description"):
            return []
        refs = dialogs.reference_text(item.fields.get("framework_refs")).splitlines()
        return [heading(tr("What it does")), wording(item.fields["description"]),
                listing([(tr("References"), ", ".join(refs))])]

    def shown(self, f: str, value: Any) -> str:
        if value is None:
            return tr("nothing")
        if f == "framework_refs":
            return ", ".join(dialogs.reference_text(value).splitlines()) or tr("nothing")
        if f == "automated":
            return tr("Yes") if value else tr("No")
        names = {"kind": KIND, "frequency": FREQUENCY}.get(f)
        return tr(names[value]) if names else str(value)


class FindingsImportPage(WorkbookPage):
    kind, needed, names = import_findings, ("title",), dialogs.FINDING_NAMES

    def __init__(self, am: AssuranceMesh):
        super().__init__(am, tr("Findings from Excel"), tr(
            "Reads an auditor's or a tester's list of findings. You see what every row becomes before anything is "
            "stored. A finding that the list says is closed is stored as remedied, until someone names the evidence."))

    def offer_options(self) -> None:
        self.prefix, self.found_on = QLineEdit(), QLineEdit()
        self.prefix.setPlaceholderText(tr("says which list a number is from: AUD-2026 gives AUD-2026-1"))
        self.found_on.setPlaceholderText(tr("the date of the list, for rows that do not say when it was found"))
        self.source = choice(SOURCE, "EXTERNAL_AUDIT")
        self.report = QComboBox()
        self.grey = QCheckBox(tr("A grey row is a closed finding"))
        self.grey.setChecked(True)
        for name, field in ((tr("Prefix"), self.prefix), (tr("Found on"), self.found_on), (tr("Source"), self.source),
                            (tr("From the report"), self.report), ("", self.grey)):
            self.form.addRow(name, field)
        for line in (self.prefix, self.found_on):
            line.editingFinished.connect(self.preview)
        self.source.activated.connect(self.preview)
        self.report.activated.connect(self.preview)
        self.grey.toggled.connect(self.preview)

    def refresh(self) -> None:
        ok, reports = guarded(self, self.am.reports)
        chosen = self.report.currentData()
        self.report.clear()
        self.report.addItem(tr("No report"), None)
        for r in reports if ok else []:
            self.report.addItem(r.title, r.id)
        self.report.setCurrentIndex(max(0, self.report.findData(chosen)))
        self.controls = {c.id: f"{c.key} {c.title}" for c in self.am.controls()} if ok else {}
        super().refresh()

    def options(self) -> Dict[str, Any]:
        return {"prefix": words_of(self.prefix), "found_on": day_of(self.found_on, tr("Found on")),
                "source": self.source.currentData(), "report": self.report.currentData(),
                "grey_is_closed": self.grey.isChecked()}

    def why(self) -> str:
        return tr("Why they change, e.g. The auditor's list of March")

    def counted(self, n: Dict[str, int]) -> str:
        return tr("{create} new, {change} changed, {same} as before, {skip} without a title, "
                  "{error} that cannot be used", **n)

    def stored(self, result: Dict[str, Any]) -> str:
        return tr("Stored: {created} new, {changed} changed. {left_out} rows were left out.", **result)

    def details(self, item: sheets.Item) -> List[str]:
        rows = [(tr(self.names[f]), self.shown(f, item.fields[f])) for f in (
            "severity", "state", "control_id", "owner", "found_on", "due", "source") if item.fields.get(f)]
        return [wording(item.fields.get("description")), listing(rows)]

    def shown(self, f: str, value: Any) -> str:
        if value is None:
            return tr("nothing")
        if f == "control_id":
            return self.controls.get(value, str(value))
        names = {"severity": SEVERITY, "state": FINDING_STATE, "source": SOURCE}.get(f)
        return tr(names[value]) if names else str(value)


PAGES: Tuple[Tuple[str, str, Callable[[AssuranceMesh], Page]], ...] = (
    ("attention", "Needs attention", AttentionPage),
    ("control", "Controls", ControlsPage), ("objective", "Control objectives", ObjectivesPage),
    ("policy", "Policies", PoliciesPage), ("exception", "Policy exceptions", ExceptionsPage),
    ("rule", "Rules", RulesPage),
    ("finding", "Findings", FindingsPage), ("task", "Tasks", TasksPage),
    ("scan", "Vulnerability scans", ScansPage),
    ("report", "Reports", ReportsPage), ("evidence", "Evidence", EvidencePage),
    ("import", "Controls from Excel", ControlsImportPage),
    ("import_findings", "Findings from Excel", FindingsImportPage))
