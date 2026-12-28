"""The forms: a control and its descriptions, implementations, tests, assessments, control objectives, policies,
exceptions, findings, reports and evidence.
What a person concludes is never filled in for them."""

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from coremesh.errors import DomainError
from coremesh.files import read_at_most
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QWidget

from .. import import_report, read_scan, rules, sampling, scans
from ..service import AssuranceMesh
from .i18n import language, tr, tr_message
from .widgets import (
    ACCEPTANCE,
    COMPARISON,
    CONCLUSION,
    CONTROL_STATE,
    DATE_ORDER,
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
    REPORT_KIND,
    REPORT_TYPE,
    RESULT,
    RULE_KIND,
    SEVERITY,
    SOURCE,
    STATEMENT,
    TASK_DECISION,
    TASK_STATE,
    Form,
    Ticks,
    button,
    day_of,
    decimal_of,
    guarded,
    label,
    lines_of,
    natural,
    number_of,
    words_of,
)


def me(am: AssuranceMesh) -> str:
    return am.caller.actor or am.local_actor


def reference_text(refs: Optional[Iterable[Dict[str, Any]]]) -> str:
    return "\n".join(f"{r['framework']}:{r['version']}:{r['ref']}" for r in refs or [])


def references(lines: List[str]) -> List[Dict[str, str]]:
    """As on the command line: ISO/IEC 27001:2022:A.8.13. The service refuses one with a part missing."""
    out = []
    for line in lines:
        rest, _, ref = line.rpartition(":")
        framework, _, version = rest.rpartition(":")
        out.append({"framework": framework.strip(), "version": version.strip(), "ref": ref.strip()})
    return out


def changed(obj: Any, fields: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in fields.items() if v != getattr(obj, k)}


class ControlForm(Form):
    """A new control, or what is recorded about one. What it does is changed with DescriptionForm."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, control: Any = None):
        c = self.control = control
        super().__init__(parent, tr("Edit {key}", key=c.key) if c else tr("New control"))
        self.am = am
        if c is None:
            self.key = self.line(tr("Number"), None, tr("e.g. CTL-BACKUP-01"))
        self.title = self.line(tr("Title"), c.title if c else None)
        if c is None:
            self.description = self.words(tr("What it does"), None,
                                          tr("who does what, when, and what shows it was done"))
            self.objective = self.line(tr("Objective"))
        self.kind = self.pick(tr("Kind"), KIND, c.kind if c else "PREVENTIVE")
        self.frequency = self.pick(tr("How often"), FREQUENCY, c.frequency if c else None, tr("Not stated"))
        self.automated = QCheckBox(tr("It runs without a person"))
        self.automated.setChecked(bool(c and c.automated))
        self.form.addRow("", self.automated)
        self.owner = self.line(tr("Owner"), c.owner if c else None)
        self.refs = self.words(tr("Framework references"), reference_text(c.framework_refs if c else None),
                               tr("one on each line, e.g. ISO/IEC 27001:2022:A.8.13"), 60)
        if c is not None:
            self.state = self.pick(tr("State"), CONTROL_STATE, c.state)
        self.notes = self.words(tr("Notes"), c.notes if c else None, height=60)
        if c is not None:
            self.reason = self.line(tr("Why it changed"), None,
                                    tr("needed when how often it runs, or its state, is changed"))

    def save(self) -> Any:
        c = self.control
        fields = {"title": words_of(self.title) or "", "kind": self.kind.currentData(),
                  "frequency": self.frequency.currentData(), "automated": self.automated.isChecked(),
                  "owner": words_of(self.owner), "framework_refs": references(lines_of(self.refs)),
                  "notes": words_of(self.notes)}
        if c is None:
            return self.am.create_control(words_of(self.key) or "", fields.pop("title"),
                                          words_of(self.description) or "", words_of(self.objective), **fields)
        new = changed(c, {**fields, "state": self.state.currentData()})
        return self.am.update_control(c.id, words_of(self.reason), **new) if new else c


class DescriptionForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, control: Any, version: Any):
        super().__init__(parent, tr("New description of {key}", key=control.key), tr(
            "The earlier description is kept. What was concluded on it stays, and is shown as concluded on an earlier "
            "version."))
        self.am, self.control, self.version = am, control, version
        self.description = self.words(tr("What it does"), version.description, height=160)
        self.objective = self.line(tr("Objective"), version.objective)
        self.reason = self.line(tr("Why it changed"))

    def save(self) -> Any:
        text, objective = words_of(self.description) or "", words_of(self.objective)
        if text == self.version.description and objective == self.version.objective:
            raise ValueError(tr("The description is the same as before."))
        return self.am.revise_control(self.control.id, text, words_of(self.reason) or "", objective)


class ImplementationForm(Form):
    """Where the control is in place. The first list chooses a new one or one there is."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, control: Any, implementations: List[Any]):
        super().__init__(parent, tr("Where {key} is in place", key=control.key), tr(
            "That it is implemented somewhere does not say that it works: that is a conclusion of its own."))
        self.am, self.control = am, control
        self.known = {i.id: i for i in implementations}
        self.which = QComboBox()
        self.which.addItem(tr("A new place"), None)
        for i in implementations:
            self.which.addItem(i.scope, i.id)
        self.form.addRow(tr("Change"), self.which)
        self.scope = self.line(tr("Where"), None, tr("e.g. a service, a system or a supplier"))
        self.state = self.pick(tr("State"), IMPLEMENTATION_STATE)
        self.on = self.line(tr("Implemented on"), None, tr("a date, e.g. 2026-03-31"))
        self.environment = self.line(tr("Environment"), None, tr("e.g. Production"))
        self.function = self.line(tr("Function"))
        self.owner = self.line(tr("Owner"))
        self.operator = self.line(tr("Performed by"))
        self.assessor = self.line(tr("Assessed by"))
        self.description = self.words(tr("How"), height=60)
        self.reason = self.line(tr("Why it changed"), None,
                                tr("needed when what is in place, or since when, is changed"))
        self.which.currentIndexChanged.connect(self.show_chosen)

    def _fields(self) -> Dict[str, Any]:
        return {"scope": self.scope, "implemented_on": self.on, "environment": self.environment,
                "function": self.function, "owner": self.owner, "operator": self.operator, "assessor": self.assessor,
                "description": self.description}

    def show_chosen(self, *_: Any) -> None:
        i = self.known.get(self.which.currentData())
        for name, field in self._fields().items():
            value = getattr(i, name) if i else None
            text = "" if value is None else str(value)
            if isinstance(field, QLineEdit):
                field.setText(text)
            else:
                field.setPlainText(text)
        self.state.setCurrentIndex(self.state.findData(i.state if i else "PLANNED"))

    def save(self) -> Any:
        fields: Dict[str, Any] = {name: words_of(field) for name, field in self._fields().items()}
        fields.update(scope=fields["scope"] or "", implemented_on=day_of(self.on, tr("Implemented on")),
                      state=self.state.currentData())
        i = self.known.get(self.which.currentData())
        if i is None:
            return self.am.add_implementation(self.control.id, fields.pop("scope"), **fields)
        new = changed(i, fields)
        return self.am.update_implementation(i.id, words_of(self.reason), **new) if new else i


class _OfControl(Form):
    """What tests and assessments share: the dimension, the implementation, and evidence to tick."""
    am: AssuranceMesh
    control: Any
    evidence: Ticks

    def _where(self, implementations: List[Any]) -> None:
        self.implementation = QComboBox()
        self.implementation.addItem(tr("The control as a whole"), None)
        for i in implementations:
            self.implementation.addItem(i.scope, i.id)
        self.form.addRow(tr("Where"), self.implementation)

    def _offer_evidence(self, name: str) -> None:
        self.evidence = Ticks()
        self.form.addRow(name, self.evidence)
        self.form.addRow("", button(tr("Register evidence…"), self.register))
        offer_evidence(self.am, self.evidence, self.control.id)

    def register(self) -> None:
        form = EvidenceForm(self, self.am, [self.control.id])
        if form.exec():
            self.evidence.offer(form.result_value.title, form.result_value.id, ticked=True)


def offer_evidence(am: AssuranceMesh, ticks: Ticks, control_id: Optional[str]) -> None:
    """The control's evidence, and what is not linked to any control. Nothing is ticked."""
    for e in am.evidence():
        if control_id is None or not e.control_ids or control_id in e.control_ids:
            ticks.offer(f"{e.title} ({tr(EVIDENCE[am.evidence_state(e)])})", e.id)


