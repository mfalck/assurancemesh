"""
AssuranceMesh's data: controls and their versions, how each is implemented and where, the tests of it,
assessments of its design, implementation and operating effectiveness, findings, assurance reports
(ISAE 3402, SOC 2, ...) and evidence references.

Rules the model keeps:
- A control is assessed in three separate dimensions. Describing a control does not make it implemented,
  and implementing it does not make it effective: each is NOT_ASSESSED until someone concludes otherwise.
- Tests, assessments and control versions are added, never changed. The newest assessment of a dimension
  is the current one; the earlier ones stay as history.
- A control objective says what must be achieved, as a target that can be measured. That a measurement reaches the
  target, or that its controls work, does not make it met: a person concludes that.
- A policy is in force, and an exception from it counts, only when someone else than its author approved it. An
  exception has a last day, and changes no conclusion.
- A rule is worked out from what is recorded (rules.py). Its answer is met, not met or unknown, and concludes nothing.
- A vulnerability is followed from scan to scan (scans.py). What a scan did not cover is not called fixed.
- Nothing here knows contracts or risks. Services and suppliers are references to ContractMesh
  (app, type, id, label); RiskMesh reads the controls' status over the API.
- Every insert, update and delete is in the audit log, in the same transaction (coremesh.sql).
"""

import datetime as dt
from typing import Any, ClassVar, Dict, List, Optional

from coremesh import sql as audit_sql
from coremesh.sso import SessionColumns
from sqlalchemy import JSON, Boolean, Date, Float, ForeignKey, Integer, MetaData, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

new_id, now = audit_sql.new_id, audit_sql.now


