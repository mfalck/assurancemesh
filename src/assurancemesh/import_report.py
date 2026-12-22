"""
Storing an assurance report from a draft that a person has reviewed (report_pdf makes the draft from the PDF).

`plan` says what the draft would give and what is wrong with it; `apply` stores the report and a finding for each
tested control with an exception, all or none. The PDF is not kept: the report says where the approved copy is, and the
audit log has the file's name and SHA-256. The report is not marked as reviewed: what it shows for our controls is
concluded afterwards, as for any other report.
"""

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from coremesh import sql as audit_sql
from coremesh.errors import DomainError, ValidationError
from coremesh.values import date_of, one_of
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .models import AssuranceReport, Finding, Implementation
from .report_pdf import FORMAT, MAX_BYTES, MAX_CONTROLS, MAX_OWN_CONTROLS, VERSION
from .service import AssuranceMesh

DATES = ("period_start", "period_end", "issued", "expires")
TEXTS = {"title": 300, "issuer": 200, "reference": 500, "scope": 30_000, "carve_outs": 30_000, "finding_prefix": 40}
OF_TESTED = ("reference", "control", "test", "result", "response")


@dataclass
class Plan:
    title: str = ""
    kind: str = ""
    reference: str = ""
    fields: Dict[str, Any] = field(default_factory=dict)          # of the report
    findings: List[Dict[str, Any]] = field(default_factory=list)  # key, title and description
    problems: List[str] = field(default_factory=list)             # why it cannot be stored
    warnings: List[str] = field(default_factory=list)             # what a person should look at
    source: Dict[str, Any] = field(default_factory=dict)


def read_draft(content: bytes) -> Dict[str, Any]:
    if len(content) > MAX_BYTES:
        raise ValidationError(f"The draft is larger than {MAX_BYTES // 1_000_000} MB.")
    try:
        draft = json.loads(content.decode("utf-8-sig"))
    except ValueError as e:                   # also text that is not UTF-8
        raise ValidationError(f"The draft is not valid JSON: {e}") from e
    if not isinstance(draft, dict) or draft.get("format") != FORMAT or draft.get("version") != VERSION:
        raise ValidationError("This is not a draft of an assurance report. Make one from the PDF first.")
    return draft


def _text(p: Plan, value: Any, name: str, longest: int) -> Optional[str]:
    if value is not None and not isinstance(value, str):
        p.problems.append(f"{name} must be text")
        return None
    text = (value or "").strip()
    if len(text) > longest:
        p.problems.append(f"{name} is longer than {longest:,} characters")
    return text or None


def _choice(p: Plan, draft: Dict[str, Any], name: str, allowed: Tuple[str, ...]) -> Optional[str]:
    value = draft.get(name)
    try:
        return one_of(value, allowed, name) if value is not None else None
    except ValidationError as e:
        p.problems.append(str(e))
        return None


def plan(am: AssuranceMesh, draft: Dict[str, Any]) -> Plan:
    """What the draft would give. Nothing is written."""
    with am.read() as s:
        return _plan(am, s, draft)


def _plan(am: AssuranceMesh, s: Session, draft: Dict[str, Any]) -> Plan:
    p = Plan()
    unknown = set(draft) - {"format", "version", "source", "kind", "report_type", "opinion", "supplier", *DATES, *TEXTS,
                            "user_entity_controls", "tested_controls", "found", "notes"}
    if unknown:
        p.problems.append(f"the draft has unknown fields: {', '.join(sorted(map(str, unknown)))}")
    source = draft.get("source")
    p.source = {k: str(source[k])[:200] for k in ("filename", "sha256") if source.get(k)} if isinstance(
        source, dict) else {}
    said = {name: _text(p, draft.get(name), name, longest) for name, longest in TEXTS.items()}
    p.title, p.reference = said["title"] or "", said["reference"] or ""
    p.kind = _choice(p, draft, "kind", models.REPORT_KINDS) or ""
    report_type = _choice(p, draft, "report_type", models.REPORT_TYPES)
    opinion = _choice(p, draft, "opinion", models.OPINIONS)
    if not p.title:
        p.problems.append("give the report a title")
    if not p.reference:
        p.problems.append("write where the approved copy is kept (reference)")
    if not p.kind and draft.get("kind") is None:
        p.problems.append("say what kind of report it is (kind)")
    if draft.get("opinion") is None:
        p.problems.append("say what the auditor's opinion is (opinion); NOT_APPLICABLE when there is none")
    for name in DATES:
        try:
            p.fields[name] = date_of(draft.get(name) or None, name)
        except DomainError as e:
            p.problems.append(str(e))
    p.fields.update(report_type=report_type or "NOT_APPLICABLE", opinion=opinion or "NOT_APPLICABLE",
                    issuer=said["issuer"], scope=said["scope"], carve_outs=said["carve_outs"],
                    subject=_supplier(s, p, draft.get("supplier")))
    p.fields["user_entity_controls"] = _own(p, draft.get("user_entity_controls") or [])
    _tested(s, p, draft.get("tested_controls") or [], said["finding_prefix"])
    if opinion in ("QUALIFIED", "ADVERSE", "DISCLAIMER"):
        p.warnings.append("the auditor's opinion has a reservation: read what it is about")
    if p.title and p.kind:
        _look(am, s, p)
    return p


def _own(p: Plan, items: Any) -> List[str]:
    if not isinstance(items, list) or not all(isinstance(x, str) for x in items) or len(items) > MAX_OWN_CONTROLS:
        p.problems.append(f"user_entity_controls must be a list of at most {MAX_OWN_CONTROLS} texts")
        return []
    return [x.strip() for x in items if x.strip()]


