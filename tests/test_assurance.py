"""AssuranceMesh's rules, its API, and that it stands on its own."""

import datetime as dt
import subprocess
import sys

import pytest
from coremesh.authorization import Roles
from coremesh.errors import ConflictError, PermissionDenied, ValidationError
from fastapi.testclient import TestClient

from assurancemesh import db, models
from assurancemesh.api import create_app
from assurancemesh.service import AssuranceMesh

ISO = {"framework": "ISO/IEC 27001", "version": "2022", "ref": "A.8.13"}
SERVICE = {"app": "contractmesh", "type": "service", "id": "svc-1", "label": "Customer data platform"}
SUPPLIER = {"app": "contractmesh", "type": "supplier", "id": "sup-1", "label": "Example Hosting A/S"}


def api_routes(app):
    """(path, endpoint) of every route, also those in included routers (FastAPI 0.165 keeps them nested)."""
    for route in app.routes:
        nested = getattr(route, "effective_route_contexts", None)
        if nested is not None:
            yield from ((c.path, c.endpoint) for c in nested())
        else:
            yield getattr(route, "path", ""), getattr(route, "endpoint", None)


@pytest.fixture
def am(tmp_path):
    return AssuranceMesh(db.open_database(f"sqlite:///{tmp_path / 'am.db'}"), actor="tester")


@pytest.fixture
def control(am):
    return am.create_control("CTL-BACKUP-01", "Backup of customer data", "Customer data is backed up daily and a "
                             "restore is tested each quarter.", owner="Ops lead", framework_refs=[ISO])


def test_a_control_is_not_assessed_until_someone_concludes(am, control):
    st = am.status(control.key)
    assert {d: v["conclusion"] for d, v in st["dimensions"].items()} == {
        "DESIGN": "NOT_ASSESSED", "IMPLEMENTATION": "NOT_ASSESSED", "OPERATING_EFFECTIVENESS": "NOT_ASSESSED"}
    am.add_implementation(control.key, "Customer data platform", service=SERVICE, state="IMPLEMENTED")
    assert am.status(control.key)["dimensions"]["IMPLEMENTATION"]["conclusion"] == "NOT_ASSESSED"


def test_framework_references_are_version_aware(am):
    with pytest.raises(ValidationError, match="its version"):
        am.create_control("C2", "x", "y", framework_refs=[{"framework": "ISO/IEC 27001", "ref": "A.8.13"}])
    am.create_control("C3", "Logging", "Logs are kept.", framework_refs=[
        {"framework": "CIS Controls", "version": "8", "ref": "8.2"}, ISO])
    assert [c.key for c in am.controls(framework="CIS Controls")] == ["C3"]


def test_the_three_dimensions_are_concluded_apart_and_in_order(am, control):
    am.assess(control.key, "DESIGN", "EFFECTIVE", "The procedure covers files and databases.", "Security lead")
    with pytest.raises(ValidationError, match="tests or evidence"):
        am.assess(control.key, "OPERATING_EFFECTIVENESS", "EFFECTIVE", "Seems fine.", "Security lead")
    test = am.record_test(control.key, "REPERFORMANCE", "PASSED", "Security lead", sample_size=4, population=13,
                          period_start="2026-01-01", period_end="2026-03-31")
    with pytest.raises(ValidationError, match="implementation first"):
        am.assess(control.key, "OPERATING_EFFECTIVENESS", "EFFECTIVE", "Restore tested.", "Security lead",
                  test_ids=[test.id])
    am.assess(control.key, "IMPLEMENTATION", "EFFECTIVE", "In place on the platform.", "Security lead")
    am.assess(control.key, "OPERATING_EFFECTIVENESS", "EFFECTIVE", "Restore tested.", "Security lead",
              test_ids=[test.id], statement="FACT")
    dims = am.status(control.key)["dimensions"]
    assert [dims[d]["conclusion"] for d in models.DIMENSIONS] == ["EFFECTIVE"] * 3