class Base(audit_sql.DefaultsFirst, DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s", "pk": "pk_%(table_name)s"})
    type_annotation_map: ClassVar[Dict[Any, Any]] = {
        Dict[str, Any]: JSON, List[Any]: JSON, List[str]: JSON, List[Dict[str, Any]]: JSON}


AUDIT_LOG = audit_sql.audit_table(Base.metadata)


class Audited:
    __audited__ = True
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[dt.datetime] = mapped_column(default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(default=now, onupdate=now)


# -- vocabularies ---------------------------------------------------------------------------------------------

CONTROL_KINDS = ("PREVENTIVE", "DETECTIVE", "CORRECTIVE", "DIRECTIVE")
CONTROL_STATES = ("ACTIVE", "RETIRED")
FREQUENCIES = ("CONTINUOUS", "DAILY", "WEEKLY", "MONTHLY", "QUARTERLY", "HALF_YEARLY", "YEARLY", "AD_HOC")
IMPLEMENTATION_STATES = ("PLANNED", "IN_PROGRESS", "IMPLEMENTED", "RETIRED")
DIMENSIONS = ("DESIGN", "IMPLEMENTATION", "OPERATING_EFFECTIVENESS")
CONCLUSIONS = ("NOT_ASSESSED", "EFFECTIVE", "PARTIALLY_EFFECTIVE", "INEFFECTIVE", "INSUFFICIENT_EVIDENCE",
               "NOT_APPLICABLE")
TEST_METHODS = ("INQUIRY", "OBSERVATION", "INSPECTION", "REPERFORMANCE", "AUTOMATED")
SELECTIONS = ("RANDOM", "JUDGEMENT", "ALL")
TEST_RESULTS = ("PASSED", "PASSED_WITH_EXCEPTIONS", "FAILED", "NOT_PERFORMED")
SEVERITY = ("LOW", "MEDIUM", "HIGH", "CRITICAL")
FINDING_SOURCES = ("CONTROL_TEST", "INTERNAL_AUDIT", "EXTERNAL_AUDIT", "ASSURANCE_REPORT", "PENETRATION_TEST",
                   "VULNERABILITY_SCAN", "INCIDENT", "SELF_ASSESSMENT", "OTHER")
TASK_STATES = ("OPEN", "IN_PROGRESS", "DONE", "APPROVED", "CANCELLED")
TASK_DECISIONS = ("APPROVED", "SENT_BACK")
FINDING_STATES = ("OPEN", "IN_REMEDIATION", "REMEDIATED", "VERIFIED", "CLOSED", "RISK_ACCEPTED")
REPORT_KINDS = ("ISAE_3402", "ISAE_3000", "SOC_1", "SOC_2", "SOC_3", "ISO_27001_CERTIFICATE", "PENETRATION_TEST",
                "INTERNAL_AUDIT", "SUPPLIER_ASSURANCE", "OTHER")
REPORT_TYPES = ("TYPE_1", "TYPE_2", "NOT_APPLICABLE")
OPINIONS = ("UNQUALIFIED", "QUALIFIED", "ADVERSE", "DISCLAIMER", "NOT_APPLICABLE")
EVIDENCE_STATES = ("REGISTERED", "REVIEWED", "SUPPORTS_CONTROL", "INSUFFICIENT")
OBJECTIVE_CONCLUSIONS = ("MET", "PARTIALLY_MET", "NOT_MET", "INSUFFICIENT_EVIDENCE")
COMPARISONS = ("AT_LEAST", "AT_MOST")
POLICY_DECISIONS = ("APPROVED", "SENT_BACK", "CONFIRMED")
EXCEPTION_DECISIONS = ("APPROVED", "REJECTED", "ENDED")
RULE_KINDS = ("FINDINGS_OPEN", "VULNERABILITIES_OPEN", "PROOF_AGE", "TEST_AGE", "REPORT_AGE", "OBJECTIVE_TARGET")
RULE_OUTCOMES = ("MET", "NOT_MET", "UNKNOWN")
STATEMENT_KINDS = ("FACT", "ASSUMPTION", "JUDGEMENT", "UNVERIFIED")


# -- control objectives ------------------------------------------------------------------------------------------

class Objective(Audited, Base):
    """What the controls must achieve, who answers for it, and the provisions it is there to meet. What it says and
    how it is measured is in its versions. Several controls can serve one objective, and one control several."""
    __tablename__ = "control_objectives"
    key: Mapped[str] = mapped_column(String(60), unique=True)         # e.g. "OBJ-BACKUP"
    title: Mapped[str] = mapped_column(String(300))
    owner: Mapped[Optional[str]] = mapped_column(String(200))
    provisions: Mapped[List[Dict[str, Any]]] = mapped_column(default=list)   # [{"framework", "version", "ref"}]
    control_ids: Mapped[List[str]] = mapped_column(default=list)
    state: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    notes: Mapped[Optional[str]] = mapped_column(Text)


class ObjectiveVersion(Audited, Base):
    """What the objective is, and the target it is measured against. Never changed: a new target is a new version."""
    __tablename__ = "control_objective_versions"
    __table_args__ = (UniqueConstraint("objective_id", "number"),)
    objective_id: Mapped[str] = mapped_column(ForeignKey("control_objectives.id"))
    number: Mapped[int] = mapped_column(Integer)
    statement: Mapped[str] = mapped_column(Text)                       # what must be achieved
    measure: Mapped[str] = mapped_column(Text)                         # what is measured, and how
    comparison: Mapped[str] = mapped_column(String(10))
    target: Mapped[float] = mapped_column(Float)
    unit: Mapped[Optional[str]] = mapped_column(String(40))            # e.g. "%", "days"
    change_reason: Mapped[Optional[str]] = mapped_column(Text)


class Measurement(Audited, Base):
    """What was measured, and the evidence that shows it. Never changed, and no conclusion."""
    __tablename__ = "objective_measurements"
    objective_id: Mapped[str] = mapped_column(ForeignKey("control_objectives.id"))
    version_id: Mapped[str] = mapped_column(ForeignKey("control_objective_versions.id"))
    value: Mapped[float] = mapped_column(Float)
    period_start: Mapped[Optional[dt.date]] = mapped_column(Date)
    period_end: Mapped[Optional[dt.date]] = mapped_column(Date)
    measured_by: Mapped[str] = mapped_column(String(200))
    measured_on: Mapped[dt.date] = mapped_column(Date)
    note: Mapped[Optional[str]] = mapped_column(Text)
    evidence_ids: Mapped[List[str]] = mapped_column(default=list)


class ObjectiveAssessment(Audited, Base):
    """A person's conclusion on whether the objective is met. Never changed: a reassessment is a new row."""
    __tablename__ = "objective_assessments"
    objective_id: Mapped[str] = mapped_column(ForeignKey("control_objectives.id"))
    version_id: Mapped[str] = mapped_column(ForeignKey("control_objective_versions.id"))
    conclusion: Mapped[str] = mapped_column(String(30))
    rationale: Mapped[str] = mapped_column(Text)
    limitations: Mapped[Optional[str]] = mapped_column(Text)
    measurement_ids: Mapped[List[str]] = mapped_column(default=list)
    evidence_ids: Mapped[List[str]] = mapped_column(default=list)
    assessed_by: Mapped[str] = mapped_column(String(200))
    assessed_on: Mapped[dt.date] = mapped_column(Date)
    review_by: Mapped[Optional[dt.date]] = mapped_column(Date)


# -- policies ------------------------------------------------------------------------------------------------

class Policy(Audited, Base):
    """A policy, who answers for it, and the objectives and controls that carry it out. What it requires is in its
    versions; the text itself stays where the organisation keeps such documents."""
    __tablename__ = "policies"
    key: Mapped[str] = mapped_column(String(60), unique=True)         # e.g. "POL-ACCESS"
    title: Mapped[str] = mapped_column(String(300))
    owner: Mapped[str] = mapped_column(String(200))
    provisions: Mapped[List[Dict[str, Any]]] = mapped_column(default=list)   # [{"framework", "version", "ref"}]
    objective_ids: Mapped[List[str]] = mapped_column(default=list)
    control_ids: Mapped[List[str]] = mapped_column(default=list)
    state: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    notes: Mapped[Optional[str]] = mapped_column(Text)


class PolicyVersion(Audited, Base):
    """What the policy requires, where that text is, and who wrote it. Never changed: a change is a new version."""
    __tablename__ = "policy_versions"
    __table_args__ = (UniqueConstraint("policy_id", "number"),)
    policy_id: Mapped[str] = mapped_column(ForeignKey("policies.id"))
    number: Mapped[int] = mapped_column(Integer)
    requires: Mapped[str] = mapped_column(Text)
    reference: Mapped[str] = mapped_column(String(500))                # where the text is kept
    written_by: Mapped[str] = mapped_column(String(200))
    written_account: Mapped[Optional[str]] = mapped_column(String(300))    # who recorded it, where there is a login
    change_reason: Mapped[Optional[str]] = mapped_column(Text)


class PolicyDecision(Audited, Base):
    """That a version was approved or sent back, or was reviewed and still holds (CONFIRMED). Never changed."""
    __tablename__ = "policy_decisions"
    version_id: Mapped[str] = mapped_column(ForeignKey("policy_versions.id"))
    decision: Mapped[str] = mapped_column(String(20))
    decided_by: Mapped[str] = mapped_column(String(200))
    decided_on: Mapped[dt.date] = mapped_column(Date)
    in_force_from: Mapped[Optional[dt.date]] = mapped_column(Date)
    review_by: Mapped[Optional[dt.date]] = mapped_column(Date)
    comment: Mapped[Optional[str]] = mapped_column(Text)


class PolicyException(Audited, Base):
    """What is departed from, where, why and until when. Never changed: more time is a new one that renews it."""
    __tablename__ = "policy_exceptions"
    key: Mapped[str] = mapped_column(String(60), unique=True)
    policy_id: Mapped[str] = mapped_column(ForeignKey("policies.id"))
    version_id: Mapped[str] = mapped_column(ForeignKey("policy_versions.id"))
    what: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(String(300))
    reason: Mapped[str] = mapped_column(Text)
    measures: Mapped[Optional[str]] = mapped_column(Text)              # what is done instead
    risk: Mapped[Optional[str]] = mapped_column(Text)                  # what can go wrong meanwhile
    control_ids: Mapped[List[str]] = mapped_column(default=list)       # the controls it concerns
    starts: Mapped[dt.date] = mapped_column(Date)
    until: Mapped[dt.date] = mapped_column(Date)                       # the last day it counts
    requested_by: Mapped[str] = mapped_column(String(200))
    requested_on: Mapped[dt.date] = mapped_column(Date)
    requested_account: Mapped[Optional[str]] = mapped_column(String(300))
    renews_id: Mapped[Optional[str]] = mapped_column(ForeignKey("policy_exceptions.id"))


class ExceptionDecision(Audited, Base):
    """That the exception was approved or rejected, or ended because it is no longer needed. Never changed."""
    __tablename__ = "policy_exception_decisions"
    exception_id: Mapped[str] = mapped_column(ForeignKey("policy_exceptions.id"))
    decision: Mapped[str] = mapped_column(String(20))
    decided_by: Mapped[str] = mapped_column(String(200))
    decided_on: Mapped[dt.date] = mapped_column(Date)
    comment: Mapped[Optional[str]] = mapped_column(Text)


# -- rules that are checked automatically ----------------------------------------------------------------------

class Rule(Audited, Base):
    """Something that must hold all the time and can be worked out from what is recorded. Its limits are in its
    versions; what it answers is worked out (rules.py) and never typed."""
    __tablename__ = "rules"
    key: Mapped[str] = mapped_column(String(60), unique=True)         # e.g. "RULE-PATCH-01"
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(20))
    owner: Mapped[str] = mapped_column(String(200))                    # who looks into it when it is not met
    why: Mapped[Optional[str]] = mapped_column(Text)                   # what it is there for
    state: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    notes: Mapped[Optional[str]] = mapped_column(Text)


class RuleVersion(Audited, Base):
    """The rule's limits and what it is about. Never changed: another limit is a new version."""
    __tablename__ = "rule_versions"
    __table_args__ = (UniqueConstraint("rule_id", "number"),)
    rule_id: Mapped[str] = mapped_column(ForeignKey("rules.id"))
    number: Mapped[int] = mapped_column(Integer)
    days: Mapped[int] = mapped_column(Integer)
    severity: Mapped[Optional[str]] = mapped_column(String(10))        # findings: this severity or worse
    fresh_days: Mapped[Optional[int]] = mapped_column(Integer)         # findings: how old the newest look may be
    control_ids: Mapped[List[str]] = mapped_column(default=list)
    objective_id: Mapped[Optional[str]] = mapped_column(ForeignKey("control_objectives.id"))
    change_reason: Mapped[Optional[str]] = mapped_column(Text)


class RuleCheck(Audited, Base):
    """What a rule answered on a day, and why. Never changed."""
    __tablename__ = "rule_checks"
    rule_id: Mapped[str] = mapped_column(ForeignKey("rules.id"))
    version_id: Mapped[str] = mapped_column(ForeignKey("rule_versions.id"))
    outcome: Mapped[str] = mapped_column(String(10))
    reasons: Mapped[List[Dict[str, Any]]] = mapped_column(default=list)      # [{"code", "what", ...}]
    checked_on: Mapped[dt.date] = mapped_column(Date)
    checked_by: Mapped[str] = mapped_column(String(300))


# -- vulnerability scans (scans.py) ------------------------------------------------------------------------------

class ScanSource(Audited, Base):
    """A scan that is made again and again: a scanner and what it covers."""
    __tablename__ = "scan_sources"
    name: Mapped[str] = mapped_column(String(200), unique=True)        # e.g. "Nessus, operation"
    control_ids: Mapped[List[str]] = mapped_column(default=list)       # the controls it says something about
    state: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    notes: Mapped[Optional[str]] = mapped_column(Text)
    # what a complete scan did not have, until it is seen again or someone confirms that it is gone:
    # {"hosts": {host: the day of the scan that lacked it}, "empty": the day of a scan with nothing in it}
    doubts: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)


