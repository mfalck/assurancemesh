"""
Rules that are checked automatically, from what is recorded here.

- A rule is a sentence with numbers in it, such as "no finding of severity high or worse has been open for more than
  14 days". Its answer is worked out each time it is read, and is never typed: met, not met or unknown.
- UNKNOWN is said when what would show it is missing or too old. A rule is never met because nothing was recorded: an
  empty list of findings counts only when something shows that someone looked.
- What is known to be wrong counts, however old it is: a test that failed is not forgotten because it was long ago.
- It concludes nothing. No control, objective, finding or risk changes because of a rule; a person looks into it.
- check_rules keeps the answers, once a day for each rule and whenever one changes, so that it can be shown later what
  was known when. A new limit is a new version, with a reason.
"""

import datetime as dt
from typing import Any, Dict, List, Optional, Sequence, Tuple

from coremesh.errors import ConflictError, NotFoundError, ValidationError
from coremesh.values import date_of, one_of
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .models import (
    AssuranceReport,
    Control,
    ControlTest,
    Evidence,
    Finding,
    Implementation,
    Rule,
    RuleCheck,
    RuleVersion,
    Scan,
    ScanSource,
    Vulnerability,
)

LONGEST = 3650                                 # days
STATEMENTS = {
    "FINDINGS_OPEN": "No finding of severity {severity} or worse has been open for more than {days} days",
    "VULNERABILITIES_OPEN": "No vulnerability of severity {severity} or worse has been open for more than {days} days",
    "PROOF_AGE": "Each control has proof that it ran, at most {days} days old",
    "TEST_AGE": "The newest test of each control did not fail, and is at most {days} days old",
    "REPORT_AGE": "Each control is covered by a reviewed assurance report whose period ended at most {days} days ago",
    "OBJECTIVE_TARGET": "The newest measurement reaches the objective's target, and is at most {days} days old",
}
# what is said about each thing that was looked at. Those that speak against the rule, those that leave it unknown, and
# those that only explain it
AGAINST = {
    "FINDING_LATE": "{what}: open for {days} days",
    "VULNERABILITIES_LATE": "{what}: {count} open too long. The oldest, for {days} days: {example}",
    "NO_PROOF": "{what}: no proof with a period",
    "PROOF_OLD": "{what}: the newest proof is from {date}",
    "TEST_FAILED": "{what}: the newest test failed, {date}",
    "NO_REPORT": "{what}: no reviewed report with a period",
    "REPORT_OLD": "{what}: the period of the newest report ended {date}",
    "REPORT_ADVERSE": "{what}: the newest report has an adverse opinion or none, {date}",
    "OFF_TARGET": "{what}: {value} does not reach the target, {date}",
}
MISSING = {
    "NEVER_LOOKED": "{what}: nothing shows that anyone looked",
    "LOOKED_LONG_AGO": "{what}: the newest that shows that someone looked is from {date}",
    "NO_CONTROL_NAMED": "{what}: open for {days} days and names no control, so it may belong here",
    "NO_SCAN": "{what}: no scan is about it",
    "NO_COMPLETE_SCAN": "{what}: no complete scan, so it may have missed some",
    "HOSTS_GONE": "{what}: {count} hosts were not in a complete scan ({date}), and nobody has confirmed that they are "
                  "gone: {example}",
    "SCAN_EMPTY": "{what}: the complete scan of {date} had nothing in it, and nobody has confirmed that it is right",
    "SCAN_OLD": "{what}: the newest complete scan is from {date}",
    "AGE_UNKNOWN": "{what}: {count} open, where nothing says when they were first found",
    "REPORT_TYPE_1": "{what}: the report is a type 1, which says nothing about whether the control works, {date}",
    "NO_TEST_THERE": "{what}: no test of whether it works there",
    "NO_TEST": "{what}: no test of whether it works",
    "TEST_OLD": "{what}: the newest test is from {date}",
    "NO_MEASUREMENT": "{what}: no measurement",
    "MEASUREMENT_OLD": "{what}: the newest measurement is from {date}",
    "EARLIER_TARGET": "{what}: the newest measurement was made against an earlier target, {date}",
    "NOTHING_ACTIVE": "Nothing that the rule is about is active",
}
NOTES = {
    "ACCEPTED": "{what}: the risk is accepted until {date}, so it is not counted",
    "RETIRED": "{what}: retired, so it is left out",
    "REPORT_QUALIFIED": "{what}: the newest report has reservations, {date}",
    "REPORT_EXCEPTIONS": "{what}: the newest report names {count} controls with exceptions, {date}",
    "REPORT_LEAVES_OUT": "{what}: the newest report does not cover {example}",
    "BRIDGE_LETTER": "{what}: the supplier's own letter covers to {date}. It is not an auditor's, so it does not count",
    "WITH_EXCEPTIONS": "{what}: the newest test passed with exceptions, {date}",
}
LOOKS = ("FINDINGS_OPEN", "VULNERABILITIES_OPEN")      # those with a severity, that need someone to have looked lately
REASONS = {**AGAINST, **MISSING, **NOTES}
SETTINGS = ("days", "severity", "fresh_days", "control_ids", "objective_id")