def test_a_failed_test_changes_no_conclusion_but_shows_beside_it(am, control):
    am.assess(control.key, "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead", assessed_on="2026-01-10")
    t = am.record_test(control.key, "REPERFORMANCE", "PASSED", "Lead", performed_on="2026-01-05", sample_size=4)
    am.assess(control.key, "OPERATING_EFFECTIVENESS", "EFFECTIVE", "Tested.", "Lead", test_ids=[t.id],
              assessed_on="2026-01-10")
    am.record_test(control.key, "REPERFORMANCE", "FAILED", "Lead", performed_on="2026-04-02", sample_size=4,
                   exceptions=2)
    st = am.status(control.key)
    oe = st["dimensions"]["OPERATING_EFFECTIVENESS"]
    assert oe["conclusion"] == "EFFECTIVE" and oe["failed_tests_since"] == 1
    assert st["tests"] == {"performed": 2, "failed": 1, "with_exceptions": 0, "items_tested": 8, "exceptions": 2,
                           "exception_rate": 0.25, "last": dt.date(2026, 4, 2)}
    assert [x["key"] for x in am.overview()["failed_tests_since_assessment"]] == ["CTL-BACKUP-01"]


def test_a_test_that_fails_later_the_same_day_counts(am, control):
    am.assess(control.key, "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead")
    am.record_test(control.key, "INSPECTION", "FAILED", "Lead")                 # before the assessment, and not in it
    known = am.record_test(control.key, "INSPECTION", "FAILED", "Lead")
    am.assess(control.key, "OPERATING_EFFECTIVENESS", "PARTIALLY_EFFECTIVE", "One failed.", "Lead",
              test_ids=[known.id])

    def failed():
        return am.status(control.key)["dimensions"]["OPERATING_EFFECTIVENESS"]["failed_tests_since"]
    assert failed() == 0
    am.record_test(control.key, "INSPECTION", "PASSED", "Lead")
    assert failed() == 0
    am.record_test(control.key, "INSPECTION", "FAILED", "Lead")
    assert failed() == 1
    am.record_test(control.key, "INSPECTION", "FAILED", "Lead", performed_on="2020-01-01")   # an old one, recorded now
    assert failed() == 1


def test_test_counts_are_consistent(am, control):
    with pytest.raises(ValidationError, match="more exceptions"):
        am.record_test(control.key, "INSPECTION", "FAILED", "Lead", sample_size=2, exceptions=3)
    with pytest.raises(ValidationError, match="larger than the population"):
        am.record_test(control.key, "INSPECTION", "PASSED", "Lead", sample_size=20, population=10)
    with pytest.raises(ValidationError, match="did not simply pass"):
        am.record_test(control.key, "INSPECTION", "PASSED", "Lead", sample_size=20, exceptions=1)
    no_items = am.record_test(control.key, "INQUIRY", "PASSED", "Lead")
    assert no_items.sample_size is None and am.status(control.key)["tests"]["exception_rate"] is None


def test_what_was_tested_and_concluded_stays_as_it_was(am, control):
    a = am.assess(control.key, "DESIGN", "INEFFECTIVE", "Files are left out.", "Lead")
    with pytest.raises(ConflictError), am.write() as s:
        s.get(models.Assessment, a.id).conclusion = "EFFECTIVE"
    am.revise_control(control.key, "Customer data and files are backed up daily.", "Files added")
    full = am.control(control.key)
    assert [v.number for v in full["versions"]] == [1, 2]
    assert am.status(control.key)["dimensions"]["DESIGN"]["on_current_version"] is False


def test_findings_close_with_evidence_and_acceptance_is_recorded_not_made(am, control):
    f = am.create_finding("F-1", "Files not in the backup", control_id=control.id, severity="HIGH",
                          source="INTERNAL_AUDIT", due="2026-03-31")
    with pytest.raises(ValidationError, match="evidence"):
        am.set_finding_state(f.id, "CLOSED")
    with pytest.raises(ValidationError, match="decided_by"):
        am.set_finding_state(f.id, "RISK_ACCEPTED", acceptance={"decided_by": "CISO"})
    accepted = am.set_finding_state(f.id, "RISK_ACCEPTED", acceptance={
        "decided_by": "CISO", "decided_on": "2026-02-01", "until": "2026-06-30", "justification": "Planned fix",
        "kind": "INTERNAL"})
    assert accepted.acceptance["kind"] == "INTERNAL"
    e = am.register_evidence("Restore of files", "dms://evidence/restore-files", control_ids=[control.id])
    closed = am.set_finding_state(f.id, "CLOSED", evidence_ids=[e.id])
    assert closed.closed_on == dt.date.today()
    with pytest.raises(ValidationError, match="reopened"):
        am.set_finding_state(f.id, "OPEN")