class Scan(Audited, Base):
    """One export from it. Never changed, and the file is not kept."""
    __tablename__ = "scans"
    __table_args__ = (UniqueConstraint("source_id", "number"),)
    source_id: Mapped[str] = mapped_column(ForeignKey("scan_sources.id"))
    number: Mapped[int] = mapped_column(Integer)
    scanned_on: Mapped[dt.date] = mapped_column(Date)
    complete: Mapped[bool] = mapped_column(Boolean)                    # whether it covered all that the source covers
    filename: Mapped[str] = mapped_column(String(200))
    sha256: Mapped[str] = mapped_column(String(64))
    control_ids: Mapped[List[str]] = mapped_column(default=list)       # as they were for the source that day
    hosts: Mapped[int] = mapped_column(Integer)
    open: Mapped[Dict[str, Any]] = mapped_column(default=dict)         # after it: severity -> how many
    result: Mapped[Dict[str, Any]] = mapped_column(default=dict)       # {"new", "reopened", "still_open", "fixed", ...}


class Vulnerability(Audited, Base):
    """A vulnerability on a host, from the first scan that has it until it is fixed."""
    __tablename__ = "vulnerabilities"
    __table_args__ = (UniqueConstraint("source_id", "key"),)
    source_id: Mapped[str] = mapped_column(ForeignKey("scan_sources.id"))
    key: Mapped[str] = mapped_column(String(64))                       # of the host and the scanner's number for it
    host: Mapped[str] = mapped_column(String(255))
    code: Mapped[Optional[str]] = mapped_column(String(100))           # QID, plugin id
    title: Mapped[str] = mapped_column(String(500))
    cve: Mapped[Optional[str]] = mapped_column(String(500))
    severity: Mapped[str] = mapped_column(String(10))
    first_found: Mapped[dt.date] = mapped_column(Date)
    dated: Mapped[bool] = mapped_column(Boolean)                       # False: it may be older than first_found
    state: Mapped[str] = mapped_column(String(10), default="OPEN")     # OPEN | FIXED
    fixed_on: Mapped[Optional[dt.date]] = mapped_column(Date)