SELECTION = {"RANDOM": "At random", "JUDGEMENT": "By judgement", "ALL": "All of them"}


def percent(share: float) -> str:
    text = f"{100 * share:.1f}".removesuffix(".0")
    return text.replace(".", ",") if language() == "da" else text


def sample_text(sample: int, exceptions: int, population: Optional[int], selection: Optional[str] = None,
                confidence: Optional[float] = None) -> str:
    """What a sample shows of them all, if it was picked at random."""
    if population is not None and sample == population:
        return tr("All of them were tested.")
    if selection == "JUDGEMENT":
        return tr("They were picked by judgement, so they say nothing certain about the others.")
    sure = confidence or sampling.CONFIDENCE
    most = sampling.what_it_shows(sample, exceptions, population, sure)["at_most"]
    if most > 0.5:
        return tr("So few were tested that they say little about the others: up to {most}% can be wrong.",
                  most=percent(most))
    return tr("If they were picked at random: with {sure}% confidence at most {most}% of them all are wrong.",
              sure=percent(sure), most=percent(most))


def share_of(field: Any, what: str) -> Optional[float]:
    """A percentage written in a field, as a share."""
    value = decimal_of(field, what)
    return None if value is None else value / 100


class TestForm(_OfControl):
    __test__ = False                          # not a test of pytest's

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, control: Any, implementations: List[Any]):
        super().__init__(parent, tr("Test of {key}", key=control.key), tr(
            "A test is not changed afterwards, and changes no conclusion: that is for you to assess."))
        self.am, self.control = am, control
        self.dimension = self.pick(tr("What was tested"), DIMENSION, "OPERATING_EFFECTIVENESS")
        self._where(implementations)
        self.method = self.pick(tr("Method"), METHOD, "INSPECTION")
        self.outcome = self.pick(tr("Result"), RESULT, everything=tr("Not chosen"))
        self.on = self.line(tr("Performed on"), None, tr("empty for today"))
        self.by = self.line(tr("Performed by"), me(am))
        self.start = self.line(tr("Covers from"), None, tr("a date, e.g. 2026-03-31"))
        self.end = self.line(tr("Covers to"))
        self.population = self.line(tr("Population"), None, tr("how many there were"))
        self.sample = self.line(tr("Sample"), None, tr("how many were tested"))
        self.exceptions = self.line(tr("Exceptions"), None, tr("how many were not as they should be"))
        self.selection = self.pick(tr("How they were picked"), SELECTION, everything=tr("Not said"))
        self.tolerable, self.confidence = self._pair(
            tr("Tolerable and confidence, %"), None, tr("share that may be wrong, e.g. 5"), None, tr("e.g. 95"))
        self.expected = self.line(tr("Expected exceptions"), None, tr("when the sample was planned"))
        self.list = self.line(tr("Picked from"), None, tr("the list or system that shows them all"))
        self.shows = QLabel()
        self.shows.setWordWrap(True)
        self.form.addRow("", self.shows)
        for field in (self.population, self.sample, self.exceptions, self.tolerable, self.confidence, self.expected):
            field.textChanged.connect(self.show_sample)
        self.selection.currentIndexChanged.connect(self.show_sample)
        self.show_sample()
        self.description = self.words(tr("What was done"), height=60)
        self._offer_evidence(tr("Evidence"))

    def show_sample(self, *_: Any) -> None:
        """How many to test, and what the sample shows. Nothing is filled in, and no result is chosen."""
        try:
            population, sample = (number_of(f, "") or None for f in (self.population, self.sample))
            found = number_of(self.exceptions, "") or 0
            sure = share_of(self.confidence, "") or sampling.CONFIDENCE
            tolerable = share_of(self.tolerable, "") or sampling.TOLERABLE
            expected = number_of(self.expected, "") or 0
            said = sample_text(sample, found, population, self.selection.currentData(), sure) if sample else tr(
                "Test {n} picked at random: with at most {expected} exceptions they show, with {sure}% confidence, "
                "that fewer than {tolerable}% of them all are wrong.", expected=expected, sure=percent(sure),
                tolerable=percent(tolerable), n=sampling.sample_size(tolerable, sure, population, expected)["sample"])
        except (ValueError, OverflowError, DomainError):      # not finished, or not possible: save says why
            said = ""
        self.shows.setText(said)

    def save(self) -> Any:
        if self.outcome.currentData() is None:
            raise ValueError(tr("Choose the result."))
        return self.am.record_test(
            self.control.id, self.method.currentData(), self.outcome.currentData(), words_of(self.by) or "",
            implementation_id=self.implementation.currentData(), dimension=self.dimension.currentData(),
            performed_on=day_of(self.on, tr("Performed on")), sample_size=number_of(self.sample, tr("Sample")),
            population=number_of(self.population, tr("Population")),
            exceptions=number_of(self.exceptions, tr("Exceptions")) or 0,
            period_start=day_of(self.start, tr("Covers from")), period_end=day_of(self.end, tr("Covers to")),
            description=words_of(self.description), evidence_ids=self.evidence.ticked(),
            selection=self.selection.currentData(),
            tolerable=share_of(self.tolerable, tr("Tolerable and confidence, %")),
            confidence=share_of(self.confidence, tr("Tolerable and confidence, %")),
            expected_exceptions=number_of(self.expected, tr("Expected exceptions")),
            population_source=words_of(self.list))


class AssessmentForm(_OfControl):
    """A person's conclusion on one dimension. What it rests on is ticked by hand, also when there was one before."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, control: Any, implementations: List[Any],
                 tests: List[Any]):
        super().__init__(parent, tr("Assess {key}", key=control.key), tr(
            "Design, implementation and operating effectiveness are concluded apart. Operating effectiveness must "
            "rest on tests or evidence, and comes after the implementation."))
        self.am, self.control = am, control
        self.dimension = self.pick(tr("What is assessed"), DIMENSION)
        self._where(implementations)
        self.conclusion = self.pick(tr("Conclusion"), CONCLUSION)
        self.why = self.words(tr("Why"), height=60)
        self.statement = self.pick(tr("It is a"), STATEMENT)
        self.tests = Ticks(70)
        for t in sorted(tests, key=lambda t: t.performed_on, reverse=True):
            self.tests.offer(f"{t.performed_on} {tr(METHOD[t.method])}: {tr(RESULT[t.result])}", t.id)
        self.form.addRow(tr("Rests on tests"), self.tests)
        self._offer_evidence(tr("Rests on evidence"))
        self.evidence.setMinimumHeight(70)
        self.limits = self.line(tr("Limitations"))
        self.start = self.line(tr("Covers from"), None, tr("a date, e.g. 2026-03-31"))
        self.end = self.line(tr("Covers to"))
        self.by = self.line(tr("Assessed by"), me(am))
        self.review_by = self.line(tr("Assess again by"))

    def save(self) -> Any:
        return self.am.assess(
            self.control.id, self.dimension.currentData(), self.conclusion.currentData(), words_of(self.why) or "",
            words_of(self.by) or "", implementation_id=self.implementation.currentData(),
            statement=self.statement.currentData(), limitations=words_of(self.limits),
            test_ids=self.tests.ticked(), evidence_ids=self.evidence.ticked(),
            period_start=day_of(self.start, tr("Covers from")), period_end=day_of(self.end, tr("Covers to")),
            review_by=day_of(self.review_by, tr("Assess again by")))


# -- control objectives ----------------------------------------------------------------------------------------

def amount(value: float, unit: Optional[str] = None) -> str:
    return f"{value:.10g}" + (f" {unit}" if unit else "")


def target_text(v: Any) -> str:
    """A version's or a status's target: At least 99.5 %."""
    comparison, target, unit = ((v["comparison"], v["target"], v["unit"]) if isinstance(v, dict)
                                else (v.comparison, v.target, v.unit))
    return f"{tr(COMPARISON[comparison])} {amount(target, unit)}"


class _Target(Form):
    """What an objective says and how it is measured, new or as it was."""

    def _target(self, v: Any = None) -> None:
        self.statement = self.words(tr("What must be achieved"), v.statement if v else None, height=60)
        self.measure = self.words(tr("What is measured"), v.measure if v else None,
                                  tr("e.g. the share of backups that were restored without errors in the quarter"), 60)
        self.comparison = self.pick(tr("The target is"), COMPARISON, v.comparison if v else "AT_LEAST")
        self.target = self.line(tr("Target"), amount(v.target) if v else None, tr("a number, e.g. 99.5"))
        self.unit = self.line(tr("Unit"), v.unit if v else None, tr("e.g. %, days or hours"))

    def _said(self) -> Dict[str, Any]:
        target = decimal_of(self.target, tr("Target"))
        if target is None:
            raise ValueError(tr("Give the target as a number."))
        return {"statement": words_of(self.statement) or "", "measure": words_of(self.measure) or "",
                "comparison": self.comparison.currentData(), "target": target, "unit": words_of(self.unit)}


class ObjectiveForm(_Target):
    """A new control objective, or what is recorded about one. Its target is changed with TargetForm."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, objective: Any = None):
        o = self.objective = objective
        super().__init__(parent, tr("Edit {key}", key=o.key) if o else tr("New control objective"))
        self.am = am
        if o is None:
            self.key = self.line(tr("Number"), None, tr("e.g. OBJ-BACKUP"))
        self.title = self.line(tr("Title"), o.title if o else None)
        if o is None:
            self._target()
        self.owner = self.line(tr("Responsible"), o.owner if o else None)
        self.refs = self.words(tr("Provisions"), reference_text(o.provisions if o else None),
                               tr("one on each line, e.g. DORA:2022/2554:Art. 12"), 60)
        self.controls = Ticks()
        mine = set((o.control_ids if o else None) or [])
        for c in sorted(am.controls(), key=lambda c: natural(c.key)):
            if c.state == "ACTIVE" or c.id in mine:
                self.controls.offer(f"{c.key} {c.title}", c.id, ticked=c.id in mine)
        self.form.addRow(tr("Controls that serve it"), self.controls)
        if o is not None:
            self.state = self.pick(tr("State"), CONTROL_STATE, o.state)
        self.notes = self.words(tr("Notes"), o.notes if o else None, height=60)

    def save(self) -> Any:
        o = self.objective
        fields: Dict[str, Any] = {
                  "title": words_of(self.title) or "", "owner": words_of(self.owner),
                  "provisions": references(lines_of(self.refs)), "control_ids": self.controls.ticked(),
                  "notes": words_of(self.notes)}
        if o is None:
            return self.am.create_objective(words_of(self.key) or "", fields.pop("title"), **self._said(), **fields)
        if set(fields["control_ids"]) == set(o.control_ids or []):
            fields["control_ids"] = o.control_ids
        new = changed(o, {**fields, "state": self.state.currentData()})
        return self.am.update_objective(o.id, **new) if new else o


