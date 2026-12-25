"""
Moves controls, their tests (RiskMesh's control events), findings and assurance reports from a RiskMesh export
into AssuranceMesh, keeping RiskMesh's ids: what RiskMesh keeps about a control's effect on risks (frequency and
impact reduction, failure rate, cost, lifetime, the risks it is on) stays in RiskMesh and still points at it.

No assessment is made up. RiskMesh recorded whether a control was implemented, not a conclusion on its design or
effectiveness, so every dimension starts NOT_ASSESSED. A finding closed or accepted in RiskMesh keeps that state,
with a note that its evidence or decision details are in RiskMesh's history.

A control test comes with who did it and how only when all of it can be read back as RiskMesh has it. Otherwise it
is marked as recorded in RiskMesh, whose sync then keeps its own details, and the notes say what stayed there.

Nothing is written unless asked (apply=True): first see what would happen, on a copy of the database.
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from coremesh.errors import ValidationError
from coremesh.files import read_at_most

from . import models
from .service import AssuranceMesh, today

MAX_BYTES = 200_000_000
IMPLEMENTATION = {"PLANNED": "PLANNED", "IN_PROGRESS": "IN_PROGRESS", "IMPLEMENTED": "IMPLEMENTED",
                  "RETIRED": "RETIRED"}
TEST_RESULT = {"PASSED": "PASSED", "FAILED": "FAILED", "PARTIAL": "PASSED_WITH_EXCEPTIONS"}
TEST_METHOD = {"TEST": "REPERFORMANCE", "REVIEW": "INSPECTION", "AUDIT": "INSPECTION"}
# RiskMesh's sync tells the kind of test from the method: one that says another kind would change it there
METHODS_OF = {"TEST": ("REPERFORMANCE", "AUTOMATED"), "REVIEW": ("INSPECTION", "OBSERVATION", "INQUIRY"),
              "AUDIT": ("INSPECTION", "OBSERVATION", "INQUIRY")}
SOURCE = {"AUDIT": "EXTERNAL_AUDIT", "ISAE3402": "ASSURANCE_REPORT", "PENTEST": "PENETRATION_TEST",
          "INTERNAL": "INTERNAL_AUDIT", "SUPPLIER": "OTHER", "OTHER": "OTHER"}
STATE = {"OPEN": "OPEN", "IN_PROGRESS": "IN_REMEDIATION", "CLOSED": "CLOSED", "ACCEPTED": "RISK_ACCEPTED"}
STANDARD = {"ISAE 3402": "ISAE_3402", "ISAE 3000": "ISAE_3000", "SOC 1": "SOC_1", "SOC 2": "SOC_2", "SOC 3": "SOC_3"}
OPINION = {"unqualified": "UNQUALIFIED", "qualified": "QUALIFIED", "adverse": "ADVERSE", "disclaimer": "DISCLAIMER"}
STAYS = ("frequency_reduction", "impact_reduction", "failure_rate", "annual_cost", "implementation_cost",
         "lifetime_years", "risk_ids", "driver_id", "driver_reduction", "detection_hours", "response_hours",
         "stops_exposure", "technique_ids", "attack_mitigation_ids", "event_ids", "in_place")
ISO_REF = re.compile(r"^(A\.)?\d+(\.\d+)*$")
ISO_2013_REF = re.compile(r"^A\.\d+\.\d+\.\d+$")      # Annex A had three levels in 2013, and has two in 2022
NIST_CSF_REF = re.compile(r"^[A-Z]{2}\.[A-Z]{2}-\d+$")
NOT_STATED = "not stated"                         # RiskMesh keeps no edition, and none is guessed
# how RiskMesh writes a framework before its number -> the framework and its version; a regulation has only one
FRAMEWORKS = {"CIS": ("CIS Controls", NOT_STATED), "GDPR": ("GDPR", "2016/679"), "NIS2": ("NIS2", "2022/2555"),
              "DORA": ("DORA", "2022/2554")}
NO_DESCRIPTION = "(no description in RiskMesh)"   # RiskMesh's sync reads it back as no description
RECORDED_THERE = "recorded in RiskMesh"           # who did a test: RiskMesh's sync then keeps its own details of it


def read_export(path: str) -> Dict[str, Any]:
    data = json.loads(read_at_most(str(Path(path)), MAX_BYTES, "The RiskMesh export"))
    if not isinstance(data, dict) or "version" not in data or not isinstance(data.get("controls", []), list):
        raise ValidationError("This is not a RiskMesh export (riskmesh export, or GET /api/export).")
    return data


def _person(data: Dict[str, Any], person_id: Optional[str]) -> Optional[str]:
    return next((p.get("name") for p in data.get("persons", []) if p.get("id") == person_id), None)


def _date(value: Any) -> Optional[str]:
    return str(value)[:10] if value else None


def _reference(written: str) -> Optional[Dict[str, str]]:
    """A reference as RiskMesh writes it ('A.8.13', 'CIS 7.1', 'Access policy 4.2') with its framework apart from
    the number, or None when it does not name one. RiskMesh's sync writes it back the same way."""
    text = " ".join(written.split())
    if ISO_REF.match(text):
        return {"framework": "ISO/IEC 27001", "version": "2013" if ISO_2013_REF.match(text) else "2022", "ref": text}
    if NIST_CSF_REF.match(text):
        return {"framework": "NIST CSF", "version": NOT_STATED, "ref": text}
    first, _, rest = text.partition(" ")
    if first.upper() in FRAMEWORKS and rest:
        framework, version = FRAMEWORKS[first.upper()]
        return {"framework": framework, "version": version, "ref": rest}
    name, _, number = text.rpartition(" ")
    return {"framework": name, "version": NOT_STATED, "ref": number} if name else None