# -- controls -------------------------------------------------------------------------------------------------

class Control(Audited, Base):
    """A control as defined; what it says it does is in its versions."""
    __tablename__ = "controls"
    key: Mapped[str] = mapped_column(String(60), unique=True)         # e.g. "CTL-BACKUP-01"
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(20), default="PREVENTIVE")
    frequency: Mapped[Optional[str]] = mapped_column(String(20))
    owner: Mapped[Optional[str]] = mapped_column(String(200))
    automated: Mapped[bool] = mapped_column(Boolean, default=False)
    # version-aware framework references: [{"framework": "ISO/IEC 27001", "version": "2022", "ref": "A.8.13"}]
    framework_refs: Mapped[List[Dict[str, Any]]] = mapped_column(default=list)
    state: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    notes: Mapped[Optional[str]] = mapped_column(Text)


class ControlVersion(Audited, Base):
    """What the control was described to do, as of a version. Never changed."""
    __tablename__ = "control_versions"
    __table_args__ = (UniqueConstraint("control_id", "number"),)
    control_id: Mapped[str] = mapped_column(ForeignKey("controls.id"))
    number: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    objective: Mapped[Optional[str]] = mapped_column(Text)
    change_reason: Mapped[Optional[str]] = mapped_column(Text)


class Implementation(Audited, Base):
    """How and where a control is put in place: for a service, system, environment, supplier or function.
    Who answers for the control (owner), runs it (operator) and assesses it (assessor) may be three people."""
    __tablename__ = "implementations"
    control_id: Mapped[str] = mapped_column(ForeignKey("controls.id"))
    scope: Mapped[str] = mapped_column(String(300))                    # e.g. "Customer data platform"
    service: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)   # Ref to a ContractMesh service
    supplier: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)  # Ref to a ContractMesh supplier
    description: Mapped[Optional[str]] = mapped_column(Text)
    environment: Mapped[Optional[str]] = mapped_column(String(100))    # e.g. "Production"
    function: Mapped[Optional[str]] = mapped_column(String(200))       # the organisational function, as text
    owner: Mapped[Optional[str]] = mapped_column(String(200))
    operator: Mapped[Optional[str]] = mapped_column(String(200))       # who performs it
    assessor: Mapped[Optional[str]] = mapped_column(String(200))       # who is to assess it
    state: Mapped[str] = mapped_column(String(20), default="PLANNED")
    implemented_on: Mapped[Optional[dt.date]] = mapped_column(Date)