class TargetForm(_Target):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, objective: Any, version: Any):
        super().__init__(parent, tr("New target for {key}", key=objective.key), tr(
            "The earlier target is kept. What was measured and concluded on it stays, and is shown as being on an "
            "earlier version."))
        self.am, self.objective, self.version = am, objective, version
        self._target(version)
        self.reason = self.line(tr("Why it changed"))

    def save(self) -> Any:
        said = self._said()
        if not changed(self.version, said):
            raise ValueError(tr("The target is the same as before."))
        return self.am.revise_objective(self.objective.id, words_of(self.reason) or "", **said)


class MeasurementForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, objective: Any, version: Any):
        super().__init__(parent, tr("Measurement of {key}", key=objective.key), tr(
            "A measurement is not changed afterwards, and does not conclude that the objective is met: that is for you "
            "to assess."))
        self.am, self.objective = am, objective
        self.form.addRow(tr("What is measured"), label(version.measure))
        self.form.addRow(tr("Target"), label(target_text(version)))
        self.value = self.line(tr("Measured"), None, tr("a number, e.g. 99.5"))
        self.start = self.line(tr("Covers from"), None, tr("a date, e.g. 2026-03-31"))
        self.end = self.line(tr("Covers to"))
        self.by = self.line(tr("Measured by"), me(am))
        self.on = self.line(tr("Measured on"), None, tr("empty for today"))
        self.note = self.words(tr("Note"), height=60)
        self.evidence = Ticks()
        self.form.addRow(tr("Evidence that shows it"), self.evidence)
        offer_objective_evidence(am, self.evidence, objective)
        self.form.addRow("", button(tr("Register evidence…"), self.register))

    def register(self) -> None:
        form = EvidenceForm(self, self.am, self.objective.control_ids or [])
        if form.exec():
            self.evidence.offer(form.result_value.title, form.result_value.id, ticked=True)

    def save(self) -> Any:
        value = decimal_of(self.value, tr("Measured"))
        if value is None:
            raise ValueError(tr("Give what was measured as a number."))
        return self.am.record_measurement(
            self.objective.id, value, words_of(self.by) or "", period_start=day_of(self.start, tr("Covers from")),
            period_end=day_of(self.end, tr("Covers to")), measured_on=day_of(self.on, tr("Measured on")),
            note=words_of(self.note), evidence_ids=self.evidence.ticked())


def offer_objective_evidence(am: AssuranceMesh, ticks: Ticks, objective: Any) -> None:
    """The evidence of its controls, and what is not linked to any control. Nothing is ticked."""
    for e in am.evidence():
        if not e.control_ids or set(e.control_ids) & set(objective.control_ids or []):
            ticks.offer(f"{e.title} ({tr(EVIDENCE[am.evidence_state(e)])})", e.id)