def test_an_assurance_report_says_what_it_covers_and_what_it_does_not(am, control):
    with pytest.raises(ValidationError, match="type 1"):
        am.register_report("ISAE 3402 2025", "ISAE_3402", "dms://isae/2025")
    with pytest.raises(ValidationError, match="covers a period"):
        am.register_report("ISAE 3402 2025", "ISAE_3402", "dms://isae/2025", report_type="TYPE_2")
    r = am.register_report("ISAE 3402 type 2, 2025", "ISAE_3402", "dms://isae/2025", report_type="TYPE_2",
                           period_start="2025-01-01", period_end="2025-12-31", expires="2026-12-31",
                           subject=SUPPLIER, opinion="QUALIFIED", carve_outs="The data centre operator",
                           user_entity_controls=["The customer reviews access every quarter."],
                           exceptions=[{"control": "Backup", "text": "2 of 25 restores not documented"}])
    assert am.overview()["reports_not_reviewed"][0]["id"] == r.id
    reviewed = am.review_report(r.id, "Covers backup of databases; files are not in scope.", "Security lead",
                                control_ids=[control.id])
    assert reviewed.control_ids == [control.id] and am.control(control.key)["reports"][0].id == r.id
    with pytest.raises(ValidationError, match="must be in contractmesh"):
        am.register_report("x", "SOC_2", "y", report_type="TYPE_1", subject={**SUPPLIER, "app": "riskmesh"})


def test_evidence_supports_a_control_only_when_said(am, control):
    e = am.register_evidence("Backup log", "dms://logs/backup")
    with pytest.raises(ValidationError, match="Name the controls"):
        am.review_evidence(e.id, "SUPPORTS_CONTROL", "Lead")
    with pytest.raises(ValidationError, match="limitations"):
        am.review_evidence(e.id, "INSUFFICIENT", "Lead")