class Assessment(Audited, Base):
    """A person's conclusion on one dimension of a control (or of one implementation). Never changed."""
    __tablename__ = "assessments"
    control_id: Mapped[str] = mapped_column(ForeignKey("controls.id"))
    implementation_id: Mapped[Optional[str]] = mapped_column(ForeignKey("implementations.id"))
    control_version_id: Mapped[str] = mapped_column(ForeignKey("control_versions.id"))
    dimension: Mapped[str] = mapped_column(String(30))
    conclusion: Mapped[str] = mapped_column(String(30))
    rationale: Mapped[str] = mapped_column(Text)
    statement: Mapped[str] = mapped_column(String(20), default="JUDGEMENT")
    limitations: Mapped[Optional[str]] = mapped_column(Text)
    period_start: Mapped[Optional[dt.date]] = mapped_column(Date)
    period_end: Mapped[Optional[dt.date]] = mapped_column(Date)
    test_ids: Mapped[List[str]] = mapped_column(default=list)
    evidence_ids: Mapped[List[str]] = mapped_column(default=list)
    assessed_by: Mapped[str] = mapped_column(String(200))
    assessed_on: Mapped[dt.date] = mapped_column(Date)
    review_by: Mapped[Optional[dt.date]] = mapped_column(Date)


class ControlTest(Audited, Base):
    """A test that was performed, with its result. Never changed."""
    __tablename__ = "control_tests"
    control_id: Mapped[str] = mapped_column(ForeignKey("controls.id"))
    implementation_id: Mapped[Optional[str]] = mapped_column(ForeignKey("implementations.id"))
    dimension: Mapped[str] = mapped_column(String(30), default="OPERATING_EFFECTIVENESS")
    method: Mapped[str] = mapped_column(String(20))
    performed_on: Mapped[dt.date] = mapped_column(Date)
    performed_by: Mapped[str] = mapped_column(String(200))
    period_start: Mapped[Optional[dt.date]] = mapped_column(Date)
    period_end: Mapped[Optional[dt.date]] = mapped_column(Date)
    population: Mapped[Optional[int]] = mapped_column(Integer)
    sample_size: Mapped[Optional[int]] = mapped_column(Integer)
    exceptions: Mapped[int] = mapped_column(Integer, default=0)
    # how the sample was planned: how it was picked, and what it was to show
    selection: Mapped[Optional[str]] = mapped_column(String(20))
    tolerable: Mapped[Optional[float]] = mapped_column(Float)               # the largest share wrong that is acceptable
    confidence: Mapped[Optional[float]] = mapped_column(Float)
    expected_exceptions: Mapped[Optional[int]] = mapped_column(Integer)
    population_source: Mapped[Optional[str]] = mapped_column(String(500))   # the list it was picked from
    result: Mapped[str] = mapped_column(String(30))
    description: Mapped[Optional[str]] = mapped_column(Text)
    evidence_ids: Mapped[List[str]] = mapped_column(default=list)


