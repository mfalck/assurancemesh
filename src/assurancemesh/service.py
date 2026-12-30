"""
What can be done with AssuranceMesh, and its rules. The API and the command line both call this.

Nothing is concluded for the user: a failed test does not make a control ineffective, and a passed one does
not make it effective. The status says what was last concluded in each dimension, next to the tests and
open findings since, so a reader sees when a conclusion no longer fits what happened after it.
"""

import contextlib
import datetime as dt
import math
from typing import Any, ClassVar, Dict, Iterable, Iterator, List, Optional, Sequence, Type, TypeVar

from coremesh import caller as callers
from coremesh import sql as audit_sql
from coremesh.authorization import Roles, new_token, token_hash
from coremesh.caller import Caller
from coremesh.errors import AuthenticationError, ConflictError, NotFoundError, PermissionDenied, ValidationError
from coremesh.sso import SessionStore
from coremesh.values import date_of, one_of, ref
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import audit_rows, db, models, periods
from . import backup as backups
from .models import (
    Assessment,
    AssuranceReport,
    Control,
    ControlTest,
    ControlVersion,
    Evidence,
    EvidenceCorrection,
    EvidenceReview,
    Finding,
    Implementation,
    Measurement,
    Objective,
    ObjectiveAssessment,
    ObjectiveVersion,
    ReportReview,
    Task,
    TaskDecision,
)
from .policies import Policies
from .rules import Rules
from .scans import Scans
from .sso import SESSION_TOKEN as SESSION_PREFIX

T = TypeVar("T", bound=models.Base)
ROLES = Roles("viewer", "editor", "admin")
DATE_FIELDS = {"implemented_on", "period_start", "period_end", "assessed_on", "review_by", "performed_on",
               "found_on", "due", "closed_on", "issued", "expires", "reviewed_on"}
HAPPENED = {"found_on": "when it was found", "issued": "when it was issued"}     # and so not in the future
VOCABULARY = {"kind": None, "frequency": models.FREQUENCIES, "severity": models.SEVERITY,
              "source": None, "report_type": models.REPORT_TYPES, "opinion": models.OPINIONS}


# the conclusion that counts for a control with several places
WORST_FIRST = ("INEFFECTIVE", "INSUFFICIENT_EVIDENCE", "PARTIALLY_EFFECTIVE", "NOT_ASSESSED", "EFFECTIVE",
               "NOT_APPLICABLE")
TASK_TO_DO = ("OPEN", "IN_PROGRESS")
TASK_FINISHED = ("APPROVED", "CANCELLED")


def today() -> dt.date:
    return dt.date.today()


def happened(value: Any, name: str, what: str) -> Optional[dt.date]:
    """The date of something that has happened. One in the future would be the newest for years, and hide the rest."""
    day = date_of(value, name)
    if day is not None and day > today():
        raise ValidationError(f"The date is in the future: {what}.")
    return day


def _period(start: Any, end: Any, done: dt.date) -> List[Optional[dt.date]]:
    """The period that was tested or measured: over, at the latest, the day it was done."""
    first, last = date_of(start, "period_start"), date_of(end, "period_end")
    if first and last and last < first:
        raise ValidationError("The period ends before it starts.")
    if any(d is not None and d > done for d in (first, last)):
        raise ValidationError("The period goes beyond the day it was tested, measured or concluded.")
    return [first, last]