def _today() -> dt.date:
    return dt.date.today()


def _text(value: Any) -> str:
    return str(value or "").strip()


def _because(code: str, what: str = "", **values: Any) -> Dict[str, Any]:
    """One reason, as it is stored: the code, and the values its sentence needs."""
    return {"code": code, "what": what, **{k: str(v) if isinstance(v, dt.date) else v for k, v in values.items()}}


def sentence(reason: Dict[str, Any]) -> str:
    return REASONS[reason["code"]].format(**reason)


def outcome_of(reasons: Sequence[Dict[str, Any]]) -> str:
    codes = {r["code"] for r in reasons}
    return "NOT_MET" if codes & set(AGAINST) else "UNKNOWN" if codes & set(MISSING) else "MET"


class Recorded:
    """What is recorded, read once for all the rules, and what each kind of rule makes of it."""

    def __init__(self, s: Session, on: dt.date):
        self.on = on
        self.controls = {c.id: c for c in s.scalars(select(Control))}
        self.tests = [t for t in s.scalars(select(ControlTest)) if t.result != "NOT_PERFORMED" and t.performed_on <= on]
        self.places = list(s.scalars(select(Implementation)))
        self.evidence = [e for e in s.scalars(select(Evidence)) if e.state != "INSUFFICIENT"]
        self.reports = [r for r in s.scalars(select(AssuranceReport))
                        if r.reviewed_by and r.period_end and r.period_end <= on]
        self.findings = [f for f in s.scalars(select(Finding)) if f.state not in ("VERIFIED", "CLOSED")]
        self.sources = [x for x in s.scalars(select(ScanSource).order_by(ScanSource.name)) if x.state == "ACTIVE"]
        self.whole_scans: Dict[str, dt.date] = {}                # source -> the day of its newest complete scan
        for source_id, day in s.execute(select(Scan.source_id, Scan.scanned_on).where(Scan.complete)):
            if day <= on:
                self.whole_scans[source_id] = max(day, self.whole_scans.get(source_id, day))
        self.open: Dict[str, List[Any]] = {}
        for v in s.execute(select(
                Vulnerability.source_id, Vulnerability.severity, Vulnerability.first_found, Vulnerability.dated,
                Vulnerability.host, Vulnerability.title).where(Vulnerability.state == "OPEN")):
            self.open.setdefault(v.source_id, []).append(v)

    def age(self, day: dt.date) -> int:
        return (self.on - day).days

    def _documents(self, control_id: str) -> List[dt.date]:
        """The last day each piece of evidence speaks for: never later than the day it was registered."""
        return [min(e.period_end, e.created_at.date()) for e in self.evidence
                if e.period_end and control_id in (e.control_ids or [])]

    def looked(self, control_id: str) -> Optional[dt.date]:
        """The last day something shows that someone looked: evidence, or a test of any kind."""
        return max([*self._documents(control_id),
                    *(t.performed_on for t in self.tests if t.control_id == control_id)], default=None)

    def proof(self, control_id: str, place: Optional[str] = None) -> Optional[dt.date]:
        """The last day something shows that the control ran, at that place. Evidence, and a test that names no place,
        is about them all."""
        ran = (t for t in self.tests if t.control_id == control_id and t.dimension == "OPERATING_EFFECTIVENESS"
               and (place is None or t.implementation_id in (None, place)))
        return max([*self._documents(control_id), *(min(t.period_end or t.performed_on, t.performed_on) for t in ran)],
                   default=None)

    def check(self, kind: str, v: RuleVersion, objective: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if kind == "OBJECTIVE_TARGET":
            return self._objective(v.days, objective or {})
        out: List[Dict[str, Any]] = []
        active: List[Tuple[Control, str]] = []
        for control in (self.controls[c] for c in v.control_ids):
            if control.state == "ACTIVE":
                active.append((control, f"{control.key} {control.title}"))
            else:
                out.append(_because("RETIRED", f"{control.key} {control.title}"))
        if not active:
            return [*out, _because("NOTHING_ACTIVE")]
        if kind == "FINDINGS_OPEN":
            return [*out, *self._findings(v), *(r for c, name in active for r in self._sources(c, name, v))]
        if kind == "VULNERABILITIES_OPEN":
            return [*out, *self._scanned(active, v)]
        one = {"PROOF_AGE": self._proof, "TEST_AGE": self._tests, "REPORT_AGE": self._reports}[kind]
        return [*out, *(r for c, name in active for r in one(c.id, name, v.days))]

    def _findings(self, v: RuleVersion) -> List[Dict[str, Any]]:
        out = []
        worst = models.SEVERITY.index(str(v.severity))
        for f in sorted(self.findings, key=lambda f: (f.found_on, f.key)):
            days, what = self.age(f.found_on), f"{f.key} {f.title}"
            if models.SEVERITY.index(f.severity) < worst or days <= v.days:
                continue
            if f.control_id not in (None, *v.control_ids):
                continue
            until = date_of((f.acceptance or {}).get("until"), "until") if f.state == "RISK_ACCEPTED" else None
            if until is not None and until >= self.on:
                if f.control_id:
                    out.append(_because("ACCEPTED", what, date=until))
            else:
                out.append(_because("FINDING_LATE" if f.control_id else "NO_CONTROL_NAMED", what, days=days))
        return out

    def _scanned(self, active: Sequence[Tuple[Control, str]], v: RuleVersion) -> List[Dict[str, Any]]:
        """Each control needs a scan that is about it, and every such scan must be complete and new enough."""
        out = [_because("NO_SCAN", name) for c, name in active if not any(c.id in x.control_ids for x in self.sources)]
        ids = {c.id for c, _ in active}
        bad = models.SEVERITY[models.SEVERITY.index(str(v.severity)):]
        for source in (x for x in self.sources if ids & set(x.control_ids)):
            mine = sorted((x for x in self.open.get(source.id, []) if x.severity in bad),
                          key=lambda x: (x.first_found, x.host, x.title))
            late = [x for x in mine if self.age(x.first_found) > v.days]
            if late:
                out.append(_because("VULNERABILITIES_LATE", source.name, count=len(late),
                                    days=self.age(late[0].first_found), example=f"{late[0].title} ({late[0].host})"))
            unsure = sum(1 for x in mine if not x.dated and self.age(x.first_found) <= v.days)
            if unsure:
                out.append(_because("AGE_UNKNOWN", source.name, count=unsure))
            doubts = source.doubts or {}
            if doubts.get("hosts"):
                hosts = doubts["hosts"]
                out.append(_because("HOSTS_GONE", source.name, count=len(hosts), date=min(hosts.values()),
                                    example=", ".join(sorted(hosts)[:5])))
            if doubts.get("empty"):
                out.append(_because("SCAN_EMPTY", source.name, date=doubts["empty"]))
            day = self.whole_scans.get(source.id)
            if day is None:
                out.append(_because("NO_COMPLETE_SCAN", source.name))
            elif self.age(day) > (v.fresh_days or 0):
                out.append(_because("SCAN_OLD", source.name, date=day))
        return out

    def _sources(self, control: Control, name: str, v: RuleVersion) -> List[Dict[str, Any]]:
        day = self.looked(control.id)
        if day is None:
            return [_because("NEVER_LOOKED", name)]
        return [_because("LOOKED_LONG_AGO", name, date=day)] if self.age(day) > (v.fresh_days or 0) else []

    def _proof(self, control_id: str, name: str, days: int) -> List[Dict[str, Any]]:
        """In each place the control is in: proof from one does not hide that another has none."""
        places = {i.id: i.scope for i in self.places if i.control_id == control_id and i.state == "IMPLEMENTED"}
        found = {p: self.proof(control_id, p) for p in places or [None]}
        if len(set(found.values())) == 1:                    # the same everywhere is said once
            found = {None: next(iter(found.values()))}
        out = []
        for place, day in sorted(found.items(), key=lambda x: places.get(x[0] or "", "")):
            what = f"{name}, {places[place]}" if place else name
            if day is None:
                out.append(_because("NO_PROOF", what))
            elif self.age(day) > days:
                out.append(_because("PROOF_OLD", what, date=day))
        return out

    def _tests(self, control_id: str, name: str, days: int) -> List[Dict[str, Any]]:
        """The newest test in each place the control is in: one that passed somewhere does not hide one that failed
        elsewhere, or a place without a test. A test that names no place is about all of them, and a place where the
        control is no longer used does not count."""
        retired = {i.id for i in self.places if i.state == "RETIRED"}
        names = {i.id: i.scope for i in self.places if i.control_id == control_id and i.id not in retired}
        mine = [t for t in self.tests if t.control_id == control_id and t.dimension == "OPERATING_EFFECTIVENESS"
                and t.implementation_id not in retired]
        if not mine:
            return [_because("NO_TEST", name)]
        out = []
        everywhere = any(t.implementation_id is None for t in mine)
        in_use = {i.id for i in self.places if i.id in names and i.state == "IMPLEMENTED"}
        tested = {t.implementation_id for t in mine if t.implementation_id}
        for place in sorted(in_use - tested if not everywhere else (), key=lambda p: names[p]):
            out.append(_because("NO_TEST_THERE", f"{name}, {names[place]}"))
        whole = name
        # a place that only a test of them all is about has that test's age, also when another place has a newer one
        about = tested | in_use if everywhere and tested else tested
        for place in sorted(about, key=lambda p: names.get(p, "")) or [""]:
            name = f"{whole}, {names[place]}" if len(names) > 1 and place in names else whole
            here = [t for t in mine if t.implementation_id in (None, place or None)]
            newest = max(t.performed_on for t in here)
            results = {t.result for t in here if t.performed_on == newest}
            if "FAILED" in results:
                out.append(_because("TEST_FAILED", name, date=newest))
            elif self.age(newest) > days:
                out.append(_because("TEST_OLD", name, date=newest))
            elif "PASSED_WITH_EXCEPTIONS" in results:
                out.append(_because("WITH_EXCEPTIONS", name, date=newest))
        return [r for i, r in enumerate(out) if r not in out[:i]]

    def _reports(self, control_id: str, name: str, days: int) -> List[Dict[str, Any]]:
        mine = [r for r in self.reports if control_id in (r.control_ids or [])]
        if not mine:
            return [_because("NO_REPORT", name)]
        out = []
        by_whom: Dict[str, List[AssuranceReport]] = {}       # one supplier's report does not hide another's
        for r in mine:
            about = r.subject or {}
            by_whom.setdefault(str(about.get("id") or about.get("label") or ""), []).append(r)
        # a supplier the control is in place at, that none of the reports is about; one without a subject is for all
        for i in sorted(self.places, key=lambda i: i.scope) if "" not in by_whom else ():
            who = i.supplier or {}
            if i.control_id == control_id and i.state == "IMPLEMENTED" and who \
                    and not {str(who.get("id")), str(who.get("label"))} & set(by_whom):
                out.append(_because("NO_REPORT", f"{name}, {who.get('label') or i.scope}"))
        for every in by_whom.values():
            reports = [r for r in every if r.report_type != "TYPE_1"]
            if not reports:
                out.append(_because("REPORT_TYPE_1", name, date=max(r.period_end for r in every if r.period_end)))
                continue
            newest = max(r.period_end for r in reports if r.period_end)
            label = (reports[0].subject or {}).get("label") if len(by_whom) > 1 else None
            what = f"{name}, {label}" if label else name
            if any(r.opinion in ("ADVERSE", "DISCLAIMER") for r in reports if r.period_end == newest):
                out.append(_because("REPORT_ADVERSE", what, date=newest))
            elif self.age(newest) > days:
                out.append(_because("REPORT_OLD", what, date=newest))
            for r in (r for r in reports if r.period_end == newest):
                if r.opinion == "QUALIFIED":
                    out.append(_because("REPORT_QUALIFIED", what, date=newest))
                if r.exceptions:
                    out.append(_because("REPORT_EXCEPTIONS", what, date=newest, count=len(r.exceptions)))
                if r.carve_outs:
                    out.append(_because("REPORT_LEAVES_OUT", what, example=" ".join(r.carve_outs.split())[:200]))
                if r.bridge_until:
                    out.append(_because("BRIDGE_LETTER", what, date=r.bridge_until))
        return out

    def _objective(self, days: int, o: Dict[str, Any]) -> List[Dict[str, Any]]:
        name, last = o["objective"]["label"], o["last_measurement"]
        if o["state"] != "ACTIVE":
            return [_because("RETIRED", name), _because("NOTHING_ACTIVE")]
        if last is None:
            return [_because("NO_MEASUREMENT", name)]
        day = min(last["period_end"] or last["measured_on"], last["measured_on"])
        if not last["on_current_version"]:
            return [_because("EARLIER_TARGET", name, date=day)]
        out = [] if last["reaches_target"] else [_because("OFF_TARGET", name, date=day, value=f"{last['value']:.10g}")]
        return [*out, _because("MEASUREMENT_OLD", name, date=day)] if self.age(day) > days else out


class Rules:
    """The part of AssuranceMesh (service.py) that is about rules."""

    # what the rest of the service gives
    read: Any
    write: Any
    caller: Any
    _new: Any
    _apply: Any
    _control: Any
    _objective: Any
    objective_status: Any

    RULE_FIELDS = ("title", "owner", "why", "state", "notes")

    def _rule(self, s: Session, key_or_id: str) -> Rule:
        found = s.get(Rule, key_or_id) or s.scalar(select(Rule).where(Rule.key == key_or_id))
        if found is None:
            raise NotFoundError(f"Rule {key_or_id!r} not found.")
        return found

    def create_rule(self, key: str, title: str, kind: str, owner: str, days: int, *, severity: Optional[str] = None,
                    fresh_days: Optional[int] = None, control_ids: Sequence[str] = (),
                    objective_id: Optional[str] = None, **fields: Any) -> Rule:
        """`days` is the rule's limit. FINDINGS_OPEN and VULNERABILITIES_OPEN also need the least severity they are
        about, and `fresh_days`: how old the newest sign that someone looked, or the newest complete scan, may be
        before the answer is unknown."""
        with self.write() as s:
            one_of(kind, models.RULE_KINDS, "The kind")
            r = Rule(key=_text(key), title=_text(title), kind=kind, owner=_text(owner))
            self._apply(r, fields, self.RULE_FIELDS)
            self._check_rule(r)
            self._new(s, r)
            self._rule_version(s, r, 1, None, days=days, severity=severity, fresh_days=fresh_days,
                               control_ids=control_ids, objective_id=objective_id)
            return r

    def update_rule(self, rule: str, reason: Optional[str] = None, **fields: Any) -> Rule:
        """Its title, who answers for it, why it is there, and whether it is checked. Its limits: revise_rule."""
        with self.write(reason) as s:
            r = self._rule(s, rule)
            state = r.state
            self._apply(r, fields, self.RULE_FIELDS)
            self._check_rule(r)
            if r.state != state and not _text(reason):
                raise ValidationError("Say why the rule is retired or taken up again.")
            return r

    @staticmethod
    def _check_rule(r: Rule) -> None:
        r.title, r.owner = _text(r.title), _text(r.owner)
        if not r.key or not r.title:
            raise ValidationError("A rule needs a key and a title.")
        if not r.owner:
            raise ValidationError("A rule needs an owner: who looks into it when it is not met?")
        one_of(r.state, models.CONTROL_STATES, "The state")

    def _rule_version(self, s: Session, r: Rule, number: int, reason: Optional[str], *, days: Any, severity: Any,
                      fresh_days: Any, control_ids: Any, objective_id: Any) -> RuleVersion:
        findings, objective = r.kind in LOOKS, r.kind == "OBJECTIVE_TARGET"
        for value in (days, *((fresh_days,) if findings else ())):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= LONGEST:
                raise ValidationError(f"The number of days must be a whole number from 1 to {LONGEST}.")
        if findings:
            one_of(severity, models.SEVERITY, "The severity")
        if objective and not objective_id:
            raise ValidationError("Say which control objective the rule is about.")
        if not objective and not control_ids:
            raise ValidationError("Say which controls the rule is about.")
        return self._new(s, RuleVersion(
            rule_id=r.id, number=number, days=days, severity=severity if findings else None,
            fresh_days=fresh_days if findings else None,
            control_ids=[] if objective else list(dict.fromkeys(self._control(s, c).id for c in control_ids)),
            objective_id=self._objective(s, objective_id).id if objective else None, change_reason=reason))

    def revise_rule(self, rule: str, reason: str, **settings: Any) -> RuleVersion:
        """Other limits, or other controls. The earlier version is kept, with what was answered on it."""
        if not _text(reason):
            raise ValidationError("Say why the rule changed.")
        unknown = set(settings) - set(SETTINGS)
        if unknown:
            raise ValidationError(f"Unknown fields: {', '.join(sorted(unknown))}.")
        with self.write(reason) as s:
            r = self._rule(s, rule)
            if r.state != "ACTIVE":
                raise ConflictError("The rule is retired; take it up again to change it.")
            last = self._rule_versions(s, r.id)[-1]
            return self._rule_version(s, r, last.number + 1, _text(reason),
                                      **{f: settings.get(f, getattr(last, f)) for f in SETTINGS})

    @staticmethod
    def _rule_versions(s: Session, rule_id: str) -> List[RuleVersion]:
        return list(s.scalars(select(RuleVersion).where(RuleVersion.rule_id == rule_id).order_by(RuleVersion.number)))

    @staticmethod
    def _rule_checks(s: Session, rule_id: str) -> List[RuleCheck]:
        return list(s.scalars(select(RuleCheck).where(RuleCheck.rule_id == rule_id)
                              .order_by(RuleCheck.created_at, RuleCheck.id)))

    def rules(self, search: Optional[str] = None, on: Optional[dt.date] = None) -> List[Dict[str, Any]]:
        """Every rule with its answer now. A retired rule has none."""
        words = _text(search).casefold()
        with self.read() as s:
            recorded = Recorded(s, on or _today())
            return [self._answer(s, r, recorded) for r in s.scalars(select(Rule).order_by(Rule.key))
                    if words in f"{r.key} {r.title}".casefold()]

    def rule(self, rule: str) -> Dict[str, Any]:
        """A rule with its answer now, its versions and what it answered each time it was checked, oldest first."""
        with self.read() as s:
            r = self._rule(s, rule)
            return {"rule": r, "status": self._answer(s, r, Recorded(s, _today())),
                    "versions": self._rule_versions(s, r.id), "checks": self._rule_checks(s, r.id)}

    def _answer(self, s: Session, r: Rule, recorded: Recorded) -> Dict[str, Any]:
        v = self._rule_versions(s, r.id)[-1]
        reasons: List[Dict[str, Any]] = []
        if r.state == "ACTIVE":
            objective = self.objective_status(v.objective_id, recorded.on) if v.objective_id else None
            reasons = recorded.check(r.kind, v, objective)
        return {"rule": {"app": "assurancemesh", "type": "rule", "id": r.id, "label": f"{r.key} {r.title}"},
                "key": r.key, "title": r.title, "kind": r.kind, "owner": r.owner, "state": r.state,
                "version": v.number, "version_id": v.id, **{f: getattr(v, f) for f in SETTINGS},
                "statement": STATEMENTS[r.kind].format(days=v.days, severity=(v.severity or "").lower()),
                "outcome": outcome_of(reasons) if r.state == "ACTIVE" else None,
                "reasons": [{**x, "text": sentence(x)} for x in reasons], "as_of": recorded.on}

    def check_rules(self) -> List[Dict[str, Any]]:
        """Works out every active rule and keeps the answer: once a day, and whenever it, or the rule, changed. The
        same rows as rules(), each with whether it was kept."""
        on = _today()
        out = []
        answers = [x for x in self.rules(on=on) if x["state"] == "ACTIVE"]
        with self.write() as s:
            for x in answers:
                rule_id = x["rule"]["id"]
                earlier = self._rule_checks(s, rule_id)
                last = earlier[-1] if earlier else None
                keep = last is None or (last.checked_on, last.version_id, last.outcome) != (
                    on, x["version_id"], x["outcome"])
                if keep:
                    self._new(s, RuleCheck(
                        rule_id=rule_id, version_id=x["version_id"], outcome=x["outcome"], checked_on=on,
                        checked_by=self.caller.actor, reasons=[
                            {k: v for k, v in reason.items() if k != "text"} for reason in x["reasons"]]))
                out.append({**x, "kept": keep, "before": last.outcome if last else None})
        return out

    def rule_attention(self, on: dt.date) -> Dict[str, List[Dict[str, Any]]]:
        rows = [x for x in self.rules(on=on) if x["state"] == "ACTIVE"]
        return {name: [{"id": x["rule"]["id"], "key": x["key"], "title": x["title"]} for x in rows
                       if x["outcome"] == outcome]
                for name, outcome in (("rules_not_met", "NOT_MET"), ("rules_unknown", "UNKNOWN"))}