class Finding(Audited, Base):
    __tablename__ = "findings"
    key: Mapped[str] = mapped_column(String(60), unique=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[Optional[str]] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30), default="CONTROL_TEST")
    control_id: Mapped[Optional[str]] = mapped_column(ForeignKey("controls.id"))
    implementation_id: Mapped[Optional[str]] = mapped_column(ForeignKey("implementations.id"))
    test_id: Mapped[Optional[str]] = mapped_column(ForeignKey("control_tests.id"))
    report_id: Mapped[Optional[str]] = mapped_column(ForeignKey("assurance_reports.id"))
    severity: Mapped[str] = mapped_column(String(10), default="MEDIUM")
    owner: Mapped[Optional[str]] = mapped_column(String(200))
    found_on: Mapped[dt.date] = mapped_column(Date)
    due: Mapped[Optional[dt.date]] = mapped_column(Date)
    state: Mapped[str] = mapped_column(String(20), default="OPEN")
    closed_on: Mapped[Optional[dt.date]] = mapped_column(Date)
    closure_evidence_ids: Mapped[List[str]] = mapped_column(default=list)
    acceptance: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)   # who accepted, when, until, why


class Task(Audited, Base):
    """A step in remedying a finding. Done and approved are apart, and no task changes the finding or a conclusion."""
    __tablename__ = "finding_tasks"
    __table_args__ = (UniqueConstraint("finding_id", "number"),)
    finding_id: Mapped[str] = mapped_column(ForeignKey("findings.id"))
    number: Mapped[int] = mapped_column(Integer)                            # the order of the steps
    what: Mapped[str] = mapped_column(Text)
    owner: Mapped[Optional[str]] = mapped_column(String(200))
    due: Mapped[Optional[dt.date]] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer, default=1)                # of what, outcome and evidence together
    state: Mapped[str] = mapped_column(String(20), default="OPEN")
    outcome: Mapped[Optional[str]] = mapped_column(Text)                    # what was done, or why it is not to be
    evidence_ids: Mapped[List[str]] = mapped_column(default=list)
    done_by: Mapped[Optional[str]] = mapped_column(String(200))
    done_on: Mapped[Optional[dt.date]] = mapped_column(Date)
    done_account: Mapped[Optional[str]] = mapped_column(String(300))        # who reported it, where there is a login