class ObjectiveAssessmentForm(Form):
    """A person's conclusion on the objective. Neither it nor what it rests on is suggested."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, objective: Any, shown: Dict[str, Any]):
        super().__init__(parent, tr("Assess {key}", key=objective.key), tr(
            "Whether the objective is met is your conclusion. Neither a measurement that reaches the target nor "
            "controls that work decide it."))
        self.am, self.objective = am, objective
        self.conclusion = self.pick(tr("Conclusion"), {k: v for k, v in OBJECTIVE.items() if k != "NOT_ASSESSED"},
                                    everything=tr("Not chosen"))
        self.why = self.words(tr("Why"), height=60)
        self.measurements = Ticks(70)
        for m in reversed(shown["measurements"]):
            unit = next(v.unit for v in shown["versions"] if v.id == m.version_id)
            self.measurements.offer(f"{m.period_end or m.measured_on}: {amount(m.value, unit)}", m.id)
        self.form.addRow(tr("Rests on measurements"), self.measurements)
        self.evidence = Ticks(70)
        self.form.addRow(tr("Rests on evidence"), self.evidence)
        offer_objective_evidence(am, self.evidence, objective)
        self.limits = self.line(tr("Limitations"))
        self.by = self.line(tr("Assessed by"), me(am))
        self.review_by = self.line(tr("Assess again by"), None, tr("a date, e.g. 2026-03-31"))

    def save(self) -> Any:
        if self.conclusion.currentData() is None:
            raise ValueError(tr("Choose the conclusion."))
        return self.am.assess_objective(
            self.objective.id, self.conclusion.currentData(), words_of(self.why) or "", words_of(self.by) or "",
            limitations=words_of(self.limits), measurement_ids=self.measurements.ticked(),
            evidence_ids=self.evidence.ticked(), review_by=day_of(self.review_by, tr("Assess again by")))


class FindingForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, finding: Any = None,
                 control_id: Optional[str] = None):
        f = self.finding = finding
        super().__init__(parent, tr("Edit {key}", key=f.key) if f else tr("New finding"))
        self.am = am
        if f is None:
            self.key = self.line(tr("Number"), None, tr("e.g. F-2026-01"))
        self.title = self.line(tr("Title"), f.title if f else None)
        self.description = self.words(tr("Description"), f.description if f else None)
        self.control = QComboBox()
        self.control.addItem(tr("No control"), None)
        for c in sorted(am.controls(), key=lambda c: natural(c.key)):
            self.control.addItem(f"{c.key} {c.title}", c.id)
        self.control.setCurrentIndex(max(0, self.control.findData(f.control_id if f else control_id)))
        self.form.addRow(tr("Control"), self.control)
        self.severity = self.pick(tr("Severity"), SEVERITY, f.severity if f else "MEDIUM")
        self.source = self.pick(tr("Source"), SOURCE, f.source if f else "CONTROL_TEST")
        self.owner = self.line(tr("Owner"), f.owner if f else None)
        self.found = self.line(tr("Found on"), f.found_on if f else None, tr("empty for today"))
        self.due = self.line(tr("Deadline"), f.due if f else None, tr("a date, e.g. 2026-03-31"))
        if f is not None:
            self.reason = self.line(tr("Why it changed"), None, tr(
                "needed when the deadline is changed, or it is made less severe or found later"))

    def save(self) -> Any:
        fields = {"title": words_of(self.title) or "", "description": words_of(self.description),
                  "control_id": self.control.currentData(), "severity": self.severity.currentData(),
                  "source": self.source.currentData(), "owner": words_of(self.owner),
                  "due": day_of(self.due, tr("Deadline"))}
        found, f = day_of(self.found, tr("Found on")), self.finding
        if found:
            fields["found_on"] = found
        if f is None:
            return self.am.create_finding(words_of(self.key) or "", fields.pop("title"), **fields)
        new = changed(f, fields)
        if "control_id" in new:                # they were of the control it was on before
            new.update(implementation_id=None, test_id=None)
        return self.am.update_finding(f.id, words_of(self.reason), **new) if new else f


class FindingStateForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, finding: Any):
        super().__init__(parent, tr("State of {key}", key=finding.key), tr(
            "Verified and closed need evidence. An accepted risk is recorded here; the decision is made elsewhere."))
        self.am, self.finding = am, finding
        self.state = self.pick(tr("State"), FINDING_STATE, finding.state)
        self.reason = self.line(tr("Why"), None, tr("needed when a closed finding is reopened"))
        self.evidence = Ticks()
        self.form.addRow(tr("Evidence"), self.evidence)
        self.form.addRow("", button(tr("Register evidence…"), self.register))
        offer_evidence(am, self.evidence, finding.control_id)
        a = finding.acceptance or {}
        self.kind = self.pick(tr("Accepted by whom"), ACCEPTANCE, a.get("kind"))
        self.decided_by = self.line(tr("Decided by"), a.get("decided_by"))
        self.decided_on = self.line(tr("Decided on"), a.get("decided_on"), tr("a date, e.g. 2026-03-31"))
        self.until = self.line(tr("Accepted until"), a.get("until"))
        self.justification = self.words(tr("Justification"), a.get("justification"), height=60)
        self.state.currentIndexChanged.connect(self.show_acceptance)
        self.show_acceptance()

    def show_acceptance(self, *_: Any) -> None:
        for field in (self.kind, self.decided_by, self.decided_on, self.until, self.justification):
            self.form.setRowVisible(field, self.state.currentData() == "RISK_ACCEPTED")

    def register(self) -> None:
        form = EvidenceForm(self, self.am, [self.finding.control_id] if self.finding.control_id else [])
        if form.exec():
            self.evidence.offer(form.result_value.title, form.result_value.id, ticked=True)

    def save(self) -> Any:
        acceptance = None
        if self.state.currentData() == "RISK_ACCEPTED":
            on, until = day_of(self.decided_on, tr("Decided on")), day_of(self.until, tr("Accepted until"))
            by, why = words_of(self.decided_by), words_of(self.justification)
            if not (on and until and by and why):
                raise ValueError(tr("Say who accepted the risk, when, until when and why."))
            acceptance = {"decided_by": by, "decided_on": str(on), "until": str(until), "justification": why,
                          "kind": self.kind.currentData(), "scope": (self.finding.acceptance or {}).get("scope")}
        return self.am.set_finding_state(self.finding.id, self.state.currentData(), words_of(self.reason),
                                         self.evidence.ticked(), acceptance)


class TaskForm(Form):
    """What is to be done about a finding, by whom and when."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, task: Any = None,
                 finding_id: Optional[str] = None):
        x = self.task = task
        t = x["task"] if x else None
        super().__init__(parent, tr("Edit {key}", key=x["key"]) if x else tr("New task"), tr(
            "If a task that was done gets another wording, it must be done and approved again."))
        self.am = am
        if x is None:
            self.finding = QComboBox()
            for f in sorted(am.findings(), key=lambda f: natural(f.key)):
                if f.state not in ("VERIFIED", "CLOSED"):
                    self.finding.addItem(f"{f.key} {f.title}", f.id)
            self.finding.setCurrentIndex(max(0, self.finding.findData(finding_id)))
            self.form.addRow(tr("Finding"), self.finding)
        self.what = self.words(tr("What is to be done"), t.what if t else None)
        self.owner = self.line(tr("Responsible"), t.owner if t else None)
        self.due = self.line(tr("Deadline"), t.due if t else None, tr("a date, e.g. 2026-03-31"))
        if t is not None:
            self.reason = self.line(tr("Why it changed"), None,
                                    tr("needed when the deadline, or a task that was done, is changed"))

    def save(self) -> Any:
        fields: Dict[str, Any] = {"what": words_of(self.what) or "", "owner": words_of(self.owner),
                  "due": day_of(self.due, tr("Deadline"))}
        if self.task is None:
            if self.finding.currentData() is None:
                raise ValueError(tr("A task belongs to a finding that is not finished. There is none."))
            return self.am.create_task(self.finding.currentData(), **fields)
        t = self.task["task"]
        new = changed(t, fields)
        return self.am.update_task(t.id, words_of(self.reason), **new) if new else t


class TaskStateForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, task: Dict[str, Any], control_id: Optional[str]):
        t = self.task = task["task"]
        super().__init__(parent, tr("State of {key}", key=task["key"]), tr(
            "Done says who did it, and what was done. Someone else then approves it."))
        self.am, self.control_id = am, control_id
        states = {k: TASK_STATE[k] for k in ("OPEN", "IN_PROGRESS", "DONE", "CANCELLED")}
        self.state = self.pick(tr("State"), states, "DONE" if t.state in ("OPEN", "IN_PROGRESS") else "IN_PROGRESS")
        self.reason = self.line(tr("Why"), None, tr("needed when it is cancelled, or was done"))
        self.done_by = self.line(tr("Done by"), t.owner or me(am))
        self.done_on = self.line(tr("Done on"), None, tr("empty for today"))
        self.outcome = self.words(tr("What was done"), t.outcome if t.state != "CANCELLED" else None)
        self.evidence = Ticks()
        self.form.addRow(tr("Evidence"), self.evidence)
        self.more = button(tr("Register evidence…"), self.register)
        self.form.addRow("", self.more)
        offer_evidence(am, self.evidence, control_id)
        self.state.currentIndexChanged.connect(self.show_fields)
        self.show_fields()

    def show_fields(self, *_: Any) -> None:
        done = self.state.currentData() == "DONE"
        self.form.setRowVisible(self.reason, not done)
        for field in (self.done_by, self.done_on, self.outcome, self.evidence, self.more):
            self.form.setRowVisible(field, done)

    def register(self) -> None:
        form = EvidenceForm(self, self.am, [self.control_id] if self.control_id else [])
        if form.exec():
            self.evidence.offer(form.result_value.title, form.result_value.id, ticked=True)

    def save(self) -> Any:
        if self.state.currentData() != "DONE":
            return self.am.set_task_state(self.task.id, self.state.currentData(), words_of(self.reason))
        return self.am.report_task(self.task.id, words_of(self.done_by) or "", words_of(self.outcome) or "",
                                   self.evidence.ticked(), day_of(self.done_on, tr("Done on")))