class AssuranceMesh(Policies, Rules, Scans):

    def __init__(self, sessions: Any, actor: str = ""):
        self.sessions = sessions
        self.sso_sessions = SessionStore(sessions, models.SsoSession, ROLES, SESSION_PREFIX)
        self.local_actor = actor or "local"
        self._own = Caller(actor=self.local_actor)

    @property
    def caller(self) -> Caller:
        return callers.current(self._own)

    begin_request = staticmethod(callers.begin_request)

    def act_as(self, actor: str, actor_id: Optional[str] = None, role: Optional[str] = None) -> None:
        self._own = Caller(actor=actor, actor_id=actor_id, role=role)

    @contextlib.contextmanager
    def read(self) -> Iterator[Session]:
        with self.sessions() as s:
            yield s

    @contextlib.contextmanager
    def write(self, reason: Optional[str] = None) -> Iterator[Session]:
        self.need("editor")
        c = self.caller
        with self.sessions() as s, s.begin():
            s.info.update(c.audit_info(), actor=c.actor or self.local_actor, reason=reason or c.reason)
            yield s

    def need(self, role: str) -> None:
        have = self.caller.role
        if have is not None and not ROLES.decide(have, role):
            raise PermissionDenied(f"This needs the role {role}; you have {have}.")

    @staticmethod
    def get(s: Session, cls: Type[T], entity_id: str) -> T:
        obj = s.get(cls, entity_id)
        if obj is None:
            raise NotFoundError(f"{cls.__name__} {entity_id!r} not found.")
        return obj

    def _control(self, s: Session, key_or_id: str) -> Control:
        found = s.get(Control, key_or_id) or s.scalar(select(Control).where(Control.key == key_or_id))
        if found is None:
            raise NotFoundError(f"Control {key_or_id!r} not found.")
        return found

    @staticmethod
    def _apply(obj: Any, fields: Dict[str, Any], allowed: Sequence[str]) -> None:
        unknown = set(fields) - set(allowed)
        if unknown:
            raise ValidationError(f"Unknown fields: {', '.join(sorted(unknown))}.")
        for name, value in fields.items():
            if name in DATE_FIELDS:
                value = happened(value, name, HAPPENED[name]) if name in HAPPENED else date_of(value, name)
            vocabulary = VOCABULARY.get(name)
            if vocabulary and value is not None:
                one_of(value, vocabulary, name)
            setattr(obj, name, value)

    @staticmethod
    def _new(s: Session, obj: T) -> T:
        s.add(obj)
        try:
            s.flush()
        except Exception as e:
            if "unique" in str(e).lower():
                raise ConflictError(f"A {type(obj).__name__} with that key or name already exists.") from None
            raise
        return obj

    def _evidence(self, s: Session, ids: Sequence[str]) -> List[str]:
        for e in ids:
            self.get(s, Evidence, e)
        return list(ids)

    # -- controls -------------------------------------------------------------------------------------------

    CONTROL_FIELDS = ("title", "kind", "frequency", "owner", "automated", "framework_refs", "state", "notes")

    def create_control(self, key: str, title: str, description: str, objective: Optional[str] = None,
                       **fields: Any) -> Control:
        with self.write() as s:
            return self._add_control(s, key, title, description, objective, fields)

    def _add_control(self, s: Session, key: str, title: str, description: str, objective: Optional[str],
                     fields: Dict[str, Any]) -> Control:
        c = Control(key=key.strip(), title=title.strip())
        self._apply(c, fields, self.CONTROL_FIELDS)
        self._check_control(c)
        self._new(s, c)
        self._version(s, c, 1, description, objective, None)
        return c

    def update_control(self, control: str, reason: Optional[str] = None, **fields: Any) -> Control:
        """How often it runs, once said, and whether it is in use are only changed with a reason: they decide which
        periods lack proof. See control_changes."""
        reason = (reason or self.caller.reason or "").strip() or None
        with self.write(reason) as s:
            c = self._control(s, control)
            before = (c.frequency, c.state)
            self._apply(c, fields, self.CONTROL_FIELDS)
            self._check_control(c)
            if not reason and (c.state != before[1] or (before[0] and c.frequency != before[0])):
                raise ValidationError("Say why how often it runs, or whether it is in use, is changed.")
            return c

    def control_changes(self, control: str) -> List[Dict[str, Any]]:
        """Each change of how often the control runs and whether it is in use, oldest first, from the audit log."""
        with self.read() as s:
            return self._changes(s, "Control", self._control(s, control).id, ("frequency", "state"))

    def _check_control(self, c: Control) -> None:
        if not c.key or not c.title:
            raise ValidationError("A control needs a key and a title.")
        one_of(c.kind, models.CONTROL_KINDS, "The kind")
        one_of(c.state, models.CONTROL_STATES, "The state")
        c.framework_refs = self._references(c.framework_refs)

    @staticmethod
    def _references(given: Any) -> List[Dict[str, str]]:
        refs = []
        for r in given or []:
            if not (isinstance(r, dict) and all(str(r.get(k) or "").strip() for k in ("framework", "version", "ref"))):
                raise ValidationError("A framework reference names the framework, its version and the reference, "
                                      "e.g. ISO/IEC 27001, 2022, A.8.13.")
            refs.append({k: str(r[k]).strip() for k in ("framework", "version", "ref")})
        return refs

    def _version(self, s: Session, c: Control, number: int, description: str, objective: Optional[str],
                 reason: Optional[str]) -> ControlVersion:
        if not (description or "").strip():
            raise ValidationError("Describe what the control does.")
        return self._new(s, ControlVersion(control_id=c.id, number=number, description=description.strip(),
                                           objective=objective, change_reason=reason))

    def revise_control(self, control: str, description: str, reason: str,
                       objective: Optional[str] = None) -> ControlVersion:
        """A new description. Assessments of the earlier one are kept, and say which version they assessed."""
        if not (reason or "").strip():
            raise ValidationError("Say why the control changed.")
        with self.write(reason) as s:
            c = self._control(s, control)
            last = self._current_version(s, c.id)
            return self._version(s, c, last.number + 1, description, objective or last.objective, reason)

    @staticmethod
    def _current_version(s: Session, control_id: str) -> ControlVersion:
        v = s.scalar(select(ControlVersion).where(ControlVersion.control_id == control_id)
                     .order_by(ControlVersion.number.desc()).limit(1))
        assert v is not None
        return v

    def controls(self, search: Optional[str] = None, framework: Optional[str] = None) -> List[Control]:
        with self.read() as s:
            out = list(s.scalars(select(Control).order_by(Control.key)))
        if search:
            out = [c for c in out if search.casefold() in f"{c.key} {c.title}".casefold()]
        if framework:
            out = [c for c in out if any(r["framework"] == framework for r in c.framework_refs or [])]
        return out

    def control(self, control: str, within_days: int = 30) -> Dict[str, Any]:
        """A control with its whole history, the periods without proof that it ran, and its evidence that expires
        soon."""
        on = today()
        with self.read() as s:
            c = self._control(s, control)

            def rows(cls: Any) -> List[Any]:
                return list(s.scalars(select(cls).where(cls.control_id == c.id).order_by(cls.created_at)))
            implementations, tests = rows(Implementation), rows(ControlTest)
            evidence = [e for e in s.scalars(select(Evidence).order_by(Evidence.title))
                        if c.id in (e.control_ids or [])]
            return {"control": c, "versions": rows(ControlVersion), "implementations": implementations,
                    "control_changes": self._changes(s, "Control", c.id, ("frequency", "state")),
                    "implementation_changes": {i.id: self._implementation_changes(s, i.id) for i in implementations},
                    "objectives": [o for o in s.scalars(select(Objective).order_by(Objective.key))
                                   if c.id in (o.control_ids or [])],
                    "assessments": rows(Assessment), "tests": tests, "findings": rows(Finding),
                    "policies": [p for p in s.scalars(select(models.Policy).order_by(models.Policy.key))
                                 if c.id in (p.control_ids or [])],
                    "exceptions": self.exceptions(control=c.id, on=on),
                    "reports": [r for r in s.scalars(select(AssuranceReport)) if c.id in (r.control_ids or [])],
                    "missing_periods": periods.missing(c, implementations, tests, evidence, on), "evidence": evidence,
                    "evidence_expiring": _expiring(evidence, on, within_days)}

    # -- implementations ------------------------------------------------------------------------------------

    IMPLEMENTATION_FIELDS = ("scope", "service", "supplier", "environment", "function", "description", "owner",
                             "operator", "assessor", "state", "implemented_on")

    def add_implementation(self, control: str, scope: str, **fields: Any) -> Implementation:
        with self.write() as s:
            c = self._control(s, control)
            i = Implementation(control_id=c.id, scope=scope.strip())
            self._apply(i, fields, self.IMPLEMENTATION_FIELDS)
            self._check_implementation(i)
            return self._new(s, i)

    def update_implementation(self, implementation_id: str, reason: Optional[str] = None,
                              **fields: Any) -> Implementation:
        """What is said to be in place, and since when, is only changed with a reason; see implementation_changes."""
        reason = (reason or self.caller.reason or "").strip() or None
        with self.write(reason) as s:
            i = self.get(s, Implementation, implementation_id)
            before = (i.state, i.implemented_on)
            self._apply(i, fields, self.IMPLEMENTATION_FIELDS)
            self._check_implementation(i)
            if before[0] in ("IMPLEMENTED", "RETIRED") and (i.state, i.implemented_on) != before and not reason:
                raise ValidationError("Say why the state or the date is changed.")
            return i

    def implementation_changes(self, implementation_id: str) -> List[Dict[str, Any]]:
        """Each change of the implementation, oldest first: what it was and became, why, who and when. Read from the
        audit log, so it also holds the changes made before this was shown."""
        with self.read() as s:
            self.get(s, Implementation, implementation_id)
            return self._implementation_changes(s, implementation_id)

    def _implementation_changes(self, s: Session, implementation_id: str) -> List[Dict[str, Any]]:
        return self._changes(s, "Implementation", implementation_id, self.IMPLEMENTATION_FIELDS)

    @staticmethod
    def _changes(s: Session, kind: str, entity_id: str, fields: Sequence[str]) -> List[Dict[str, Any]]:
        out = []
        for e in audit_sql.entries(s, models.AUDIT_LOG, entity_type=kind, entity_id=entity_id):
            changes = {k: v for k, v in e["changes"].items() if k in fields}
            if e["action"] == "UPDATE" and changes:
                out.append({"changes": changes, "reason": e["reason"], "by": e["actor"], "on": e["timestamp"][:10]})
        return out

    @staticmethod
    def _check_implementation(i: Implementation) -> None:
        if not i.scope:
            raise ValidationError("Say where the control is implemented (scope).")
        one_of(i.state, models.IMPLEMENTATION_STATES, "The state")
        i.service = ref(i.service, "The service", "contractmesh", ("service",)) if i.service else None
        i.supplier = ref(i.supplier, "The supplier", "contractmesh", ("supplier",)) if i.supplier else None
        if i.state == "IMPLEMENTED" and i.implemented_on is None:
            i.implemented_on = today()

    # -- tests and assessments -------------------------------------------------------------------------------

    def record_test(self, control: str, method: str, result: str, performed_by: str, *,
                    implementation_id: Optional[str] = None, dimension: str = "OPERATING_EFFECTIVENESS",
                    performed_on: Any = None, sample_size: Optional[int] = None, population: Optional[int] = None,
                    exceptions: int = 0, period_start: Any = None, period_end: Any = None,
                    description: Optional[str] = None, evidence_ids: Sequence[str] = (),
                    selection: Optional[str] = None, tolerable: Optional[float] = None,
                    confidence: Optional[float] = None, expected_exceptions: Optional[int] = None,
                    population_source: Optional[str] = None) -> ControlTest:
        """selection, tolerable, confidence, expected_exceptions, population_source: how the sample was planned."""
        with self.write() as s:
            c = self._control(s, control)
            one_of(method, models.TEST_METHODS, "The method")
            one_of(result, models.TEST_RESULTS, "The result")
            one_of(dimension, models.DIMENSIONS, "The dimension")
            if not (performed_by or "").strip():
                raise ValidationError("Say who performed the test.")
            if implementation_id and self.get(s, Implementation, implementation_id).control_id != c.id:
                raise ValidationError("The implementation is of another control.")
            for name, n in (("sample_size", sample_size), ("population", population), ("exceptions", exceptions),
                            ("expected_exceptions", expected_exceptions)):
                if n is not None and (not isinstance(n, int) or n < 0):
                    raise ValidationError(f"{name} is a whole number, 0 or more.")
            if sample_size is not None and exceptions > sample_size:
                raise ValidationError("There cannot be more exceptions than items tested.")
            if population is not None and sample_size is not None and sample_size > population:
                raise ValidationError("The sample cannot be larger than the population.")
            if result in ("PASSED", "PASSED_WITH_EXCEPTIONS") and sample_size == 0:
                raise ValidationError("With nothing tested the control did not pass: NOT_PERFORMED, or leave the "
                                      "sample empty when no items were counted.")
            if selection is not None:
                one_of(selection, models.SELECTIONS, "How the sample was picked")
                if selection == "ALL" and population is not None and sample_size != population:
                    raise ValidationError("All of them were not tested: the sample is smaller than the population.")
            for name, share, low, high in (("tolerable", tolerable, 0.001, 0.5),
                                           ("confidence", confidence, 0.5, 0.999)):
                if share is not None and not low <= _number(share, name) <= high:
                    raise ValidationError(f"{name} is a share between {low:g} and {high:g}.")
            if result == "PASSED" and exceptions:
                raise ValidationError("A test with exceptions did not simply pass: PASSED_WITH_EXCEPTIONS or FAILED.")
            day = happened(performed_on, "performed_on", "when the test was performed") or today()
            start, end = _period(period_start, period_end, day)
            return self._new(s, ControlTest(
                control_id=c.id, implementation_id=implementation_id, dimension=dimension, method=method,
                performed_on=day, performed_by=performed_by.strip(),
                period_start=start, period_end=end, population=population, sample_size=sample_size,
                exceptions=exceptions, result=result, description=description, selection=selection,
                tolerable=tolerable, confidence=confidence, expected_exceptions=expected_exceptions,
                population_source=(population_source or "").strip() or None,
                evidence_ids=self._evidence(s, evidence_ids)))

    def assess(self, control: str, dimension: str, conclusion: str, rationale: str, assessed_by: str, *,
               implementation_id: Optional[str] = None, statement: str = "JUDGEMENT",
               limitations: Optional[str] = None, test_ids: Sequence[str] = (), evidence_ids: Sequence[str] = (),
               period_start: Any = None, period_end: Any = None, assessed_on: Any = None,
               review_by: Any = None) -> Assessment:
        """A conclusion on one dimension. Operating effectiveness needs the tests or evidence it rests on, and
        cannot be concluded for a control whose implementation has not been concluded. A basis that may not carry it,
        such as evidence nobody has reviewed, is not refused: the status says so (`weak_basis`)."""
        with self.write() as s:
            c = self._control(s, control)
            one_of(dimension, models.DIMENSIONS, "The dimension")
            one_of(conclusion, models.CONCLUSIONS, "The conclusion")
            one_of(statement, models.STATEMENT_KINDS, "The statement")
            if not (rationale or "").strip() or not (assessed_by or "").strip():
                raise ValidationError("An assessment needs its rationale and who made it.")
            if implementation_id and self.get(s, Implementation, implementation_id).control_id != c.id:
                raise ValidationError("The implementation is of another control.")
            works = dimension == "OPERATING_EFFECTIVENESS" and conclusion in ("EFFECTIVE", "PARTIALLY_EFFECTIVE")
            for t in (self.get(s, ControlTest, i) for i in test_ids):
                if t.control_id != c.id:
                    raise ValidationError("A test is of another control.")
                if works and t.result == "NOT_PERFORMED":
                    raise ValidationError("A test that was not performed does not show that the control works.")
                if works and t.dimension != dimension:
                    raise ValidationError("A test of the design or the implementation does not show that the control "
                                          "works.")
                if works and implementation_id and t.implementation_id not in (None, implementation_id):
                    raise ValidationError("A test in another place does not show that the control works here.")
            evidence = self._evidence(s, evidence_ids)
            day = happened(assessed_on, "assessed_on", "when it was concluded") or today()
            start, end = _period(period_start, period_end, day)
            if works:
                if not (test_ids or evidence):
                    raise ValidationError("Operating effectiveness rests on tests or evidence over a period: "
                                          "name them.")
                done = self._latest(s, c.id, "IMPLEMENTATION", implementation_id)
                if done is None or done.conclusion not in ("EFFECTIVE", "PARTIALLY_EFFECTIVE"):
                    raise ValidationError("Conclude on the implementation first: a control that is not shown to "
                                          "be implemented cannot be shown to operate.")
            v = self._current_version(s, c.id)
            return self._new(s, Assessment(
                control_id=c.id, implementation_id=implementation_id, control_version_id=v.id, dimension=dimension,
                conclusion=conclusion, rationale=rationale.strip(), statement=statement, limitations=limitations,
                test_ids=list(test_ids), evidence_ids=evidence, assessed_by=assessed_by.strip(),
                assessed_on=day, period_start=start, period_end=end,
                review_by=date_of(review_by, "review_by")))

    @staticmethod
    def _latest(s: Session, control_id: str, dimension: str,
                implementation_id: Optional[str] = None) -> Optional[Assessment]:
        q = select(Assessment).where(Assessment.control_id == control_id, Assessment.dimension == dimension)
        if implementation_id:
            q = q.where(Assessment.implementation_id == implementation_id)
        return s.scalar(q.order_by(Assessment.created_at.desc(), Assessment.id.desc()).limit(1))

    # -- status: what ContractMesh and RiskMesh read ---------------------------------------------------------

    def status(self, control: str, on: Optional[dt.date] = None) -> Dict[str, Any]:
        """The conclusion in each dimension, and what happened since: tests and open findings. Each place the control is
        in has its latest conclusion, and the worst of them is the control's: one that works at one supplier does not
        hide one that does not at another. A conclusion on one implementation names it, `not_assessed_in` names the
        places without one, and `implementations` has each one's own."""
        on = on or today()
        with self.read() as s:
            c = self._control(s, control)
            version = self._current_version(s, c.id)
            tests = list(s.scalars(select(ControlTest).where(ControlTest.control_id == c.id)))
            findings = list(s.scalars(select(Finding).where(Finding.control_id == c.id)))
            implementations = list(s.scalars(select(Implementation).where(Implementation.control_id == c.id)
                                             .order_by(Implementation.scope)))
            performed_on = {t.id: t.performed_on for t in tests}
            of_test = {t.id: t for t in tests}
            papers = {e.id: e for e in s.scalars(select(Evidence))}

            def first_test(a: Assessment) -> Optional[dt.date]:
                return min((performed_on[t] for t in a.test_ids or [] if t in performed_on), default=None)

            def dimensions(implementation_id: str) -> Dict[str, Dict[str, Any]]:
                dims: Dict[str, Dict[str, Any]] = {}
                for d in models.DIMENSIONS:
                    a = self._latest(s, c.id, d, implementation_id)
                    if a is None:
                        dims[d] = {"conclusion": "NOT_ASSESSED"}
                        continue
                    later = [t for t in tests if t.dimension == d and self._after(t, a, first_test(a))
                             and t.implementation_id in (None, implementation_id)]
                    dims[d] = {"conclusion": a.conclusion, "assessment_id": a.id, "assessed_on": a.assessed_on,
                               "assessed_by": a.assessed_by, "statement": a.statement,
                               "implementation_id": a.implementation_id,
                               "period_start": a.period_start, "period_end": a.period_end,
                               "on_current_version": a.control_version_id == version.id,
                               "overdue_review": bool(a.review_by and a.review_by < on),
                               "recorded_on": _day(a), "weak_basis": periods.weak_basis(c, a, of_test, papers),
                               "failed_tests_since": sum(1 for t in later if t.result == "FAILED")}
                return dims
            used = [i for i in implementations if i.state != "RETIRED"]

            def overall(d: str) -> Dict[str, Any]:
                ids = {i.id for i in used}
                made = [a for a in assessments if a.dimension == d
                        and (a.implementation_id is None or a.implementation_id in ids)]
                whole = next((a for a in made if a.implementation_id is None), None)        # newest first
                own = {i: next((a for a in made if a.implementation_id in (None, i)), None) for i in ids
                       if any(a.implementation_id == i for a in made)}
                if whole is not None and (ids - set(own) or not ids):
                    own[""] = whole                             # it speaks for the places that have none of their own
                standing = {a.id: a for a in own.values() if a is not None}
                if not standing:
                    return {"conclusion": "NOT_ASSESSED"}
                worst = min(standing.values(), key=lambda a: (WORST_FIRST.index(a.conclusion), a.id))
                failed = 0
                for t in (t for t in tests if t.dimension == d and t.result == "FAILED"
                          and (t.implementation_id is None or t.implementation_id in ids)):
                    about = [own[t.implementation_id]] if t.implementation_id in own else (
                        [whole] if t.implementation_id and whole else list(standing.values()))
                    failed += any(a is not None and self._after(t, a, first_test(a)) for a in about)
                return {"conclusion": worst.conclusion, "assessment_id": worst.id, "assessed_on": worst.assessed_on,
                        "assessed_by": worst.assessed_by, "statement": worst.statement,
                        "implementation_id": worst.implementation_id,
                        "period_start": worst.period_start, "period_end": worst.period_end,
                        "on_current_version": all(a.control_version_id == version.id for a in standing.values()),
                        "overdue_review": any(a.review_by and a.review_by < on for a in standing.values()),
                        "failed_tests_since": failed, "recorded_on": _day(worst),
                        "weak_basis": sorted({w for a in standing.values()
                                              for w in periods.weak_basis(c, a, of_test, papers)}),
                        "not_assessed_in": [] if whole else [i.scope for i in used if i.id not in own]}
            assessments = list(s.scalars(select(Assessment).where(Assessment.control_id == c.id)
                                         .order_by(Assessment.created_at.desc(), Assessment.id.desc())))
            dims = {d: overall(d) for d in models.DIMENSIONS}
            performed = [t for t in tests if t.result != "NOT_PERFORMED"]
            items = sum(t.sample_size or 0 for t in performed)
            exceptions = sum(t.exceptions or 0 for t in performed if t.sample_size)
            open_findings = [f for f in findings if f.state not in ("CLOSED", "VERIFIED")]

            def severe(implementation_id: Optional[str]) -> List[Dict[str, Any]]:
                """The open ones by name: a total can stay the same while a small one is exchanged for a critical."""
                return [{"id": f.id, "key": f.key, "title": f.title, "severity": f.severity, "state": f.state}
                        for f in sorted(open_findings, key=lambda f: (f.severity != "CRITICAL", f.key))
                        if f.severity in ("CRITICAL", "HIGH")
                        and (implementation_id is None or f.implementation_id in (None, implementation_id))]
            changed = max([c.updated_at, version.created_at, *[t.created_at for t in tests],
                           *[f.updated_at for f in findings], *[i.updated_at for i in implementations],
                           *[a.created_at for a in assessments]],
                          key=lambda x: audit_sql.aware(x) or audit_sql.now())
            return {
                "control": {"app": "assurancemesh", "type": "control", "id": c.id, "label": f"{c.key} {c.title}"},
                "key": c.key, "state": c.state, "version": version.number, "dimensions": dims,
                "implementations": [{
                    "id": i.id, "scope": i.scope, "state": i.state, "environment": i.environment,
                    "dimensions": dimensions(i.id),
                    # a finding on the control as a whole concerns every implementation of it
                    "open_findings": sum(1 for f in open_findings if f.implementation_id in (None, i.id)),
                    "severe_findings": severe(i.id)}
                    for i in implementations],
                "tests": {"performed": len(performed), "failed": sum(1 for t in performed if t.result == "FAILED"),
                          "with_exceptions": sum(1 for t in performed if t.result == "PASSED_WITH_EXCEPTIONS"),
                          "items_tested": items, "exceptions": exceptions,
                          # only what was counted: no rate without items tested
                          "exception_rate": round(exceptions / items, 4) if items else None,
                          "last": max((t.performed_on for t in performed), default=None)},
                "open_findings": {sev: sum(1 for f in open_findings if f.severity == sev) for sev in models.SEVERITY},
                "severe_findings": severe(None),
                # the finished periods without proof that it ran, place by place (periods.py)
                "missing_periods": [{k: v for k, v in x.items() if k != "lacks"}
                                    for x in periods.missing(c, implementations, tests, papers.values(), on)],
                # how often it runs, and the last day there is proof for: whoever uses the status says what is recent
                "frequency": c.frequency,
                "proven_until": periods.proven_until(c, implementations, tests, papers.values(), on),
                "as_of": on, "changed_at": audit_sql.aware(changed)}

    @staticmethod
    def _after(t: ControlTest, a: Assessment, rests_on: Optional[dt.date]) -> bool:
        """Whether the assessment was made without the test: performed later, or recorded later. Of the tests that were
        only recorded later, one from before the period the assessment is about does not count, nor one from before
        all the tests it rests on: those are newer."""
        if t.performed_on > a.assessed_on:
            return True
        if t.id in (a.test_ids or []) or _recorded(t) < _recorded(a):
            return False
        if a.period_start:
            return (t.period_end or t.performed_on) >= a.period_start
        return rests_on is None or t.performed_on >= rests_on

    def statuses(self, changed_since: Optional[dt.datetime] = None) -> List[Dict[str, Any]]:
        out = [self.status(c.id) for c in self.controls()]
        if changed_since is not None:
            since = audit_sql.aware(changed_since)
            out = [x for x in out if since is not None and x["changed_at"] >= since]
        return out

    # -- control objectives ----------------------------------------------------------------------------------

    OBJECTIVE_FIELDS = ("title", "owner", "provisions", "control_ids", "state", "notes")

    def _objective(self, s: Session, key_or_id: str) -> Objective:
        found = s.get(Objective, key_or_id) or s.scalar(select(Objective).where(Objective.key == key_or_id))
        if found is None:
            raise NotFoundError(f"Objective {key_or_id!r} not found.")
        return found

    def create_objective(self, key: str, title: str, statement: str, measure: str, target: float, *,
                         comparison: str = "AT_LEAST", unit: Optional[str] = None, **fields: Any) -> Objective:
        """What must be achieved, and the target it is measured against: `comparison` says whether the measured value
        must be at least or at most the target."""
        with self.write() as s:
            o = Objective(key=key.strip(), title=title.strip())
            self._apply(o, fields, self.OBJECTIVE_FIELDS)
            self._check_objective(s, o)
            self._new(s, o)
            self._objective_version(s, o, 1, statement, measure, comparison, target, unit, None)
            return o

    def update_objective(self, objective: str, reason: Optional[str] = None, **fields: Any) -> Objective:
        """Who answers for it, its provisions and its controls. What it says and its target: revise_objective."""
        with self.write(reason) as s:
            o = self._objective(s, objective)
            self._apply(o, fields, self.OBJECTIVE_FIELDS)
            self._check_objective(s, o)
            return o

    def _check_objective(self, s: Session, o: Objective) -> None:
        if not o.key or not o.title:
            raise ValidationError("An objective needs a key and a title.")
        one_of(o.state, models.CONTROL_STATES, "The state")
        o.provisions = self._references(o.provisions)
        o.control_ids = list(dict.fromkeys(self._control(s, c).id for c in o.control_ids or []))

    def _objective_version(self, s: Session, o: Objective, number: int, statement: str, measure: str, comparison: str,
                           target: float, unit: Optional[str], reason: Optional[str]) -> ObjectiveVersion:
        if not (statement or "").strip() or not (measure or "").strip():
            raise ValidationError("Say what must be achieved, and what is measured to show it.")
        one_of(comparison, models.COMPARISONS, "The comparison")
        return self._new(s, ObjectiveVersion(
            objective_id=o.id, number=number, statement=statement.strip(), measure=measure.strip(),
            comparison=comparison, target=_number(target, "The target"), unit=(unit or "").strip() or None,
            change_reason=reason))

    def revise_objective(self, objective: str, reason: str, **fields: Any) -> ObjectiveVersion:
        """A new version: what is not given is as before. Measurements and conclusions on the earlier one are kept,
        and say which version they were on."""
        if not (reason or "").strip():
            raise ValidationError("Say why the objective changed.")
        names = ("statement", "measure", "comparison", "target", "unit")
        unknown = set(fields) - set(names)
        if unknown:
            raise ValidationError(f"Unknown fields: {', '.join(sorted(unknown))}.")
        with self.write(reason) as s:
            o = self._objective(s, objective)
            last = self._objective_versions(s, o.id)[-1]
            new = {n: fields.get(n, getattr(last, n)) for n in names}
            return self._objective_version(s, o, last.number + 1, **new, reason=reason.strip())

    @staticmethod
    def _objective_versions(s: Session, objective_id: str) -> List[ObjectiveVersion]:
        return list(s.scalars(select(ObjectiveVersion).where(ObjectiveVersion.objective_id == objective_id)
                              .order_by(ObjectiveVersion.number)))

    def record_measurement(self, objective: str, value: float, measured_by: str, *, period_start: Any = None,
                           period_end: Any = None, measured_on: Any = None, note: Optional[str] = None,
                           evidence_ids: Sequence[str] = ()) -> Measurement:
        """What was measured against the current target. It concludes nothing."""
        with self.write() as s:
            o = self._objective(s, objective)
            if not (measured_by or "").strip():
                raise ValidationError("Say who measured it.")
            day = happened(measured_on, "measured_on", "when it was measured") or today()
            start, end = _period(period_start, period_end, day)
            return self._new(s, Measurement(
                objective_id=o.id, version_id=self._objective_versions(s, o.id)[-1].id,
                value=_number(value, "The value"), period_start=start, period_end=end,
                measured_by=measured_by.strip(), measured_on=day,
                note=note, evidence_ids=self._evidence(s, evidence_ids)))

    def assess_objective(self, objective: str, conclusion: str, rationale: str, assessed_by: str, *,
                         limitations: Optional[str] = None, measurement_ids: Sequence[str] = (),
                         evidence_ids: Sequence[str] = (), assessed_on: Any = None,
                         review_by: Any = None) -> ObjectiveAssessment:
        """A person's conclusion. That it is met, or partly, rests on measurements or evidence the person names."""
        with self.write() as s:
            o = self._objective(s, objective)
            one_of(conclusion, models.OBJECTIVE_CONCLUSIONS, "The conclusion")
            if not (rationale or "").strip() or not (assessed_by or "").strip():
                raise ValidationError("An assessment needs its rationale and who made it.")
            for m in measurement_ids:
                if self.get(s, Measurement, m).objective_id != o.id:
                    raise ValidationError("A measurement is of another objective.")
            evidence = self._evidence(s, evidence_ids)
            if conclusion in ("MET", "PARTIALLY_MET") and not (measurement_ids or evidence):
                raise ValidationError("That an objective is met rests on measurements or evidence: name them.")
            return self._new(s, ObjectiveAssessment(
                objective_id=o.id, version_id=self._objective_versions(s, o.id)[-1].id, conclusion=conclusion,
                rationale=rationale.strip(), limitations=limitations, measurement_ids=list(measurement_ids),
                evidence_ids=evidence, assessed_by=assessed_by.strip(),
                assessed_on=happened(assessed_on, "assessed_on", "when it was concluded") or today(),
                review_by=date_of(review_by, "review_by")))

    def objectives(self, search: Optional[str] = None, framework: Optional[str] = None) -> List[Objective]:
        with self.read() as s:
            out = list(s.scalars(select(Objective).order_by(Objective.key)))
        if search:
            out = [o for o in out if search.casefold() in f"{o.key} {o.title}".casefold()]
        if framework:
            out = [o for o in out if any(r["framework"] == framework for r in o.provisions or [])]
        return out

    def objective(self, objective: str) -> Dict[str, Any]:
        """An objective with all its versions, measurements and conclusions, oldest first, and its status."""
        with self.read() as s:
            o = self._objective(s, objective)
            versions = self._objective_versions(s, o.id)
            of = {v.id: v for v in versions}
            measurements = self._measurements(s, o.id)
            return {"objective": o, "versions": versions, "measurements": measurements,
                    "reaches_target": {m.id: reaches(of[m.version_id], m.value) for m in measurements},
                    "assessments": self._objective_assessments(s, o.id), "status": self.objective_status(o.id)}

    @staticmethod
    def _measurements(s: Session, objective_id: str) -> List[Measurement]:
        """By the time they are about, then by when they were made: the last is the newest."""
        found = s.scalars(select(Measurement).where(Measurement.objective_id == objective_id)
                          .order_by(Measurement.created_at, Measurement.id))
        return sorted(found, key=lambda m: (m.period_end or m.measured_on, m.measured_on))

    @staticmethod
    def _objective_assessments(s: Session, objective_id: str) -> List[ObjectiveAssessment]:
        return list(s.scalars(select(ObjectiveAssessment).where(ObjectiveAssessment.objective_id == objective_id)
                              .order_by(ObjectiveAssessment.created_at, ObjectiveAssessment.id)))

    def objective_status(self, objective: str, on: Optional[dt.date] = None,
                         controls: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        """What was last concluded, the newest measurement against its target, and what the controls that serve it
        were concluded to be. Side by side: none of them decides another. `controls`: their status, when known."""
        on = on or today()
        with self.read() as s:
            o = self._objective(s, objective)
            versions = self._objective_versions(s, o.id)
            v, of = versions[-1], {x.id: x for x in versions}
            measurements: List[Any] = self._measurements(s, o.id)
            assessments: List[Any] = self._objective_assessments(s, o.id)
            a = assessments[-1] if assessments else None
            behind = [(controls or {}).get(c) or self.status(c, on) for c in o.control_ids or []]
            later = [m for m in measurements if a is not None and m.id not in (a.measurement_ids or [])
                     and _recorded(m) >= _recorded(a)]
            last = measurements[-1] if measurements else None
            times = [audit_sql.aware(x) for x in (
                o.updated_at, *(x.created_at for x in versions),
                *(x.created_at for x in (*measurements, *assessments)))]
            return {
                "objective": {"app": "assurancemesh", "type": "control_objective", "id": o.id,
                              "label": f"{o.key} {o.title}"},
                "key": o.key, "state": o.state, "owner": o.owner, "provisions": o.provisions or [],
                "version": v.number, "statement": v.statement, "measure": v.measure, "comparison": v.comparison,
                "target": v.target, "unit": v.unit,
                "conclusion": a.conclusion if a else "NOT_ASSESSED",
                "assessment_id": a.id if a else None, "assessed_on": a.assessed_on if a else None,
                "assessed_by": a.assessed_by if a else None,
                "on_current_version": a.version_id == v.id if a else None,
                "overdue_review": bool(a and a.review_by and a.review_by < on),
                # measured after the conclusion was made, and off the target
                "missed_since": sum(1 for m in later if not reaches(of[m.version_id], m.value)),
                "last_measurement": {
                    "id": last.id, "value": last.value, "period_start": last.period_start,
                    "period_end": last.period_end, "measured_on": last.measured_on,
                    "reaches_target": reaches(of[last.version_id], last.value),
                    "on_current_version": last.version_id == v.id} if last else None,
                "controls": [{"id": x["control"]["id"], "key": x["key"], "label": x["control"]["label"],
                              "state": x["state"],
                              "dimensions": {d: y["conclusion"] for d, y in x["dimensions"].items()},
                              "open_findings": sum(x["open_findings"].values())} for x in behind],
                "as_of": on, "changed_at": max([t for t in times if t] + [x["changed_at"] for x in behind])}

    def objective_statuses(self, controls: Optional[Sequence[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        known = {x["control"]["id"]: x for x in (self.statuses() if controls is None else controls)}
        return [self.objective_status(o.id, controls=known) for o in self.objectives()]

    # -- findings ---------------------------------------------------------------------------------------------

    FINDING_FIELDS = ("title", "description", "source", "control_id", "implementation_id", "test_id", "report_id",
                      "severity", "owner", "found_on", "due")

    def create_finding(self, key: str, title: str, **fields: Any) -> Finding:
        with self.write() as s:
            return self._add_finding(s, key, title, fields)

    def _add_finding(self, s: Session, key: str, title: str, fields: Dict[str, Any], state: str = "OPEN") -> Finding:
        f = Finding(key=key.strip(), title=title.strip(), found_on=today(), state=state)
        self._apply(f, fields, self.FINDING_FIELDS)
        self._check_finding(s, f)
        return self._new(s, f)

    def update_finding(self, finding_id: str, reason: Optional[str] = None, **fields: Any) -> Finding:
        """A deadline that was set is only moved or removed with a reason; see deadline_changes. So is a finding only
        made less severe, or found later, with one: both make it look better. See finding_changes."""
        reason = (reason or self.caller.reason or "").strip() or None
        with self.write(reason) as s:
            f = self.get(s, Finding, finding_id)
            if f.state == "CLOSED":
                raise ConflictError("The finding is closed; reopen it to change it.")
            due, severity, found = f.due, f.severity, f.found_on
            self._apply(f, fields, self.FINDING_FIELDS)
            if due and f.due != due and not reason:
                raise ValidationError("Say why the deadline is changed.")
            self._check_finding(s, f)
            if not reason and models.SEVERITY.index(f.severity) < models.SEVERITY.index(severity):
                raise ValidationError("Say why the finding is less severe than it was said to be.")
            if not reason and f.found_on > found:
                raise ValidationError("Say why the finding was found later than it was said to be.")
            return f

    def finding_changes(self, finding_id: str) -> List[Dict[str, Any]]:
        """Each change of the finding's severity and of when it was found, oldest first, from the audit log."""
        with self.read() as s:
            self.get(s, Finding, finding_id)
            return self._changes(s, "Finding", finding_id, ("severity", "found_on"))

    def deadline_changes(self, finding_id: str) -> List[Dict[str, Any]]:
        """Each time the finding's deadline was changed, oldest first: what it was and became, why, who and when. Read
        from the audit log, so it also holds the changes an imported list made."""
        with self.read() as s:
            self.get(s, Finding, finding_id)
            return [{"before": e["changes"]["due"][0], "after": e["changes"]["due"][1], "reason": e["reason"],
                     "by": e["actor"], "on": e["timestamp"][:10]}
                    for e in audit_sql.entries(s, models.AUDIT_LOG, entity_type="Finding", entity_id=finding_id)
                    if e["action"] == "UPDATE" and "due" in e["changes"]]

    def _check_finding(self, s: Session, f: Finding) -> None:
        if not f.key or not f.title:
            raise ValidationError("A finding needs a key and a title.")
        one_of(f.source, models.FINDING_SOURCES, "The source")
        one_of(f.severity, models.SEVERITY, "The severity")
        if f.control_id:
            self.get(s, Control, f.control_id)
        if f.test_id and self.get(s, ControlTest, f.test_id).control_id != f.control_id:
            raise ValidationError("The test is of another control.")
        if f.report_id:
            self.get(s, AssuranceReport, f.report_id)

    def set_finding_state(self, finding_id: str, state: str, reason: Optional[str] = None,
                          evidence_ids: Sequence[str] = (), acceptance: Optional[Dict[str, Any]] = None) -> Finding:
        """CLOSED and VERIFIED need evidence. RISK_ACCEPTED needs who accepted it, when, until when and why;
        AssuranceMesh records the decision, it does not make it."""
        with self.write(reason) as s:
            f = self.get(s, Finding, finding_id)
            one_of(state, models.FINDING_STATES, "The state")
            evidence = self._evidence(s, evidence_ids)
            if f.state == "CLOSED" and state != "CLOSED" and not (reason or "").strip():
                raise ValidationError("Say why the finding is reopened.")
            named = {*evidence, *(f.closure_evidence_ids or [])}
            if state in ("VERIFIED", "CLOSED") and not named:
                raise ValidationError("Name the evidence that the finding is remedied.")
            if state in ("VERIFIED", "CLOSED") and all(self.get(s, Evidence, e).state == "INSUFFICIENT" for e in named):
                raise ValidationError("A review found the evidence insufficient: it does not show that the finding is "
                                      "remedied.")
            if state == "RISK_ACCEPTED":
                need = ("decided_by", "decided_on", "until", "justification")
                if not (acceptance and all(str(acceptance.get(k) or "").strip() for k in need)):
                    raise ValidationError(f"An acceptance names {', '.join(need)}.")
                f.acceptance = {k: str(acceptance[k]) for k in need} | {
                    "scope": acceptance.get("scope"), "kind": acceptance.get("kind", "INTERNAL")}
                one_of(f.acceptance["kind"], ("INTERNAL", "CUSTOMER", "REGULATORY"), "The acceptance's kind")
                happened(f.acceptance["decided_on"], "decided_on", "when it was decided")
                date_of(f.acceptance["until"], "until")
            if state in ("VERIFIED", "CLOSED"):
                left = [t.number for t in self._tasks(s, f.id) if t.state not in TASK_FINISHED]
                if left:
                    raise ValidationError(f"These tasks are neither approved nor cancelled: "
                                          f"{', '.join(str(n) for n in left)}.")
            if evidence:
                f.closure_evidence_ids = sorted(set(f.closure_evidence_ids or []) | set(evidence))
            f.closed_on = today() if state == "CLOSED" else None
            f.state = state
            return f

    def findings(self, state: Optional[str] = None, control: Optional[str] = None) -> List[Finding]:
        with self.read() as s:
            q = select(Finding).order_by(Finding.key)
            if state:
                q = q.where(Finding.state == state)
            if control:
                q = q.where(Finding.control_id == self._control(s, control).id)
            return list(s.scalars(q))

    # -- tasks ------------------------------------------------------------------------------------------------

    @staticmethod
    def _tasks(s: Session, finding_id: str) -> List[Task]:
        return list(s.scalars(select(Task).where(Task.finding_id == finding_id).order_by(Task.number)))

    def _task(self, s: Session, task_id: str) -> Task:
        t = self.get(s, Task, task_id)
        self._takes_tasks(self.get(s, Finding, t.finding_id))
        return t

    @staticmethod
    def _takes_tasks(f: Finding) -> None:
        if f.state in ("VERIFIED", "CLOSED"):
            raise ConflictError("The finding is verified or closed; reopen it to change its tasks.")

    @staticmethod
    def _logins(s: Session, kind: str, became: Optional[str] = None) -> Dict[str, str]:
        """From which login each was recorded, by id; `became`: last given that value. Two names typed on one login may
        be one person."""
        log = models.AUDIT_LOG
        q = select(log.c.entity_id, log.c.actor, log.c.actor_id).where(log.c.entity_type == kind).order_by(log.c.seq)
        q = q.where(log.c.action == "CREATE") if became is None else q.where(log.c.changes.contains(became))
        return {r.entity_id: r.actor_id or r.actor for r in s.execute(q)}

    def _account(self) -> Optional[str]:
        """Who is signed in, whatever name is typed. None without a login: then there is only the name."""
        c = self.caller
        return (c.actor_id or c.actor) if c.role is not None else None

    def create_task(self, finding_id: str, what: str, owner: Optional[str] = None, due: Any = None) -> Task:
        """The finding's next step."""
        with self.write() as s:
            f = self.get(s, Finding, finding_id)
            self._takes_tasks(f)
            t = Task(finding_id=f.id, number=max((x.number for x in self._tasks(s, f.id)), default=0) + 1,
                     what=(what or "").strip(), owner=owner, due=date_of(due, "due"))
            if not t.what:
                raise ValidationError("Say what is to be done.")
            return self._new(s, t)

    def update_task(self, task_id: str, reason: Optional[str] = None, **fields: Any) -> Task:
        """What is to be done, by whom, when, and the evidence. Other words are another task: one that was done goes
        back to being worked on. Other evidence needs a new approval."""
        reason = (reason or self.caller.reason or "").strip() or None
        with self.write(reason) as s:
            t = self._task(s, task_id)
            if t.state == "CANCELLED":
                raise ConflictError("The task is cancelled; reopen it to change it.")
            due, what, evidence = t.due, t.what, list(t.evidence_ids or [])
            self._apply(t, fields, ("what", "owner", "due", "evidence_ids"))
            t.what, t.evidence_ids = (t.what or "").strip(), sorted(set(self._evidence(s, t.evidence_ids or [])))
            if not t.what:
                raise ValidationError("Say what is to be done.")
            if due and t.due != due and not reason:
                raise ValidationError("Say why the deadline is changed.")
            if t.what != what and t.state in ("DONE", "APPROVED"):
                if not reason:
                    raise ValidationError("Say why a task that was done is changed.")
                self._not_done(t, "IN_PROGRESS")
            elif t.evidence_ids != evidence and t.state == "APPROVED":
                t.state = "DONE"
            if t.what != what or t.evidence_ids != evidence:
                t.version += 1
            return t

    @staticmethod
    def _not_done(t: Task, state: str) -> None:
        t.state, t.done_by, t.done_on, t.done_account = state, None, None, None

    def set_task_state(self, task_id: str, state: str, reason: Optional[str] = None) -> Task:
        """OPEN, IN_PROGRESS or CANCELLED. Done is said with report_task, and approved with decide_task."""
        reason = (reason or self.caller.reason or "").strip() or None
        with self.write(reason) as s:
            t = self._task(s, task_id)
            one_of(state, ("OPEN", "IN_PROGRESS", "CANCELLED"), "The state")
            if not reason and state == "CANCELLED":
                raise ValidationError("Say why the task is cancelled.")
            if not reason and t.state in ("DONE", *TASK_FINISHED):
                raise ValidationError("Say why the task is reopened.")
            outcome = reason if state == "CANCELLED" else None if t.state == "CANCELLED" else t.outcome
            if outcome != t.outcome:
                t.outcome, t.version = outcome, t.version + 1
            self._not_done(t, state)
            return t

    def report_task(self, task_id: str, done_by: str, outcome: str, evidence_ids: Sequence[str] = (),
                    done_on: Any = None) -> Task:
        """That the task is done, and by whom. It then waits for someone else's approval."""
        with self.write() as s:
            t = self._task(s, task_id)
            if t.state not in ("OPEN", "IN_PROGRESS"):
                raise ConflictError("The task is already done or cancelled; reopen it first.")
            if not (done_by or "").strip():
                raise ValidationError("Say who did it.")
            if not (outcome or "").strip():
                raise ValidationError("Say what was done.")
            on = date_of(done_on, "done_on") or today()
            if on > today():
                raise ValidationError("A task cannot be done in the future.")
            evidence = sorted(set(t.evidence_ids or []) | set(self._evidence(s, evidence_ids)))
            if t.outcome != outcome.strip() or evidence != (t.evidence_ids or []):
                t.version += 1
            t.outcome, t.evidence_ids = outcome.strip(), evidence
            t.state, t.done_by, t.done_on, t.done_account = "DONE", done_by.strip(), on, self._account()
            return t

    def decide_task(self, task_id: str, version: int, decision: str, decided_by: str,
                    comment: Optional[str] = None) -> Task:
        """Approves the version of a task that was read, or sends it back with a reason. Nobody approves their own work:
        not under the name that did it, nor, with a login, from the account that reported it."""
        with self.write() as s:
            t = self._task(s, task_id)
            one_of(decision, models.TASK_DECISIONS, "The decision")
            if t.state != "DONE":
                raise ConflictError("Only a task that is done and not yet approved can be decided on.")
            if version != t.version:
                raise ConflictError(f"The task was changed: it is now version {t.version}. Read it again first.")
            who, comment = (decided_by or "").strip(), (comment or "").strip() or None
            if not who:
                raise ValidationError("Say who decides.")
            if decision == "SENT_BACK" and not comment:
                raise ValidationError("Say why it is sent back.")
            if decision == "APPROVED" and (_name(who) == _name(t.done_by) or
                                           (t.done_account is not None and t.done_account == self._account())):
                raise ValidationError("Nobody approves their own work: someone else than the one who did it must.")
            self._new(s, TaskDecision(task_id=t.id, version=t.version, decision=decision, comment=comment,
                                      decided_by=who, decided_on=today(), what=t.what, outcome=t.outcome,
                                      evidence_ids=list(t.evidence_ids or []), done_by=t.done_by))
            if decision == "APPROVED":
                t.state = "APPROVED"
            else:
                self._not_done(t, "IN_PROGRESS")
            return t

    def tasks(self, finding: Optional[str] = None, owner: Optional[str] = None,
              within_days: Optional[int] = None) -> List[Dict[str, Any]]:
        """The tasks with their finding and decisions. With within_days, those to be reminded of: late, due within that
        many days, or waiting for approval."""
        on = today()
        with self.read() as s:
            q = select(Task, Finding).join(Finding, Task.finding_id == Finding.id).order_by(Finding.key, Task.number)
            if finding:
                q = q.where(or_(Finding.id == finding, Finding.key == finding))
            decisions: Dict[str, List[TaskDecision]] = {}
            for d in s.scalars(select(TaskDecision).order_by(TaskDecision.created_at)):
                decisions.setdefault(d.task_id, []).append(d)
            did = self._logins(s, "Task", '"DONE"]')
            said = self._logins(s, "TaskDecision")
            out: List[Dict[str, Any]] = [
                   {"task": t, "key": f"{f.key}/{t.number}", "finding": {"id": f.id, "key": f.key, "title": f.title},
                    "decisions": decisions.get(t.id, []),
                    "overdue": bool(t.due and t.due < on and t.state in TASK_TO_DO),
                    "same_login": t.state == "APPROVED" and bool(did.get(t.id)) and did[t.id] == said.get(
                        decisions[t.id][-1].id if decisions.get(t.id) else ""),
                    "soon": bool(within_days is not None and t.due and t.state in TASK_TO_DO
                                 and on <= t.due <= on + dt.timedelta(days=within_days))}
                   for t, f in s.execute(q)]
        if owner:
            out = [x for x in out if _name(x["task"].owner) == _name(owner)]
        if within_days is not None:
            out = [x for x in out if x["overdue"] or x["soon"] or x["task"].state == "DONE"]
        return out

    # -- assurance reports and evidence ------------------------------------------------------------------------

    REPORT_FIELDS = ("report_type", "issuer", "subject", "period_start", "period_end", "issued", "expires", "opinion",
                     "scope", "carve_outs", "user_entity_controls", "exceptions", "control_ids", "bridge_until",
                     "bridge_reference")

    def register_report(self, title: str, kind: str, reference: str, **fields: Any) -> AssuranceReport:
        with self.write() as s:
            return self._add_report(s, title, kind, reference, fields)

    def _add_report(self, s: Session, title: str, kind: str, reference: str, fields: Dict[str, Any]) -> AssuranceReport:
        r = AssuranceReport(title=title.strip(), kind=kind, reference=reference.strip())
        self._apply(r, fields, self.REPORT_FIELDS)
        self._check_report(s, r)
        return self._new(s, r)

    def _check_report(self, s: Session, r: AssuranceReport) -> None:
        one_of(r.kind, models.REPORT_KINDS, "The kind")
        if not r.title or not r.reference:
            raise ValidationError("A report needs a title and where the approved copy is kept.")
        if r.kind in ("ISAE_3402", "SOC_1", "SOC_2") and r.report_type == "NOT_APPLICABLE":
            raise ValidationError("Say whether it is a type 1 (design at a date) or type 2 (operation over a "
                                  "period) report.")
        if r.report_type == "TYPE_2" and not (r.period_start and r.period_end):
            raise ValidationError("A type 2 report covers a period: give its start and end.")
        if r.period_start and r.period_end and r.period_end < r.period_start:
            raise ValidationError("The period ends before it starts.")
        r.subject = ref(r.subject, "The subject", "contractmesh", ("supplier",)) if r.subject else None
        for c in r.control_ids or []:
            self.get(s, Control, c)
        if r.bridge_until and not (r.period_end and (r.bridge_reference or "").strip()):
            raise ValidationError("A bridge letter follows a report's period: give the period's end, and where the "
                                  "letter is.")
        if r.bridge_until and r.period_end and r.bridge_until <= r.period_end:
            raise ValidationError("The bridge letter covers to a day after the report's period.")
        r.user_entity_refs = _with_ids(r.user_entity_controls or [], r.user_entity_refs or [])
        for e in r.exceptions or []:
            if not (isinstance(e, dict) and str(e.get("text") or "").strip()):
                raise ValidationError("An exception in a report needs its text.")

    def review_report(self, report_id: str, conclusion: str, reviewed_by: str, reviewed_on: Any = None,
                      **fields: Any) -> AssuranceReport:
        """What the report shows for us, by someone who read it. It shows nothing for a control not in it. The newest
        review is the report's; the earlier ones stay as history."""
        with self.write() as s:
            r = self.get(s, AssuranceReport, report_id)
            before = self._report_reviews(s, r, keep=True)
            if not (conclusion or "").strip() or not (reviewed_by or "").strip():
                raise ValidationError("A review needs its conclusion and who made it.")
            self._apply(r, fields, ("carve_outs", "user_entity_controls", "exceptions", "control_ids", "scope",
                                    "bridge_until", "bridge_reference"))
            self._check_report(s, r)
            r.conclusion, r.reviewed_by = conclusion.strip(), reviewed_by.strip()
            r.reviewed_on = happened(reviewed_on, "reviewed_on", "when it was reviewed") or today()
            self._new(s, self._review_of_report(r, len(before) + 1))
            return r

    LOOKED_AT_IN_REPORT = ("opinion", "scope", "carve_outs", "user_entity_controls", "exceptions", "control_ids",
                           "bridge_until")

    def _review_of_report(self, r: AssuranceReport, number: int) -> ReportReview:
        said = {name: getattr(r, name) for name in self.LOOKED_AT_IN_REPORT}
        return ReportReview(
            report_id=r.id, number=number, conclusion=r.conclusion or "", reviewed_by=r.reviewed_by,
            reviewed_on=r.reviewed_on or _day(r),
            looked_at={k: v.isoformat() if isinstance(v, dt.date) else v for k, v in said.items()})

    def _report_reviews(self, s: Session, r: AssuranceReport, keep: bool = False) -> List[ReportReview]:
        """The reviews, oldest first. One from before there was a history is known from the report itself."""
        found = list(s.scalars(select(ReportReview).where(ReportReview.report_id == r.id)
                               .order_by(ReportReview.number)))
        if not found and r.reviewed_by:
            found = [self._review_of_report(r, 1)]
            if keep:
                self._new(s, found[0])
        return found

    def report_history(self, report_id: str) -> List[ReportReview]:
        """Every review of the report, oldest first."""
        with self.read() as s:
            return self._report_reviews(s, self.get(s, AssuranceReport, report_id))

    def reports(self) -> List[AssuranceReport]:
        with self.read() as s:
            return list(s.scalars(select(AssuranceReport).order_by(AssuranceReport.issued.desc().nulls_last())))

    def register_evidence(self, title: str, reference: str, **fields: Any) -> Evidence:
        with self.write() as s:
            e = Evidence(title=title.strip(), reference=reference.strip())
            self._apply(e, fields, ("source", "period_start", "period_end", "expires", "limitations", "control_ids"))
            self._check_evidence(s, e)
            return self._new(s, e)

    def _check_evidence(self, s: Session, e: Evidence) -> None:
        if not e.title or not e.reference:
            raise ValidationError("Evidence needs a title and where it is kept.")
        if e.period_start and e.period_end and e.period_end < e.period_start:
            raise ValidationError("The period ends before it starts.")
        for c in e.control_ids or []:
            self.get(s, Control, c)

    def review_evidence(self, evidence_id: str, state: str, reviewed_by: str, limitations: Optional[str] = None,
                        reviewed_on: Any = None) -> Evidence:
        """The newest review is the evidence's state; the earlier ones stay as history."""
        with self.write() as s:
            e = self.get(s, Evidence, evidence_id)
            before = self._reviews(s, e, keep=True)
            one_of(state, ("REVIEWED", "SUPPORTS_CONTROL", "INSUFFICIENT"), "The review")
            if not (reviewed_by or "").strip():
                raise ValidationError("Say who reviewed it.")
            if state == "SUPPORTS_CONTROL" and not e.control_ids:
                raise ValidationError("Name the controls it supports.")
            if state == "INSUFFICIENT" and not (limitations or e.limitations or "").strip():
                raise ValidationError("Say why it is not enough (limitations).")
            e.state, e.reviewed_by = state, reviewed_by.strip()
            e.reviewed_on = happened(reviewed_on, "reviewed_on", "when it was reviewed") or today()
            if limitations is not None:
                e.limitations = limitations
            e.corrected_since_review = False
            self._new(s, self._review_of(e, len(before) + 1))
            return e

    CORRECTABLE = ("title", "reference", "source", "period_start", "period_end", "expires", "control_ids")
    LOOKED_AT = ("reference", "source", "period_start", "period_end", "control_ids")   # a review rests on these

    def _facts(self, e: Evidence) -> Dict[str, Any]:
        """What the reference says, as it is stored in the history."""
        out = {name: getattr(e, name) for name in self.CORRECTABLE}
        return {k: v.isoformat() if isinstance(v, dt.date) else sorted(v or []) if k == "control_ids" else v
                for k, v in out.items()}

    def _review_of(self, e: Evidence, number: int) -> EvidenceReview:
        return EvidenceReview(evidence_id=e.id, number=number, state=e.state, limitations=e.limitations,
                              reviewed_by=e.reviewed_by, reviewed_on=e.reviewed_on, looked_at=self._facts(e))

    def _reviews(self, s: Session, e: Evidence, keep: bool = False) -> List[EvidenceReview]:
        """The reviews, oldest first. One from before there was a history is known from the evidence itself, and is
        stored as the first (`keep`) before anything is changed."""
        found = list(s.scalars(select(EvidenceReview).where(EvidenceReview.evidence_id == e.id)
                               .order_by(EvidenceReview.number)))
        if not found and e.reviewed_by:
            found = [self._review_of(e, 1)]
            if keep:
                self._new(s, found[0])
        return found

    def correct_evidence(self, evidence_id: str, reason: str, **fields: Any) -> Evidence:
        """Corrects what was registered wrongly. What it was, who corrected it and why is kept. The review stays, but
        is marked when what it looked at is no longer what is registered. Limitations are changed by a review."""
        if not (reason or "").strip():
            raise ValidationError("Say why it is corrected.")
        with self.write(reason) as s:
            e = self.get(s, Evidence, evidence_id)
            reviews = self._reviews(s, e, keep=True)
            before = self._facts(e)
            for name in ("title", "reference"):
                if name in fields:
                    fields[name] = str(fields[name] or "").strip()
            self._apply(e, fields, self.CORRECTABLE)
            self._check_evidence(s, e)
            if e.state == "SUPPORTS_CONTROL" and not e.control_ids:
                raise ValidationError("Name the controls it supports.")
            after = self._facts(e)
            changes = {k: [before[k], after[k]] for k in after if after[k] != before[k]}
            if not changes:
                raise ValidationError("Nothing is changed.")
            if reviews and set(changes) & set(self.LOOKED_AT):
                e.corrected_since_review = True
            self._new(s, EvidenceCorrection(
                evidence_id=e.id, changes=changes, reason=reason.strip(), after_review=len(reviews),
                corrected_by=self.caller.actor or self.local_actor))
            return e

    def evidence_history(self, evidence_id: str) -> Dict[str, Any]:
        """The evidence, with every review and correction of it, oldest first."""
        with self.read() as s:
            e = self.get(s, Evidence, evidence_id)
            corrections = select(EvidenceCorrection).where(EvidenceCorrection.evidence_id == e.id)
            return {"evidence": e, "reviews": self._reviews(s, e),
                    "corrections": list(s.scalars(corrections.order_by(EvidenceCorrection.created_at)))}

    def evidence(self, control: Optional[str] = None) -> List[Evidence]:
        with self.read() as s:
            c = self._control(s, control) if control else None
            return [e for e in s.scalars(select(Evidence).order_by(Evidence.title))
                    if c is None or c.id in (e.control_ids or [])]

    @staticmethod
    def evidence_state(e: Evidence, on: Optional[dt.date] = None) -> str:
        return "EXPIRED" if e.expires and e.expires < (on or today()) else e.state

    # -- overview -----------------------------------------------------------------------------------------------

    def overview(self, within_days: int = 30) -> Dict[str, Any]:
        """What needs attention. Counts and lists only."""
        on = today()
        statuses = self.statuses()
        with self.read() as s:
            controls = list(s.scalars(select(Control).order_by(Control.key)))
            places = _by_control(s.scalars(select(Implementation)))
            tests = _by_control(s.scalars(select(ControlTest)))
            reports = list(s.scalars(select(AssuranceReport)))
            evidence = list(s.scalars(select(Evidence)))
            findings = [f for f in s.scalars(select(Finding)) if f.state not in ("CLOSED", "VERIFIED")]

        missing = {c.id: periods.missing(c, places.get(c.id, []), tests.get(c.id, []), evidence, on) for c in controls}

        def brief(x: Dict[str, Any]) -> Dict[str, Any]:
            return {"id": (x.get("control") or x["objective"])["id"], "key": x["key"]}
        remind = self.tasks(within_days=within_days)

        def task(x: Dict[str, Any]) -> Dict[str, Any]:
            t = x["task"]
            return {"id": t.id, "key": x["key"], "title": t.what, "owner": t.owner, "due": t.due}
        objectives = [x for x in self.objective_statuses(statuses) if x["state"] == "ACTIVE"]
        oe = "OPERATING_EFFECTIVENESS"
        return {
            "controls": len(statuses),
            "by_dimension": {d: _count(x["dimensions"][d]["conclusion"] for x in statuses) for d in models.DIMENSIONS},
            "no_operating_evidence": [brief(x) for x in statuses if x["dimensions"][oe]["conclusion"] == "NOT_ASSESSED"
                                      and x["state"] == "ACTIVE"],
            "ineffective": [brief(x) for x in statuses
                            if any(v["conclusion"] == "INEFFECTIVE" for v in x["dimensions"].values())],
            "insufficient_evidence": [brief(x) for x in statuses if any(
                v["conclusion"] == "INSUFFICIENT_EVIDENCE" for v in x["dimensions"].values())],
            "failed_tests_since_assessment": [brief(x) for x in statuses
                                              if any(v.get("failed_tests_since") for v in x["dimensions"].values())],
            "weak_basis": [brief(x) for x in statuses if any(v.get("weak_basis") for v in x["dimensions"].values())],
            "assessed_on_an_older_version": [brief(x) for x in statuses if any(
                v.get("on_current_version") is False for v in x["dimensions"].values())],
            "reviews_overdue": [brief(x) for x in statuses
                                if any(v.get("overdue_review") for v in x["dimensions"].values())],
            "objectives": len(objectives),
            "by_objective": _count(x["conclusion"] for x in objectives),
            "objectives_not_met": [brief(x) for x in objectives if x["conclusion"] == "NOT_MET"],
            "objectives_missed_since": [brief(x) for x in objectives if x["missed_since"]],
            # said to be met, while a control that serves it was concluded not to work
            "objectives_control_fails": [brief(x) for x in objectives if x["conclusion"] in ("MET", "PARTIALLY_MET")
                                         and any("INEFFECTIVE" in c["dimensions"].values() for c in x["controls"])],
            "objectives_overdue": [brief(x) for x in objectives if x["overdue_review"]],
            "objectives_on_an_older_version": [brief(x) for x in objectives if x["on_current_version"] is False],
            "objectives_without_control": [brief(x) for x in objectives
                                           if not any(c["state"] == "ACTIVE" for c in x["controls"])],
            "objectives_not_assessed": [brief(x) for x in objectives
                                        if x["conclusion"] in ("NOT_ASSESSED", "INSUFFICIENT_EVIDENCE")],
            "open_findings": _count(f.severity for f in findings),
            "findings_overdue": [{"id": f.id, "key": f.key, "due": f.due} for f in findings if f.due and f.due < on],
            "findings_soon": [{"id": f.id, "key": f.key, "due": f.due} for f in findings
                              if f.due and on <= f.due <= on + dt.timedelta(days=within_days)],
            "tasks_overdue": [task(x) for x in remind if x["overdue"]],
            "tasks_soon": [task(x) for x in remind if x["soon"]],
            "tasks_to_approve": [task(x) for x in remind if x["task"].state == "DONE"],
            "acceptances_expired": [{"id": f.id, "key": f.key} for f in findings if f.state == "RISK_ACCEPTED"
                                    and f.acceptance and (date_of(f.acceptance["until"], "until") or on) < on],
            # periods without proof that the control ran: to look into, not a conclusion
            "missing_periods": [{"id": c.id, "key": c.key, "periods": missing[c.id]} for c in controls
                                if missing[c.id]],
            "reports_expiring": _expiring(reports, on, within_days),
            "reports_expired": [{"id": r.id, "title": r.title, "expires": r.expires} for r in reports
                                if r.expires and r.expires < on],
            "reports_not_reviewed": [{"id": r.id, "title": r.title} for r in reports if not r.reviewed_by],
            "evidence_expired": [{"id": e.id, "title": e.title} for e in evidence
                                 if self.evidence_state(e, on) == "EXPIRED"],
            "evidence_expiring": _expiring(evidence, on, within_days),
            "evidence_corrected": [{"id": e.id, "title": e.title} for e in evidence if e.corrected_since_review],
            **self.policy_attention(within_days, on),
            **self.rule_attention(on),
        }

    # -- backup and restore -----------------------------------------------------------------------------------

    def backup(self, target: str) -> Dict[str, Any]:
        self.need("admin")
        out = backups.backup(self.sessions, target)
        self.record_event("BACKUP", "database", None, {"audit_entries": out["audit_entries"]})
        return out

    def restore(self, source: str, replace: bool = False) -> Dict[str, Any]:
        """Every API token and session is ended: one revoked after the backup was made would otherwise be
        valid again."""
        self.need("admin")
        out = backups.restore(self.sessions, source, db.prepare, replace)
        self.record_event("RESTORE", "database", None, {"audit_entries": out["audit_entries"]})
        with self.write("Restored from a backup") as s:
            valid = list(s.scalars(select(models.ApiToken).where(models.ApiToken.revoked.is_(False))))
            for t in valid:
                t.revoked = True
            ended = self.sso_sessions.end_all(s)
        return {**out, "tokens_revoked": len(valid), "sessions_ended": ended}

    # -- tokens and the audit log ---------------------------------------------------------------------------

    def create_token(self, name: str, role: str, days: Optional[int] = 90) -> str:
        self.need("admin")
        one_of(role, ROLES.names, "The role")
        if days is not None and not 1 <= days <= 3650:
            raise ValidationError("A token lasts from 1 to 3650 days.")
        token = new_token("am_")
        with self.write() as s:
            self._new(s, models.ApiToken(name=name.strip(), role=role, token_hash=token_hash(token),
                                         expires=audit_sql.now() + dt.timedelta(days=days) if days else None))
        return token

    def revoke_token(self, name: str) -> None:
        self.need("admin")
        with self.write() as s:
            t = s.scalar(select(models.ApiToken).where(models.ApiToken.name == name))
            if t is None:
                raise NotFoundError(f"No token named {name!r}.")
            t.revoked = True

    def resolve_token(self, token: str) -> models.ApiToken:
        with self.read() as s:
            t = s.scalar(select(models.ApiToken).where(models.ApiToken.token_hash == token_hash(token or "-")))
            expires = audit_sql.aware(t.expires) if t is not None else None
            if t is None or t.revoked or (expires is not None and expires < audit_sql.now()):
                raise AuthenticationError("The token is not valid.")
            return t

    # -- single sign-on sessions -------------------------------------------------------------------------------

    def start_session(self, external_id: str, username: str, role: str, hours: float) -> Dict[str, Any]:
        """A session for someone the identity provider signed in; the token is shown once. Needs no role:
        the sign-in itself decided it."""
        one_of(role, ROLES.names, "The role")
        return self.sso_sessions.start(self.caller, external_id, username, role, hours)

    def end_session(self, token: str) -> None:
        self.sso_sessions.end(self.caller, token)

    def resolve_bearer(self, token: str) -> Caller:
        """Who a bearer token is: an API token (token:<name>) or a person's session (their name and issuer|subject)."""
        if self.sso_sessions.is_session(token):
            return self.sso_sessions.resolve(token)
        record = self.resolve_token(token)
        return Caller(actor=f"token:{record.name}", actor_id=record.id, role=record.role)

    def audit_log(self, **filters: Any) -> List[Dict[str, Any]]:
        self.need("admin")
        with self.read() as s:
            return audit_sql.entries(s, models.AUDIT_LOG, **filters)

    def verify_audit(self) -> Dict[str, Any]:
        with self.read() as s:
            return audit_rows.verify(s)

    def record_event(self, action: str, entity_type: str, entity_id: Optional[str], details: Dict[str, Any]) -> None:
        with self.sessions() as s, s.begin():
            s.info.update(self.caller.audit_info())
            audit_sql.append(s, models.AUDIT_LOG, action, entity_type, entity_id, details)

    def count(self, cls: Type[Any]) -> int:
        with self.read() as s:
            return int(s.scalar(select(func.count()).select_from(cls)) or 0)

    EXPORT_COLUMNS: ClassVar[Sequence[str]] = (
        "key", "title", "kind", "owner", "version", "design", "implementation", "operating_effectiveness",
        "tests", "failed_tests", "exception_rate", "open_findings", "frameworks", "as_of", "places", "assessed_on",
        "period_start", "period_end", "last_test", "failed_since", "on_current_version", "weak_basis",
        "not_assessed_in", "missing_periods")

    def export_rows(self) -> List[Dict[str, Any]]:
        rows = []
        for c in self.controls():
            st = self.status(c.id)
            d = st["dimensions"]
            works = d["OPERATING_EFFECTIVENESS"]
            rows.append({"key": c.key, "title": c.title, "kind": c.kind, "owner": c.owner, "version": st["version"],
                         "design": d["DESIGN"]["conclusion"], "implementation": d["IMPLEMENTATION"]["conclusion"],
                         "operating_effectiveness": d["OPERATING_EFFECTIVENESS"]["conclusion"],
                         "tests": st["tests"]["performed"], "failed_tests": st["tests"]["failed"],
                         "exception_rate": st["tests"]["exception_rate"],
                         "open_findings": sum(st["open_findings"].values()),
                         "frameworks": "; ".join(f"{r['framework']} {r['version']} {r['ref']}"
                                                 for r in c.framework_refs or []),
                         # what the conclusion that it works rests on, and what speaks against it
                         "as_of": st["as_of"], "assessed_on": works.get("assessed_on"),
                         "places": "; ".join(i["scope"] for i in st["implementations"] if i["state"] != "RETIRED"),
                         "period_start": works.get("period_start"), "period_end": works.get("period_end"),
                         "last_test": st["tests"]["last"], "failed_since": works.get("failed_tests_since"),
                         "on_current_version": works.get("on_current_version"),
                         "weak_basis": "; ".join(works.get("weak_basis") or []),
                         "not_assessed_in": "; ".join(works.get("not_assessed_in") or []),
                         "missing_periods": "; ".join(
                             f"{x['scope']} {x['period']}" + (" (in part)" if x["partly"] else "")
                             for x in st["missing_periods"])})
        return rows


def _expiring(rows: Iterable[Any], on: dt.date, within_days: int) -> List[Dict[str, Any]]:
    """The reports or evidence that still count, but not for much longer."""
    return [{"id": x.id, "title": x.title, "expires": x.expires} for x in rows
            if x.expires and on <= x.expires <= on + dt.timedelta(days=within_days)]


def reaches(version: ObjectiveVersion, value: float) -> bool:
    """Whether what was measured reaches the target of that version. A comparison of two numbers, no conclusion."""
    return value >= version.target if version.comparison == "AT_LEAST" else value <= version.target


def _with_ids(texts: Sequence[str], before: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each text with an id. One that is as before keeps its id; so does one that was corrected in its place."""
    left = {x["text"]: x["id"] for x in before}
    ids = [left.pop(text, None) for text in texts]
    if len(texts) == len(before):
        ids = [i or left.pop(before[n]["text"], None) for n, i in enumerate(ids)]
    return [{"id": i or audit_sql.new_id(), "text": text} for i, text in zip(ids, texts, strict=True)]


def _name(name: Optional[str]) -> str:
    return " ".join((name or "").split()).casefold()


def _number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValidationError(f"{what} must be a number.")
    return float(value)


def _recorded(x: Any) -> dt.datetime:
    return audit_sql.aware(x.created_at) or audit_sql.now()


def _day(x: Any) -> dt.date:
    """The day it was recorded here, on this computer's clock: it can say that it is from an earlier one."""
    return _recorded(x).astimezone().date()


def _by_control(rows: Iterable[Any]) -> Dict[str, List[Any]]:
    out: Dict[str, List[Any]] = {}
    for x in rows:
        out.setdefault(x.control_id, []).append(x)
    return out


def _count(values: Any) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out