def _key(prefix: str, text: str, taken: set) -> str:
    base = re.sub(r"[^A-Z0-9]+", "-", text.upper()).strip("-")[:40] or "X"
    key, n = (f"{prefix}-{base}" if prefix else base), 1
    while key in taken:
        n += 1
        key = f"{prefix}-{base}-{n}"
    taken.add(key)
    return key


def _count(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _how_tested(e: Dict[str, Any], result: str) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """How a control event was tested, as a ControlTest has it; what stays in RiskMesh; and what is assumed here."""
    kind, stays, assumed = e.get("event_type") or "", [], []
    how: Dict[str, Any] = {"method": TEST_METHOD.get(kind, "INSPECTION"), "dimension": "OPERATING_EFFECTIVENESS",
                           "performed_by": RECORDED_THERE}
    said = str(e.get("method") or "")
    method = re.sub(r"[^A-Z]", "", said.upper())
    if method in METHODS_OF.get(kind, ()):
        how["method"] = method
    else:
        assumed.append("method")
    if said and said != how["method"].lower():
        stays.append("method")
    if e.get("dimension") in models.DIMENSIONS:
        how["dimension"] = e["dimension"]
    else:
        assumed.append("dimension")
    # an unknown number of exceptions would be stored as none, and a test that passed has none
    sample, exceptions = _count(e.get("sample_size")), _count(e.get("exceptions"))
    if sample is not None and exceptions is not None and exceptions <= sample \
            and not (result == "PASSED" and exceptions):
        how.update(sample_size=sample, exceptions=exceptions)
    else:
        stays += [k for k in ("sample_size", "exceptions") if e.get(k) is not None]
    if e.get("evidence"):
        stays.append("evidence")         # where it is kept, in words: not a reference to evidence registered here
    tester = str(e.get("tester") or "")
    if tester and tester == tester.strip() and len(tester) <= 200 and not stays and not assumed:
        how["performed_by"] = tester
    elif tester:
        stays.insert(0, "tester")
    return how, stays, assumed


def plan(am: AssuranceMesh, data: Dict[str, Any]) -> Dict[str, Any]:
    """What the import would make, and what is not moved (it stays in RiskMesh)."""
    with am.read() as s:
        taken = {c.key for c in s.query(models.Control)} | {f.key for f in s.query(models.Finding)}
        classes: List[Any] = [models.Control, models.ControlTest, models.Finding, models.AssuranceReport]
        have = {cls: {x.id for x in s.query(cls)} for cls in classes}
    suppliers = {x["id"]: x.get("name") for x in data.get("suppliers", [])}
    out: Dict[str, Any] = {"create": [], "already_here": [], "not_moved": [], "notes": []}

    def add(cls: Any, row_id: str, fields: Dict[str, Any], label: str) -> None:
        item = {"kind": cls.__name__, "id": row_id, "label": label, "fields": fields}
        out["already_here" if row_id in have.get(cls, set()) else "create"].append(item)

    no_version: Set[str] = set()
    for c in data.get("controls", []):
        refs = []
        for written in c.get("iso_refs") or []:
            ref = _reference(str(written))
            if ref:
                refs.append(ref)
            else:
                out["notes"].append(f"Control {c.get('name') or c['id']}: the reference {str(written)!r} does not name "
                                    "its framework: not moved, and the next sync removes it in RiskMesh.")
        no_version |= {r["framework"] for r in refs if r["version"] == NOT_STATED}
        kind = (c.get("control_type") or "").upper()
        fields = {"key": _key("RM", c.get("name") or c["id"][:8], taken), "title": c.get("name") or c["id"],
                  "kind": kind if kind in models.CONTROL_KINDS else "PREVENTIVE",
                  "owner": _person(data, c.get("owner_id")), "framework_refs": refs,
                  "description": c.get("description") or NO_DESCRIPTION,
                  "implementation": IMPLEMENTATION.get(c.get("implementation_status") or "", "PLANNED")}
        add(models.Control, c["id"], fields, fields["title"])
        stays = [k for k in STAYS if c.get(k) not in (None, "", [], 0)]
        if stays:
            out["not_moved"].append({"kind": "Control", "id": c["id"], "stays_in_riskmesh": stays})
    names = {c["id"]: c.get("name") or c["id"] for c in data.get("controls", [])}
    guessed = 0
    if no_version:
        out["notes"].append(f"RiskMesh keeps no version of {', '.join(sorted(no_version))}: it is {NOT_STATED!r} on "
                            "those references until someone writes it.")
    for e in data.get("control_events", []):
        result = TEST_RESULT.get(e.get("status") or "")
        if result is None:
            out["notes"].append(f"Control event {e['id']} is still in progress in RiskMesh: not moved.")
            continue
        how, stays, assumed = _how_tested(e, result)
        if e["id"] not in have[models.ControlTest]:
            guessed += bool(assumed)
            if stays:
                out["notes"].append(f"{names.get(e['control_id'], e['control_id'])}, test of {_date(e.get('date'))}: "
                                    f"{', '.join(stays)} not moved, see RiskMesh.")
        add(models.ControlTest, e["id"], {
            "control_id": e["control_id"], **how,
            "result": result, "performed_on": _date(e.get("date")) or _date(e.get("created_at")),
            "description": e.get("description")}, f"{e.get('event_type')} {e.get('date')}")
    if guessed:
        out["notes"].append(f"{guessed} control tests have a method or dimension that is assumed, not recorded: "
                            f"they are marked '{RECORDED_THERE}'.")
    for f in data.get("findings", []):
        state = STATE.get(f.get("status") or "", "OPEN")
        reference = str(f.get("reference") or "").strip()
        key = _key("", reference, taken) if reference else _key("F", f["id"][:8], taken)
        fields = {"key": key, "title": f.get("title") or "(no title)",
                  "description": f.get("description"), "source": SOURCE.get(f.get("source_type") or "", "OTHER"),
                  "control_id": f.get("control_id"),
                  "severity": f.get("severity") if f.get("severity") in models.SEVERITY else "MEDIUM",
                  "owner": _person(data, f.get("owner_id")), "found_on": _date(f.get("found_at")),
                  "due": _date(f.get("due_at")), "state": state, "closed_on": _date(f.get("closed_at"))}
        if state == "RISK_ACCEPTED":
            fields["acceptance"] = {"decided_by": "recorded in RiskMesh", "decided_on": _date(f.get("updated_at")),
                                    "until": None, "justification": "See RiskMesh's history", "kind": "INTERNAL"}
            out["notes"].append(f"Finding {fields['key']} was accepted in RiskMesh without who, until when and why: "
                                "record them.")
        add(models.Finding, f["id"], fields, fields["title"])
    for r in data.get("assurance_reports", []):
        supplier = r.get("supplier_id")
        exceptions = [{"control": t.get("control") or t.get("reference"), "text": t["deviation"]}
                      for t in r.get("controls") or [] if t.get("deviation")]
        add(models.AssuranceReport, r["id"], {
            "title": r.get("name") or "(no name)", "kind": STANDARD.get(r.get("standard") or "", "OTHER"),
            "report_type": {"1": "TYPE_1", "2": "TYPE_2"}.get(str(r.get("report_type") or ""), "NOT_APPLICABLE"),
            "issuer": r.get("auditor"), "reference": f"RiskMesh assurance report {r['id']}",
            "subject": {"app": "contractmesh", "type": "supplier", "id": supplier,
                        "label": suppliers.get(supplier)} if supplier else None,
            "period_start": _date(r.get("period_start")), "period_end": _date(r.get("period_end")),
            "issued": _date(r.get("issued_on")),
            "opinion": OPINION.get(str(r.get("opinion") or "").lower(), "NOT_APPLICABLE"),
            "carve_outs": (("; ".join(r.get("subservice_organisations") or []) or None)
                           if (r.get("subservice_method") or "") == "carve-out" else None),
            "user_entity_controls": [c.get("text") for c in r.get("cuecs") or [] if c.get("text")],
            "exceptions": exceptions}, r.get("name") or r["id"])
    return out


def apply(am: AssuranceMesh, data: Dict[str, Any]) -> Dict[str, Any]:
    """Creates what plan() lists, in one transaction."""
    from coremesh.values import date_of
    p = plan(am, data)
    with am.write("Moved from RiskMesh") as s:
        for kind in ("Control", "ControlTest", "Finding", "AssuranceReport"):
            for item in (x for x in p["create"] if x["kind"] == kind):
                f = dict(item["fields"])
                if kind == "Control":
                    description, implementation = f.pop("description"), f.pop("implementation")
                    c = models.Control(id=item["id"], **f)
                    s.add(c)
                    s.flush()
                    s.add(models.ControlVersion(control_id=c.id, number=1, description=description,
                                                change_reason="Moved from RiskMesh"))
                    s.add(models.Implementation(control_id=c.id, scope="As recorded in RiskMesh",
                                                state=implementation,
                                                implemented_on=today() if implementation == "IMPLEMENTED" else None))
                    continue
                for name in list(f):
                    if name in ("performed_on", "found_on", "due", "closed_on", "period_start", "period_end", "issued"):
                        f[name] = date_of(f[name], name)
                if kind == "ControlTest":
                    f["performed_on"] = f["performed_on"] or today()
                    s.add(models.ControlTest(id=item["id"], **f))
                elif kind == "Finding":
                    f["found_on"] = f["found_on"] or today()
                    s.add(models.Finding(id=item["id"], **f))
                else:
                    s.add(models.AssuranceReport(id=item["id"], **f))
            s.flush()
    return {"created": len(p["create"]), "already_here": len(p["already_here"]), "not_moved": p["not_moved"],
            "notes": p["notes"]}


def summary(p: Dict[str, Any]) -> List[str]:
    lines = [f"create      {x['kind']:<16} {x['label']}" for x in p["create"]]
    lines += [f"already     {x['kind']:<16} {x['label']}" for x in p["already_here"]]
    lines += [f"in RiskMesh {x['kind']:<16} {', '.join(x['stays_in_riskmesh'])}" for x in p["not_moved"]]
    return lines + [f"note: {n}" for n in p["notes"]]