class RuleForm(Form):
    """A new rule, or what is recorded about one, or with `version` new limits for it."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, rule: Any = None, version: Any = None):
        r, v = self.rule, self.version = rule, version
        name = (tr("New limits for {key}", key=r.key) if v else tr("Edit {key}", key=r.key)) if r else tr("New rule")
        super().__init__(
            parent, name,
            tr("The earlier limits are kept, with what the rule answered on them.") if v else "" if r else tr(
                "The program works out whether a rule is met from what is recorded. When that is missing or too old, "
                "the answer is unknown. Nothing else is changed by it."))
        self.am = am
        if r is None:
            self.key = self.line(tr("Number"), None, tr("e.g. RULE-PATCH-01"))
        if v is None:
            self.title = self.line(tr("Title"), r.title if r else None)
        if r is None:
            self.kind = self.pick(tr("What is checked"), RULE_KIND)
            self.kind.currentIndexChanged.connect(self.show_fields)
        if r is None or v:
            self._limits(v)
        if v is None:
            self.owner = self.line(tr("Responsible"), r.owner if r else None,
                                   tr("who looks into it when it is not met"))
            self.why = self.words(tr("What it is there for"), r.why if r else None, height=50)
        if r is not None and v is None:
            self.state = self.pick(tr("State"), CONTROL_STATE, r.state)
        if r is not None:
            self.reason = self.line(tr("Why it changed") if v else tr("Why"), None,
                                    "" if v else tr("needed when it is retired or taken up again"))
        if v is None:
            self.notes = self.words(tr("Notes"), r.notes if r else None, height=50)

    def _limits(self, v: Any) -> None:
        self.severity = self.pick(tr("This severity or worse"), SEVERITY, (v.severity if v else None) or "CRITICAL")
        self.days = self.line(tr("At most this many days"), v.days if v else None, tr("a whole number, e.g. 14"))
        self.fresh = self.line(tr("Someone must have looked within days"), v.fresh_days if v else None,
                               tr("else the answer is unknown, e.g. 31"))
        self.controls = control_ticks(self.am, v.control_ids if v else [])
        self.form.addRow(tr("Controls it is about"), self.controls)
        self.objective = QComboBox()
        self.objective.addItem(tr("Choose"), None)
        for o in sorted(self.am.objectives(), key=lambda o: natural(o.key)):
            if o.state == "ACTIVE" or (v and v.objective_id == o.id):
                self.objective.addItem(f"{o.key} {o.title}", o.id)
        self.objective.setCurrentIndex(max(0, self.objective.findData(v.objective_id if v else None)))
        self.form.addRow(tr("Control objective"), self.objective)
        self.show_fields()

    def show_fields(self, *_: Any) -> None:
        """Only what this kind of rule uses."""
        kind = self.rule.kind if self.rule else self.kind.currentData()
        for field, used in ((self.severity, kind in rules.LOOKS), (self.fresh, kind in rules.LOOKS),
                            (self.controls, kind != "OBJECTIVE_TARGET"), (self.objective, kind == "OBJECTIVE_TARGET")):
            self.form.setRowVisible(field, used)

    def _said(self, kind: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {"days": number_of(self.days, tr("At most this many days"))}
        if kind == "OBJECTIVE_TARGET":
            return {**out, "objective_id": self.objective.currentData()}
        out["control_ids"] = self.controls.ticked()
        if kind in rules.LOOKS:
            out.update(severity=self.severity.currentData(),
                       fresh_days=number_of(self.fresh, tr("Someone must have looked within days")))
        return out

    def save(self) -> Any:
        r, v = self.rule, self.version
        if v is not None:
            said = self._said(r.kind)
            if set(said.get("control_ids", [])) == set(v.control_ids or []):
                said.pop("control_ids", None)
            if not changed(v, said):
                raise ValueError(tr("The limits are the same as before."))
            self.am.revise_rule(r.id, words_of(self.reason) or "", **said)
            return r
        fields: Dict[str, Any] = {
            "title": words_of(self.title) or "", "owner": words_of(self.owner) or "", "why": words_of(self.why),
            "notes": words_of(self.notes)}
        if r is None:
            kind = self.kind.currentData()
            said = self._said(kind)
            return self.am.create_rule(words_of(self.key) or "", fields.pop("title") or "", kind,
                                       fields.pop("owner") or "", said.pop("days"), **said, **fields)
        new = changed(r, {**fields, "state": self.state.currentData()})
        return self.am.update_rule(r.id, words_of(self.reason), **new) if new else r


class ScanForm(Form):
    """An export from a scanner. What it would change is shown before it is stored."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, source: Optional[Dict[str, Any]] = None):
        super().__init__(parent, tr("New scan"), tr(
            "A CSV or Excel export with a host, a vulnerability and a severity in each row, from Qualys, Nessus, "
            "OpenVAS, Defender or another scanner. The file is not kept, only its name and checksum."))
        self.am = am
        self.scan: Optional[read_scan.ScanFile] = None
        self.path = ""
        self.sources = {x["name"]: x for x in am.scan_sources() if x["state"] == "ACTIVE"}
        self.file = label(tr("No file chosen"), "muted")
        line = QHBoxLayout()
        line.addWidget(button(tr("Choose file…"), self.choose_file))
        line.addWidget(self.file, 1)
        self.form.addRow(tr("File"), line)
        self.source = QComboBox()
        self.source.setEditable(True)
        self.source.addItems(sorted(self.sources, key=natural))
        self.source.setCurrentText(source["name"] if source else "")
        written = self.source.lineEdit()
        if written is not None:
            written.setPlaceholderText(tr("the same name each time, e.g. Nessus, operation"))
        self.form.addRow(tr("Which scan it is"), self.source)
        self.day = self.line(tr("Scanned on"), None, tr("a date, e.g. 2026-03-31"))
        self.order = self.pick(tr("03/04/2026 in the file"), DATE_ORDER, everything=tr("Read from the file"))
        self.complete = QCheckBox(tr("It covered everything that this scan covers: what is no longer in the file is "
                                     "fixed"))
        self.form.addRow("", self.complete)
        self.controls = control_ticks(am, source["control_ids"] if source else [])
        self.form.addRow(tr("Controls it is about"), self.controls)
        self.said = label("", "muted")
        self.form.addRow(tr("What happens"), self.said)
        self.source.currentTextChanged.connect(self.known_source)
        self.source.currentTextChanged.connect(self.preview)
        self.day.editingFinished.connect(self.preview)
        self.order.currentIndexChanged.connect(self.read_file)
        self.complete.toggled.connect(self.preview)
        self.controls.itemChanged.connect(self.preview)
        self.preview()

    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr("Choose file…"), "", tr("Scans") + " (*.csv *.txt *.tsv *.xlsx)")
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> None:
        self.path = path
        self.file.setText(Path(path).name)
        self.read_file()

    def read_file(self, *_: Any) -> None:
        self.scan = None
        if self.path:
            ok, found = guarded(self, lambda: read_scan.read(
                read_at_most(self.path, read_scan.MAX_BYTES), self.path, self.order.currentData()))
            self.scan = found if ok else None
        self.preview()

    def known_source(self, name: str) -> None:
        """The controls of a scan that is here already."""
        if name in self.sources:
            mine = set(self.sources[name]["control_ids"])
            self.controls.blockSignals(True)
            for i in range(self.controls.count()):
                item = self.controls.item(i)
                item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole) in mine
                                   else Qt.CheckState.Unchecked)
            self.controls.blockSignals(False)

    def preview(self, *_: Any) -> None:
        """What storing it would do, or why it cannot be stored yet."""
        self.save_button.setEnabled(False)
        if self.scan is None:
            self.said.setText(tr("Choose a file to see what it would change."))
            return
        try:
            x = self.am.plan_scan(*self._said()[0], **self._said()[1])
        except (DomainError, ValueError) as e:
            self.said.setText(tr_message(str(e)))
            return
        self.said.setText("\n".join([scan_result(x), *(f"• {scan_note(n)}" for n in x["notes"])]))
        self.save_button.setEnabled(True)

    def _said(self) -> Tuple[Tuple[Any, ...], Dict[str, Any]]:
        return ((self.scan, self.source.currentText(), day_of(self.day, tr("Scanned on"))),
                {"complete": self.complete.isChecked(), "control_ids": self.controls.ticked()})

    def save(self) -> Any:
        if self.scan is None:
            raise ValueError(tr("Choose a file to see what it would change."))
        args, more = self._said()
        return self.am.store_scan(*args, **more)


def scan_result(x: Dict[str, Any]) -> str:
    return tr("{new} new, {reopened} came back, {still_open} still open, {fixed} fixed.", **{
        k: x[k] for k in ("new", "reopened", "still_open", "fixed")})


def scan_note(note: Dict[str, Any]) -> str:
    return tr(scans.NOTES[note["code"]], **{k: v for k, v in note.items() if k not in ("code", "text")})


def scan_doubts(doubts: Optional[Dict[str, Any]]) -> List[str]:
    """What waits for someone to confirm it, in words."""
    hosts, empty = (doubts or {}).get("hosts") or {}, (doubts or {}).get("empty")
    out = []
    if hosts:
        out.append(tr("Not in a complete scan, {day}: {hosts}. Are they gone, or were they not scanned? No rule about "
                      "vulnerabilities is met until they are seen again or someone confirms it.",
                      day=min(hosts.values()), hosts=", ".join(sorted(hosts)[:20])
                      + (f" (+{len(hosts) - 20})" if len(hosts) > 20 else "")))
    if empty:
        out.append(tr("The complete scan of {day} had nothing in it. No rule about vulnerabilities is met until a scan "
                      "has something in it or someone confirms that it is right.", day=empty))
    return out