def test_assurancemesh_does_not_depend_on_contractmesh_or_riskmesh():
    code = ("import sys, assurancemesh.api, assurancemesh.cli, assurancemesh.service; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('contractmesh', 'riskmesh')))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()
    assert out == "[]"


# -- the API ------------------------------------------------------------------------------------------------

@pytest.fixture
def tokens(am):
    return {role: am.create_token(f"{role}-app", role) for role in ("viewer", "editor", "admin")}


def test_every_route_has_a_role_and_tokens_decide(am, tokens):
    app = create_app(am)
    routes = [(path, endpoint) for path, endpoint in api_routes(app) if path.startswith("/api/")]
    assert len(routes) > 20
    assert [path for path, endpoint in routes if Roles.required(endpoint) is None] == []
    client = TestClient(app)
    assert client.get("/api/v1/controls").status_code == 401
    body = {"key": "C-1", "title": "Backup", "description": "Daily."}
    assert client.post("/api/v1/controls", json=body,
                       headers={"Authorization": f"Bearer {tokens['viewer']}"}).status_code == 403
    r = client.post("/api/v1/controls", json=body, headers={"Authorization": f"Bearer {tokens['editor']}",
                                                            "X-On-Behalf-Of": "ann@contractmesh"})
    assert r.status_code == 201
    refused = [e for e in am.audit_log(entity_type="request") if e["action"] == "REFUSED"]
    assert [e["changes"]["why"] for e in refused] == ["no valid token", "refused: needs editor, the caller is viewer"]
    signed_in = [e for e in am.audit_log(entity_type="request") if e["action"] == "SIGN_IN"]
    assert [(e["actor"], e["changes"]["how"], e["changes"]["address"]) for e in signed_in] == [
        ("token:viewer-app", "API token", "testclient"), ("token:editor-app", "API token", "testclient")]
    assert am.audit_log(entity_type="Control")[0]["on_behalf_of"] == "ann@contractmesh"


def test_contractmesh_and_riskmesh_read_the_status(am, control, tokens):
    client = TestClient(create_app(am))
    h = {"Authorization": f"Bearer {tokens['viewer']}", "X-Correlation-ID": "req-1"}
    one = client.get(f"/api/v1/controls/{control.id}/status", headers=h)
    assert one.status_code == 200 and one.headers["x-correlation-id"] == "req-1"
    assert one.json()["control"] == {"app": "assurancemesh", "type": "control", "id": control.id,
                                     "label": "CTL-BACKUP-01 Backup of customer data"}
    assert [x["key"] for x in client.get("/api/v1/controls/status", headers=h).json()] == ["CTL-BACKUP-01"]
    later = client.get("/api/v1/controls/status", params={"changed_since": "2999-01-01T00:00:00Z"}, headers=h)
    assert later.json() == []
    csv = client.get("/api/v1/export.csv", headers=h).text.splitlines()
    assert csv[1].startswith("CTL-BACKUP-01,Backup of customer data,PREVENTIVE,Ops lead,1,NOT_ASSESSED")
    danish = client.get("/api/v1/export.csv?danish_excel=true", headers=h).text
    assert danish.startswith("\ufeff") and danish.splitlines()[1].startswith("CTL-BACKUP-01;Backup of customer data;")


def test_the_status_keeps_the_fields_riskmesh_works_its_figures_out_from(am, control, tokens):
    """RiskMesh lets a control's effect count only while these say that it works: a field that is renamed or left out
    here would move its risk figures (riskmesh/services/integration.py, _concluded)."""
    place = am.add_implementation(control.id, "Site A", state="IMPLEMENTED")
    test = am.record_test(control.id, "REPERFORMANCE", "PASSED", "Lead", performed_on="2026-01-05", sample_size=4)
    am.assess(control.id, "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead", assessed_on="2026-01-10")
    am.assess(control.id, "OPERATING_EFFECTIVENESS", "EFFECTIVE", "Tested.", "Lead", test_ids=[test.id],
              assessed_on="2026-01-10")
    am.record_test(control.id, "REPERFORMANCE", "FAILED", "Lead", performed_on="2026-02-05", sample_size=4,
                   exceptions=1)
    client = TestClient(create_app(am))
    (x,) = client.get("/api/v1/controls/status", headers={"Authorization": f"Bearer {tokens['viewer']}"}).json()
    assert x["control"]["id"] == control.id
    assert [(i["id"], i["scope"], i["state"]) for i in x["implementations"]] == [(place.id, "Site A", "IMPLEMENTED")]
    assert x["dimensions"]["DESIGN"] == {"conclusion": "NOT_ASSESSED"}
    said = x["dimensions"]["OPERATING_EFFECTIVENESS"]
    expected = {"conclusion": "EFFECTIVE", "assessed_on": "2026-01-10", "on_current_version": True,
                "overdue_review": False, "failed_tests_since": 1, "not_assessed_in": []}
    assert {k: said[k] for k in expected} == expected
    assert said["assessment_id"] and isinstance(said["weak_basis"], list)
    assert {"period_start", "period_end", "implementation_id"} <= set(said)
    assert x["proven_until"] == "2026-02-05" and "frequency" in x


def test_roles_are_checked_in_the_service_too(am):
    am.act_as("reader", role="viewer")
    with pytest.raises(PermissionDenied):
        am.create_control("C", "x", "y")


def test_a_deadline_is_moved_with_a_reason_that_can_be_read_again(am, control, tokens):
    f = am.create_finding("F-1", "Not restored", control_id=control.id)
    am.update_finding(f.id, due="2026-03-31")                             # the first deadline needs no reason
    for new in ("2026-06-30", None):
        with pytest.raises(ValidationError, match="Say why the deadline is changed"):
            am.update_finding(f.id, "  ", due=new)
    assert am.findings()[0].due == dt.date(2026, 3, 31)
    am.update_finding(f.id, due="2026-03-31", owner="IT")                 # the same deadline
    client = TestClient(create_app(am))
    h = {"Authorization": f"Bearer {tokens['editor']}"}
    where = f"/api/v1/findings/{f.id}"
    assert client.patch(where, json={"due": "2026-06-30"}, headers=h).status_code == 422
    r = client.patch(where, json={"due": "2026-06-30"}, headers={**h, "X-Change-Reason": "Waits for new storage"})
    assert r.status_code == 200 and r.json()["due"] == "2026-06-30"
    am.update_finding(f.id, "The system is closed", due=None)
    seen = client.get(f"{where}/deadlines", headers={"Authorization": f"Bearer {tokens['viewer']}"}).json()
    assert [(x["before"], x["after"], x["reason"]) for x in seen] == [
        (None, "2026-03-31", None), ("2026-03-31", "2026-06-30", "Waits for new storage"),
        ("2026-06-30", None, "The system is closed")]
    assert all(x["by"] and x["on"] for x in seen)