class TaskDecision(Audited, Base):
    """That someone approved a version of a task, or sent it back, with what that version said. Never changed."""
    __tablename__ = "finding_task_decisions"
    task_id: Mapped[str] = mapped_column(ForeignKey("finding_tasks.id"))
    version: Mapped[int] = mapped_column(Integer)
    decision: Mapped[str] = mapped_column(String(20))
    comment: Mapped[Optional[str]] = mapped_column(Text)
    decided_by: Mapped[str] = mapped_column(String(200))
    decided_on: Mapped[dt.date] = mapped_column(Date)
    what: Mapped[str] = mapped_column(Text)
    outcome: Mapped[Optional[str]] = mapped_column(Text)
    evidence_ids: Mapped[List[str]] = mapped_column(default=list)
    done_by: Mapped[Optional[str]] = mapped_column(String(200))


class AssuranceReport(Audited, Base):
    """An assurance report someone else issued: what it covers, and what it does not."""
    __tablename__ = "assurance_reports"
    title: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(30))
    report_type: Mapped[str] = mapped_column(String(20), default="NOT_APPLICABLE")
    issuer: Mapped[Optional[str]] = mapped_column(String(200))              # the auditor
    subject: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON)         # Ref to a ContractMesh supplier
    reference: Mapped[str] = mapped_column(String(500))                     # where the approved copy is
    period_start: Mapped[Optional[dt.date]] = mapped_column(Date)
    period_end: Mapped[Optional[dt.date]] = mapped_column(Date)
    issued: Mapped[Optional[dt.date]] = mapped_column(Date)
    expires: Mapped[Optional[dt.date]] = mapped_column(Date)
    opinion: Mapped[str] = mapped_column(String(20), default="NOT_APPLICABLE")
    scope: Mapped[Optional[str]] = mapped_column(Text)
    carve_outs: Mapped[Optional[str]] = mapped_column(Text)                 # subservice organisations left out
    user_entity_controls: Mapped[List[str]] = mapped_column(default=list)   # what the customer must do itself
    # the same with an id each, [{"id", "text"}]: others link to the id, which stays when the text is corrected
    user_entity_refs: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSON)
    bridge_until: Mapped[Optional[dt.date]] = mapped_column(Date)           # the supplier's own letter covers to it
    bridge_reference: Mapped[Optional[str]] = mapped_column(String(500))    # where the letter is
    exceptions: Mapped[List[Dict[str, Any]]] = mapped_column(default=list)  # [{"control": "...", "text": "..."}]
    control_ids: Mapped[List[str]] = mapped_column(default=list)            # our controls it gives evidence for
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(200))
    reviewed_on: Mapped[Optional[dt.date]] = mapped_column(Date)
    conclusion: Mapped[Optional[str]] = mapped_column(Text)                 # what the review concluded