class ScanConfirmForm(Form):
    """Someone has looked into what a complete scan did not have."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, status: Dict[str, Any]):
        super().__init__(parent, tr("Confirm what is gone"), " ".join(scan_doubts(status["doubts"])))
        self.am, self.status = am, status
        self.reason = self.line(tr("How you know"), None, tr("e.g. that the servers were taken down"))

    def save(self) -> Any:
        return self.am.confirm_scan(self.status["id"], words_of(self.reason) or "")


class ScanSourceForm(Form):
    """What is recorded about a scan that is made again and again."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, source: Any):
        super().__init__(parent, tr("Edit {key}", key=source.name))
        self.am, self.source = am, source
        self.name = self.line(tr("Name"), source.name)
        self.controls = control_ticks(am, source.control_ids)
        self.form.addRow(tr("Controls it is about"), self.controls)
        self.state = self.pick(tr("State"), CONTROL_STATE, source.state)
        self.reason = self.line(tr("Why"), None, tr("needed when it is retired or taken up again"))
        self.notes = self.words(tr("Notes"), source.notes, height=50)

    def save(self) -> Any:
        new = changed(self.source, {"name": words_of(self.name) or "", "state": self.state.currentData(),
                                    "notes": words_of(self.notes)})
        if set(self.controls.ticked()) != set(self.source.control_ids):
            new["control_ids"] = self.controls.ticked()
        return self.am.update_scan_source(self.source.id, words_of(self.reason), **new) if new else self.source


class PolicyForm(Form):
    """A new policy with its first version, or what is recorded about one. What it requires: PolicyVersionForm."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, policy: Any = None):
        p = self.policy = policy
        super().__init__(parent, tr("Edit {key}", key=p.key) if p else tr("New policy"), "" if p else tr(
            "The text itself stays where you keep such documents. The policy is in force when someone else than the "
            "author has approved it."))
        self.am = am
        if p is None:
            self.key = self.line(tr("Number"), None, tr("e.g. POL-ACCESS"))
        self.title = self.line(tr("Title"), p.title if p else None)
        self.owner = self.line(tr("Responsible"), p.owner if p else None)
        if p is None:
            self.requires = self.words(tr("What it requires"), height=70)
            self.reference = self.line(tr("Where the text is kept"), None, tr("a link, or a document and case number"))
            self.by = self.line(tr("Written by"), me(am))
        self.refs = self.words(tr("Provisions"), reference_text(p.provisions if p else None),
                               tr("one on each line, e.g. DORA:2022/2554:Art. 12"), 50)
        self.objectives = Ticks(70)
        mine = set((p.objective_ids if p else None) or [])
        for o in sorted(am.objectives(), key=lambda o: (o.id not in mine, natural(o.key))):
            if o.state == "ACTIVE" or o.id in mine:
                self.objectives.offer(f"{o.key} {o.title}", o.id, o.id in mine)
        self.form.addRow(tr("Control objectives"), self.objectives)
        self.controls = control_ticks(am, (p.control_ids if p else None) or [])
        self.form.addRow(tr("Controls that carry it out"), self.controls)
        if p is not None:
            self.state = self.pick(tr("State"), CONTROL_STATE, p.state)
            self.reason = self.line(tr("Why"), None, tr("needed when it is retired or taken up again"))
        self.notes = self.words(tr("Notes"), p.notes if p else None, height=50)

    def save(self) -> Any:
        p = self.policy
        fields: Dict[str, Any] = {
            "title": words_of(self.title) or "", "owner": words_of(self.owner) or "",
            "provisions": references(lines_of(self.refs)), "objective_ids": self.objectives.ticked(),
            "control_ids": self.controls.ticked(), "notes": words_of(self.notes)}
        if p is None:
            return self.am.create_policy(
                words_of(self.key) or "", fields.pop("title"), fields.pop("owner"), words_of(self.requires) or "",
                words_of(self.reference) or "", words_of(self.by) or "", **fields)
        for name in ("objective_ids", "control_ids"):
            if set(fields[name]) == set(getattr(p, name) or []):
                fields[name] = getattr(p, name)
        new = changed(p, {**fields, "state": self.state.currentData()})
        return self.am.update_policy(p.id, words_of(self.reason), **new) if new else p


class PolicyVersionForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, policy: Any, version: Any):
        super().__init__(parent, tr("New version of {key}", key=policy.key), tr(
            "The version in force stays in force until someone else than the author has approved the new one."))
        self.am, self.policy, self.version = am, policy, version
        self.requires = self.words(tr("What it requires"), version.requires)
        self.reference = self.line(tr("Where the text is kept"), version.reference)
        self.reason = self.line(tr("Why it changed"))
        self.by = self.line(tr("Written by"), me(am))

    def save(self) -> Any:
        said = {"requires": words_of(self.requires) or "", "reference": words_of(self.reference) or ""}
        if not changed(self.version, said):
            raise ValueError(tr("The policy is the same as before."))
        return self.am.revise_policy(self.policy.id, words_of(self.reason) or "", words_of(self.by) or "", **said)


class PolicyDecisionForm(Form):
    """Approves the newest version or sends it back, or says that the one in force was reviewed and still holds."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, policy: Any, version: Any, waits: bool):
        super().__init__(parent, tr("Decide on {key}, version {n}", key=policy.key, n=version.number),
                         tr("Someone else than the author approves it.") if waits else
                         tr("The version is in force. Say that it was reviewed and still holds, or make a new "
                            "version."))
        self.am, self.policy, self.version = am, policy, version
        for name, text in ((tr("What it requires"), version.requires),
                           (tr("Where the text is kept"), version.reference), (tr("Written by"), version.written_by)):
            self.form.addRow(name, label(text))
        offered = ("APPROVED", "SENT_BACK") if waits else ("CONFIRMED",)
        self.decision = self.pick(tr("Decision"), {k: POLICY_DECISION[k] for k in offered}, None, tr("Not decided"))
        self.by = self.line(tr("Decided by"), me(am))
        self.on = self.line(tr("Decided on"), None, tr("empty for today"))
        self.start = self.line(tr("In force from"), None, tr("empty for the day it was decided")) if waits else None
        self.review = self.line(tr("Review again by"), None, tr("a date, e.g. 2026-03-31"))
        self.comment = self.words(tr("Comment"), None,
                                  tr("needed when it is sent back, or was decided over a month ago"), 60)

    def save(self) -> Any:
        if self.decision.currentData() is None:
            raise ValueError(tr("Choose the decision."))
        return self.am.decide_policy(
            self.policy.id, self.version.number, self.decision.currentData(), words_of(self.by) or "",
            review_by=day_of(self.review, tr("Review again by")),
            in_force_from=day_of(self.start, tr("In force from")) if self.start is not None else None,
            comment=words_of(self.comment), decided_on=day_of(self.on, tr("Decided on")))