def _known(s: Session) -> Dict[str, str]:
    """The suppliers that reports and implementations here already name: id and name."""
    refs = (*s.scalars(select(AssuranceReport.subject)), *s.scalars(select(Implementation.supplier)))
    return {str(r["id"]): str(r["label"]) for r in refs if r and r.get("label")}


def suppliers(am: AssuranceMesh) -> List[Tuple[str, str]]:
    """The name and id of each supplier that is known here, by name. ContractMesh has them all."""
    with am.read() as s:
        return sorted(((name, i) for i, name in _known(s).items()), key=lambda x: x[0].casefold())


def _supplier(s: Session, p: Plan, value: Any) -> Optional[Dict[str, Any]]:
    value = value if isinstance(value, dict) else {}
    label = _text(p, value.get("label"), "supplier label", 300)
    supplier_id = _text(p, value.get("id"), "supplier id", 100)
    if label and not supplier_id:
        supplier_id = {name.casefold(): i for i, name in _known(s).items()}.get(label.casefold())
        if not supplier_id:
            p.problems.append(f"the supplier {label!r} is not known here: write its id from ContractMesh too")
    if not supplier_id:
        if not label:
            p.warnings.append("no supplier is given: RiskMesh does not read the report without one")
        return None
    return {"app": "contractmesh", "type": "supplier", "id": supplier_id, "label": label}


def _tested(s: Session, p: Plan, rows: Any, prefix: Optional[str]) -> None:
    """The exceptions of the report, and a finding for each control that has one."""
    p.fields["exceptions"] = []
    if not isinstance(rows, list) or len(rows) > MAX_CONTROLS:
        p.problems.append(f"tested_controls must be a list of at most {MAX_CONTROLS:,}")
        return
    unclear: List[str] = []
    findings: Dict[str, Dict[str, Any]] = {}
    for n, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or row.get("deviation") not in (True, False, None):
            p.problems.append(f"tested control {n} must say its deviation: true, false or null")
            continue
        c = {name: _text(p, row.get(name), f"tested control {n}, {name}", 30_000) for name in OF_TESTED}
        name = " ".join(x for x in (c["reference"], c["control"]) if x) or f"tested control {n}"
        if row.get("deviation") is None:
            unclear.append(c["reference"] or f"number {n}")
        if not row.get("deviation"):
            continue
        answer = f"Management's response: {c['response']}" if c["response"] else None
        text = "\n\n".join(x for x in (c["result"], answer) if x)
        if not text:
            p.problems.append(f"tested control {n} has an exception, but not what it was (result)")
            continue
        p.fields["exceptions"].append({"control": name[:300], "text": text})
        key = f"{prefix}-{c['reference'] or n}"
        described = text + (f"\n\nTest: {c['test']}" if c["test"] else "")
        if key in findings:                   # the control was tested in more than one way
            findings[key]["description"] += "\n\n" + described
        else:
            findings[key] = {"key": key, "title": name if len(name) <= 200 else name[:199] + "…",
                             "description": described}
    if unclear:
        more = f" and {len(unclear) - 5} more" if len(unclear) > 5 else ""
        p.warnings.append(f"it is not clear whether there was an exception for {', '.join(unclear[:5])}{more}: "
                          "they are not stored as exceptions")
    if findings and not prefix:
        p.warnings.append("no finding_prefix: the exceptions are kept on the report, and no findings are made")
        return
    p.findings = list(findings.values())
    if any(len(f["key"]) > 60 for f in p.findings):
        p.problems.append("a finding's number is longer than 60 characters: shorten the references")
    here = set(s.scalars(select(Finding.key).where(Finding.key.in_([f["key"] for f in p.findings]))))
    if here:
        p.problems.append(f"there are findings numbered {', '.join(sorted(here)[:5])} here: give another "
                          "finding_prefix")


def _look(am: AssuranceMesh, s: Session, p: Plan) -> None:
    """The same rules as for a report recorded by hand, and whether it is here already."""
    report = AssuranceReport(title=p.title, kind=p.kind, reference=p.reference or "-", **p.fields)
    try:
        am._check_report(s, report)      # it is not added, so nothing is stored
    except DomainError as e:
        p.problems.append(str(e))
    supplier = (p.fields["subject"] or {}).get("id")
    for r in s.scalars(select(AssuranceReport).where(AssuranceReport.kind == p.kind)):
        if ((r.subject or {}).get("id") == supplier and r.period_end == p.fields.get("period_end")
                and r.title.casefold() == p.title.casefold()):
            p.problems.append("the report is here already")
            break


def apply(am: AssuranceMesh, draft: Dict[str, Any]) -> Dict[str, Any]:
    """Stores the report and its findings in one transaction."""
    with am.write("Imported from a PDF") as s:
        p = _plan(am, s, draft)
        if p.problems:
            raise ValidationError(f"The draft cannot be stored, and nothing was written: {'; '.join(p.problems[:5])}.")
        report = am._add_report(s, p.title, p.kind, p.reference, p.fields)
        found_on = p.fields.get("issued") or p.fields.get("period_end")
        for f in p.findings:
            am._add_finding(s, f["key"], f["title"], {
                "description": f["description"], "source": "ASSURANCE_REPORT", "report_id": report.id,
                **({"found_on": found_on} if found_on else {})})
        result = {"report": report.id, "exceptions": len(p.fields["exceptions"]), "findings": len(p.findings)}
        audit_sql.append(s, models.AUDIT_LOG, "IMPORT", "assurance_reports", report.id, {**p.source, **result})
    return result