class ReportReview(Audited, Base):
    """What someone concluded when they read the report, and what was said of it then. Never changed."""
    __tablename__ = "assurance_report_reviews"
    __table_args__ = (UniqueConstraint("report_id", "number"),)
    report_id: Mapped[str] = mapped_column(ForeignKey("assurance_reports.id"))
    number: Mapped[int] = mapped_column(Integer)
    conclusion: Mapped[str] = mapped_column(Text)
    reviewed_by: Mapped[str] = mapped_column(String(200))
    reviewed_on: Mapped[dt.date] = mapped_column(Date)
    looked_at: Mapped[Dict[str, Any]] = mapped_column(default=dict)         # controls, exceptions, left out ...


class Evidence(Audited, Base):
    """A reference to evidence kept in an approved system; AssuranceMesh keeps no copy."""
    __tablename__ = "evidence"
    title: Mapped[str] = mapped_column(String(300))
    reference: Mapped[str] = mapped_column(String(500))
    source: Mapped[Optional[str]] = mapped_column(String(200))
    period_start: Mapped[Optional[dt.date]] = mapped_column(Date)
    period_end: Mapped[Optional[dt.date]] = mapped_column(Date)
    expires: Mapped[Optional[dt.date]] = mapped_column(Date)
    state: Mapped[str] = mapped_column(String(20), default="REGISTERED")
    limitations: Mapped[Optional[str]] = mapped_column(Text)
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(200))
    reviewed_on: Mapped[Optional[dt.date]] = mapped_column(Date)
    control_ids: Mapped[List[str]] = mapped_column(default=list)
    # what the last review looked at was corrected afterwards, so the review may no longer hold
    corrected_since_review: Mapped[Optional[bool]] = mapped_column(Boolean)


class EvidenceReview(Audited, Base):
    """What someone found when they reviewed the evidence, and what the reference was then. Never changed."""
    __tablename__ = "evidence_reviews"
    __table_args__ = (UniqueConstraint("evidence_id", "number"),)
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id"))
    number: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(20))
    limitations: Mapped[Optional[str]] = mapped_column(Text)
    reviewed_by: Mapped[str] = mapped_column(String(200))
    reviewed_on: Mapped[dt.date] = mapped_column(Date)
    looked_at: Mapped[Dict[str, Any]] = mapped_column(default=dict)         # title, reference, period, controls ...


class EvidenceCorrection(Audited, Base):
    """What was wrong in the reference, what it became, and why. Never changed."""
    __tablename__ = "evidence_corrections"
    evidence_id: Mapped[str] = mapped_column(ForeignKey("evidence.id"))
    changes: Mapped[Dict[str, Any]] = mapped_column(default=dict)           # {"reference": ["case 17", "case 71"]}
    reason: Mapped[str] = mapped_column(Text)
    corrected_by: Mapped[str] = mapped_column(String(200))
    after_review: Mapped[int] = mapped_column(Integer, default=0)           # the number of the last review before it


class ApiToken(Audited, Base):
    __tablename__ = "api_tokens"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    role: Mapped[str] = mapped_column(String(20))
    expires: Mapped[Optional[dt.datetime]] = mapped_column()
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class SsoSession(Audited, SessionColumns, Base):
    """A sign-in with the identity provider: the person, the role their claims gave, and until when (coremesh.sso)."""
    __tablename__ = "sso_sessions"


SECRET_FIELDS = ("token_hash",)
OWN_TABLES = {"controls", "implementations", "api_tokens", "audit_log"}    # what tells a backup as ours