class ExceptionForm(Form):
    """Asks for an exception from a policy in force, or for more time (`renews`)."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, policy: Optional[str] = None, renews: Any = None):
        x = self.renews = renews
        super().__init__(parent, tr("Renew {key}", key=x.key) if x else tr("New exception"), tr(
            "It counts when someone else has approved it, and lapses by itself after the last day. It changes no "
            "conclusion about a control or an objective."))
        self.am = am
        in_force = {p["policy"]["id"]: f"{p['key']} {p['title']}" for p in am.policies() if p["in_force"]}
        self.policy = QComboBox()
        for key, name in in_force.items():
            self.policy.addItem(name, key)
        wanted = x.policy_id if x else policy
        self.policy.setCurrentIndex(max(0, self.policy.findData(wanted)) if wanted in (None, *in_force) else -1)
        self.policy.setEnabled(x is None)
        self.form.addRow(tr("Policy"), self.policy)
        self.key = self.line(tr("Number"), None, tr("e.g. EXC-2026-01"))
        self.what = self.words(tr("What is departed from"), x.what if x else None, height=50)
        self.scope = self.line(tr("Where"), x.scope if x else None, tr("the system, service or place"))
        self.why = self.words(tr("Why it is needed"), None, height=50)
        self.risk = self.words(tr("What can go wrong"), x.risk if x else None, height=50)
        self.measures = self.words(tr("What is done instead"), x.measures if x else None, height=50)
        self.on = self.line(tr("Asked for on"), None, tr("empty for today"))
        self.start = self.line(tr("First day"), None, tr("empty for the day it was asked for"))
        self.until = self.line(tr("Last day"), None, tr("a date, e.g. 2026-03-31"))
        self.by = self.line(tr("Asked for by"), me(am))
        self.controls = control_ticks(am, (x.control_ids if x else None) or [])
        self.form.addRow(tr("Controls it concerns"), self.controls)

    def save(self) -> Any:
        if self.policy.currentData() is None:
            raise ValueError(tr("Choose a policy that is in force."))
        return self.am.request_exception(
            self.policy.currentData(), words_of(self.key) or "", words_of(self.what) or "", words_of(self.scope) or "",
            words_of(self.why) or "", day_of(self.until, tr("Last day")), words_of(self.by) or "",
            starts=day_of(self.start, tr("First day")), measures=words_of(self.measures), risk=words_of(self.risk),
            control_ids=self.controls.ticked(), renews=self.renews.id if self.renews else None,
            requested_on=day_of(self.on, tr("Asked for on")))


class ExceptionDecisionForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, row: Dict[str, Any]):
        x, waits = row["exception"], row["state"] == "REQUESTED"
        super().__init__(parent, tr("Decide on {key}", key=x.key),
                         tr("Someone else than the one who asked approves it.") if waits else
                         tr("End it when it is not needed any more, and say how that came about."))
        self.am, self.exception = am, x
        for name, text in ((tr("What is departed from"), x.what), (tr("Where"), x.scope),
                           (tr("Why it is needed"), x.reason), (tr("What can go wrong"), x.risk or tr("Not said")),
                           (tr("What is done instead"), x.measures or tr("Nothing")), (tr("Last day"), str(x.until)),
                           (tr("Asked for by"), x.requested_by)):
            self.form.addRow(name, label(text))
        offered = ("APPROVED", "REJECTED", "ENDED") if waits else ("ENDED",)
        self.decision = self.pick(tr("Decision"), {k: EXCEPTION_DECISION[k] for k in offered}, None, tr("Not decided"))
        self.by = self.line(tr("Decided by"), me(am))
        self.on = self.line(tr("Decided on"), None, tr("empty for today"))
        self.comment = self.words(tr("Comment"), None,
                                  tr("needed when it is rejected or ended, or was decided over a month ago"), 60)

    def save(self) -> Any:
        if self.decision.currentData() is None:
            raise ValueError(tr("Choose the decision."))
        return self.am.decide_exception(self.exception.id, self.decision.currentData(), words_of(self.by) or "",
                                        words_of(self.comment), decided_on=day_of(self.on, tr("Decided on")))


class TaskDecisionForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, task: Dict[str, Any]):
        t = self.task = task["task"]
        super().__init__(parent, tr("Approve {key}, version {n}", key=task["key"], n=t.version), tr(
            "Someone else than the one who did it approves it. It does not change the finding, nor any conclusion "
            "about the control."))
        self.am = am
        titles = {e.id: e.title for e in am.evidence()}
        shown = ", ".join(titles.get(i, i) for i in t.evidence_ids or []) or tr("None: nothing shows that it was done")
        for name, text in ((tr("What is to be done"), t.what), (tr("What was done"), t.outcome),
                           (tr("Done by"), t.done_by), (tr("Evidence"), shown)):
            self.form.addRow(name, label(text or ""))
        self.decision = self.pick(tr("Decision"), TASK_DECISION, None, tr("Not decided"))
        self.by = self.line(tr("Decided by"), me(am))
        self.comment = self.words(tr("Comment"), None, tr("needed when it is sent back"), 60)

    def save(self) -> Any:
        if self.decision.currentData() is None:
            raise ValueError(tr("Choose whether it is approved or sent back."))
        return self.am.decide_task(self.task.id, self.task.version, self.decision.currentData(),
                                   words_of(self.by) or "", words_of(self.comment))


def control_ticks(am: AssuranceMesh, ticked: Iterable[str]) -> Ticks:
    out, chosen = Ticks(), set(ticked)
    for c in sorted(am.controls(), key=lambda c: (c.id not in chosen, natural(c.key))):
        out.offer(f"{c.key} {c.title}", c.id, c.id in chosen)
    return out


class ReportForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh):
        super().__init__(parent, tr("New report"), tr(
            "Only where the approved copy is kept is recorded, not the report. What it shows for your controls is "
            "recorded when you review it."))
        self.am = am
        self.title = self.line(tr("Title"))
        self.kind = self.pick(tr("Kind"), REPORT_KIND)
        self.type = self.pick(tr("Type 1 or 2"), REPORT_TYPE)
        self.opinion = self.pick(tr("Opinion"), OPINION)
        self.issuer = self.line(tr("Issued by"), None, tr("the auditor"))
        self.reference = self.line(tr("Where it is kept"), None, tr("e.g. a case number or an address"))
        self.start = self.line(tr("Covers from"), None, tr("a date, e.g. 2026-03-31"))
        self.end = self.line(tr("Covers to"))
        self.issued = self.line(tr("Issued on"))
        self.expires = self.line(tr("Expires"))
        self.scope = self.words(tr("What it covers"), height=60)

    def save(self) -> Any:
        return self.am.register_report(
            words_of(self.title) or "", self.kind.currentData(), words_of(self.reference) or "",
            report_type=self.type.currentData(), opinion=self.opinion.currentData(), issuer=words_of(self.issuer),
            period_start=day_of(self.start, tr("Covers from")), period_end=day_of(self.end, tr("Covers to")),
            issued=day_of(self.issued, tr("Issued on")), expires=day_of(self.expires, tr("Expires")),
            scope=words_of(self.scope))


class ReportDraftForm(Form):
    """What was read from a report's PDF, for a person to correct before it is stored."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, draft: Dict[str, Any]):
        super().__init__(parent, tr("Report from PDF"), tr(
            "Compare with the report: the reading can be wrong. Only what is written here is stored, not the PDF."))
        self.setMinimumWidth(820)
        self.am, self.draft, d = am, draft, draft
        self.form.addRow(tr("Look at"), label("\n".join(tr_message(x) for x in d["notes"]) or tr("nothing"), "muted"))
        self.title = self.line(tr("Title"), d["title"])
        self.kind = self.pick(tr("Kind"), REPORT_KIND, d["kind"], tr("Choose"))
        self.type = self.pick(tr("Type 1 or 2"), REPORT_TYPE, d["report_type"], tr("Choose"))
        self.opinion = self.pick(tr("Opinion"), OPINION, d["opinion"], tr("Choose"))
        self.issuer = self.line(tr("Issued by"), d["issuer"], tr("the auditor"))
        self.reference = self.line(tr("Where it is kept"), None, tr("e.g. a case number or an address"))
        self.supplier = QComboBox()
        self.supplier.addItem(tr("No supplier"), None)
        for name, supplier_id in import_report.suppliers(am):
            self.supplier.addItem(name, supplier_id)
        self.form.addRow(tr("Supplier"), self.supplier)
        self.supplier_id, self.supplier_name = self._pair(tr("Or a new supplier"), None, tr("its id in ContractMesh"),
                                                          None, tr("its name"))
        day = tr("a date, e.g. 2026-03-31")
        self.start, self.end = self._pair(tr("Covers from and to"), d["period_start"], day, d["period_end"], day)
        self.issued, self.expires = self._pair(tr("Issued and expires"), d["issued"], tr("issued on"), d["expires"],
                                               tr("expires on"))
        self.carve_outs = self.words(tr("Left out"), None, tr("subservice organisations it does not cover"), 40)
        self.own = self.words(tr("What you must do yourself"), "\n".join(d["user_entity_controls"]),
                              tr("one on each line"), 60)
        self.tested = Ticks(110)
        rank = {None: 0, True: 1, False: 2}          # what must be looked at comes first
        for n, c in sorted(enumerate(d["tested_controls"]), key=lambda x: rank[x[1]["deviation"]]):
            said = " ".join(x for x in (c["reference"], c["control"]) if x)
            unclear = tr("Unclear") + " · " if c["deviation"] is None else ""
            at = tr("page {n}", n=c["page"])
            self.tested.offer(f"{unclear}{at} · {said}: {c['result']}", n, bool(c["deviation"]))
        self.form.addRow(tr("Tick those with an exception"), self.tested)
        self.prefix = self.line(tr("Prefix of the findings"), d["finding_prefix"],
                                tr("empty: no findings are made of the exceptions"))
        for name, field in (("kind", self.kind), ("report_type", self.type), ("opinion", self.opinion),
                            ("issuer", self.issuer), ("period", self.start), ("period", self.end),
                            ("carve_outs", self.carve_outs)):
            if at := d["found"].get(name):
                field.setToolTip(tr("Read on page {n}", n=at["page"]))

    def reviewed(self) -> Dict[str, Any]:
        """The draft as it is corrected here."""
        ticked = set(self.tested.ticked())
        days = {name: day_of(field, tr(what)) for name, field, what in (
            ("period_start", self.start, "Covers from"), ("period_end", self.end, "Covers to"),
            ("issued", self.issued, "Issued on"), ("expires", self.expires, "Expires"))}
        new = words_of(self.supplier_id) or words_of(self.supplier_name)
        supplier = ({"id": words_of(self.supplier_id), "label": words_of(self.supplier_name)} if new else
                    {"id": self.supplier.currentData(), "label": self.supplier.currentText()}
                    if self.supplier.currentData() else None)
        return {**self.draft, **days, "title": words_of(self.title), "kind": self.kind.currentData(),
                "report_type": self.type.currentData(), "opinion": self.opinion.currentData(),
                "issuer": words_of(self.issuer), "reference": words_of(self.reference), "supplier": supplier,
                "carve_outs": words_of(self.carve_outs), "user_entity_controls": lines_of(self.own),
                "finding_prefix": words_of(self.prefix),
                "tested_controls": [{**c, "deviation": n in ticked}      # the person has decided the unclear ones
                                    for n, c in enumerate(self.draft["tested_controls"])]}

    def save(self) -> Any:
        draft = self.reviewed()
        problems = import_report.plan(self.am, draft).problems
        if problems:
            raise ValueError("\n".join(tr_message(p) for p in problems))
        report_id = import_report.apply(self.am, draft)["report"]
        return next(r for r in self.am.reports() if r.id == report_id)


class ReportReviewForm(Form):
    """What a report shows for our controls, by someone who read it."""

    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, report: Any):
        super().__init__(parent, tr("Review a report"), report.title)
        self.am, self.report = am, report
        self.controls = control_ticks(am, report.control_ids or [])
        self.form.addRow(tr("Controls it covers"), self.controls)
        self.carve_outs = self.words(tr("Left out"), report.carve_outs,
                                     tr("subservice organisations it does not cover"), 50)
        self.own = self.words(tr("What you must do yourself"), "\n".join(report.user_entity_controls or []),
                              tr("one on each line"), 60)
        self.exceptions = self.words(tr("Exceptions"), "\n".join(self._line(e) for e in report.exceptions or []),
                                     tr("one on each line"), 60)
        self.bridge, self.letter = self._pair(
            tr("Bridge letter"), str(report.bridge_until or ""), tr("covers to, a date"), report.bridge_reference,
            tr("where the supplier's letter is"))
        self.conclusion = self.words(tr("Conclusion"), report.conclusion, tr("what it shows for you, and what not"), 60)
        self.by = self.line(tr("Reviewed by"), me(am))

    @staticmethod
    def _line(e: Dict[str, Any]) -> str:
        return " ".join(str(e.get("text") or "").split())

    def save(self) -> Any:
        known = {self._line(e): e for e in self.report.exceptions or []}      # what else is known of it is kept
        return self.am.review_report(
            self.report.id, words_of(self.conclusion) or "", words_of(self.by) or "",
            carve_outs=words_of(self.carve_outs), user_entity_controls=lines_of(self.own),
            control_ids=self.controls.ticked(), bridge_until=day_of(self.bridge, tr("Bridge letter")),
            bridge_reference=words_of(self.letter),
            exceptions=[known.get(x, {"text": x}) for x in lines_of(self.exceptions)])


class EvidenceForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, control_ids: Iterable[str] = ()):
        super().__init__(parent, tr("Register evidence"), tr(
            "Only where the document is kept is recorded, not the document. That it exists does not say it is enough."))
        self.am = am
        self.title = self.line(tr("Title"))
        self.reference = self.line(tr("Where it is kept"), None, tr("e.g. a case number or an address"))
        self.source = self.line(tr("Source"), None, tr("who or what it comes from"))
        self.start = self.line(tr("Covers from"), None, tr("a date, e.g. 2026-03-31"))
        self.end = self.line(tr("Covers to"))
        self.expires = self.line(tr("Expires"))
        self.limits = self.words(tr("Limitations"), height=50)
        self.controls = control_ticks(am, control_ids)
        self.form.addRow(tr("Controls"), self.controls)

    def save(self) -> Any:
        return self.am.register_evidence(
            words_of(self.title) or "", words_of(self.reference) or "", source=words_of(self.source),
            period_start=day_of(self.start, tr("Covers from")), period_end=day_of(self.end, tr("Covers to")),
            expires=day_of(self.expires, tr("Expires")), limitations=words_of(self.limits),
            control_ids=self.controls.ticked())


class EvidenceCorrectionForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, evidence: Any):
        e = self.evidence = evidence
        super().__init__(parent, tr("Correct evidence"), tr(
            "For what was registered wrongly. What it was is kept, with who corrected it and why. New evidence, e.g. "
            "for the next period, is registered on its own."))
        self.am = am
        self.title = self.line(tr("Title"), e.title)
        self.reference = self.line(tr("Where it is kept"), e.reference)
        self.source = self.line(tr("Source"), e.source)
        self.start = self.line(tr("Covers from"), e.period_start)
        self.end = self.line(tr("Covers to"), e.period_end)
        self.expires = self.line(tr("Expires"), e.expires)
        self.controls = control_ticks(am, e.control_ids or [])
        self.form.addRow(tr("Controls"), self.controls)
        self.reason = self.line(tr("Why it is corrected"))

    def save(self) -> Any:
        fields = {"title": words_of(self.title), "reference": words_of(self.reference),
                  "source": words_of(self.source), "period_start": day_of(self.start, tr("Covers from")),
                  "period_end": day_of(self.end, tr("Covers to")),
                  "expires": day_of(self.expires, tr("Expires"))}
        new = changed(self.evidence, fields)
        if set(self.controls.ticked()) != set(self.evidence.control_ids or []):
            new["control_ids"] = self.controls.ticked()
        return self.am.correct_evidence(self.evidence.id, words_of(self.reason) or "", **new)


class EvidenceReviewForm(Form):
    def __init__(self, parent: Optional[QWidget], am: AssuranceMesh, evidence: Any):
        super().__init__(parent, tr("Review evidence"), evidence.title)
        self.am, self.evidence = am, evidence
        states = {k: EVIDENCE[k] for k in ("REVIEWED", "SUPPORTS_CONTROL", "INSUFFICIENT")}
        self.state = self.pick(tr("Conclusion"), states, everything=tr("Not chosen"))
        self.limits = self.words(tr("Limitations"), evidence.limitations, tr("needed when it is not sufficient"))
        self.by = self.line(tr("Reviewed by"), me(am))

    def save(self) -> Any:
        if self.state.currentData() is None:
            raise ValueError(tr("Choose the conclusion."))
        return self.am.review_evidence(self.evidence.id, self.state.currentData(), words_of(self.by) or "",
                                       words_of(self.limits) or "")


FIELD_NAMES = {
    "key": "Number", "title": "Title", "description": "What it does", "objective": "Objective", "kind": "Kind",
    "frequency": "How often", "automated": "Automated", "owner": "Owner", "references": "References",
    "framework_refs": "References", "notes": "Notes", "recommendation": "Recommendation", "comment": "Comment",
    "severity": "Severity", "state": "State", "found_on": "Found on", "due": "Deadline", "control": "Control",
    "control_id": "Control", "source": "Source"}

FINDING_NAMES = {**FIELD_NAMES, "description": "Description"}


class ColumnsForm(Form):
    """Which sheet and columns are read, when they are not recognised or not the right ones."""

    def __init__(self, parent: Optional[QWidget], sheets: Dict[str, List[str]], sheet: Optional[str],
                 columns: Dict[str, str], fields: Sequence[str], needed: Sequence[str],
                 names: Dict[str, str]):
        super().__init__(parent, tr("Choose columns"), tr("These are needed: {fields}.", fields=", ".join(
            tr(names[f]) for f in needed)))
        self.needed, self.names = needed, names
        self.save_button.setText(tr("Use"))
        self.sheets = sheets
        self.sheet = QComboBox()
        self.sheet.addItems(list(sheets))
        self.sheet.setCurrentText(sheet or "")
        self.form.addRow(tr("Sheet"), self.sheet)
        self.columns = {f: self.pick(tr(names[f]), {}) for f in fields}
        self._headers(columns)
        self.sheet.currentTextChanged.connect(lambda _: self._headers({}))

    def _headers(self, chosen: Dict[str, str]) -> None:
        for f, box in self.columns.items():
            box.clear()
            box.addItem(tr("Not read"), "")
            for h in self.sheets[self.sheet.currentText()]:
                box.addItem(h, h)
            box.setCurrentIndex(max(0, box.findData(chosen.get(f, ""))))

    def save(self) -> Any:
        columns = {f: box.currentData() for f, box in self.columns.items()}
        lacking = [tr(self.names[f]) for f in self.needed if not columns[f]]
        if lacking:
            raise ValueError(tr("Choose the columns for: {fields}.", fields=", ".join(lacking)))
        chosen = [h for h in columns.values() if h]
        if len(set(chosen)) < len(chosen):
            raise ValueError(tr("A column is chosen twice."))
        return self.sheet.currentText(), columns
