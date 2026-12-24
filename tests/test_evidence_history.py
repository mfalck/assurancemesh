"""Each review of evidence is kept, and a wrong reference is corrected without losing what it was."""

import pytest
from coremesh.errors import PermissionDenied, ValidationError
from fastapi.testclient import TestClient
from sqlalchemy import text
from test_assurance import am, control  # noqa: F401

from assurancemesh import db, models
from assurancemesh.api import create_app
from assurancemesh.service import AssuranceMesh


@pytest.fixture
def evidence(am, control):  # noqa: F811
    return am.register_evidence("Restore log, Q1", "case 17", control_ids=[control.id], period_start="2026-01-01",
                                period_end="2026-03-31")


def test_every_review_is_kept_with_what_it_looked_at(am, evidence):  # noqa: F811
    am.review_evidence(evidence.id, "INSUFFICIENT", "Ann", "March is missing", "2026-04-02")
    now = am.review_evidence(evidence.id, "SUPPORTS_CONTROL", "Bo", "", "2026-04-09")
    assert (now.state, now.reviewed_by, now.limitations) == ("SUPPORTS_CONTROL", "Bo", "")
    first, second = am.evidence_history(evidence.id)["reviews"]
    assert (first.number, first.state, first.reviewed_by, str(first.reviewed_on), first.limitations) == (
        1, "INSUFFICIENT", "Ann", "2026-04-02", "March is missing")
    assert (second.number, second.state) == (2, "SUPPORTS_CONTROL")
    assert first.looked_at["reference"] == "case 17" and first.looked_at["period_end"] == "2026-03-31"


def test_a_correction_keeps_what_it_was_and_who_said_why(am, evidence):  # noqa: F811
    am.act_as("carl")
    e = am.correct_evidence(evidence.id, "The case number was mistyped", reference=" case 71 ", title=evidence.title)
    assert e.reference == "case 71" and e.corrected_since_review is not True      # nobody had reviewed it
    c, = am.evidence_history(evidence.id)["corrections"]
    assert (c.changes, c.reason, c.corrected_by, c.after_review) == (
        {"reference": ["case 17", "case 71"]}, "The case number was mistyped", "carl", 0)


def test_a_review_of_something_else_is_marked_until_it_is_reviewed_again(am, evidence):  # noqa: F811
    am.review_evidence(evidence.id, "SUPPORTS_CONTROL", "Ann")
    e = am.correct_evidence(evidence.id, "Clearer", title="Restore log, first quarter")
    assert not e.corrected_since_review and am.overview()["evidence_corrected"] == []   # the same document
    e = am.correct_evidence(evidence.id, "Wrong case", reference="case 71")
    assert e.state == "SUPPORTS_CONTROL" and e.corrected_since_review                    # marked, not concluded for you
    assert am.overview()["evidence_corrected"] == [{"id": e.id, "title": e.title}]
    assert am.evidence_history(e.id)["reviews"][0].looked_at["reference"] == "case 17"
    assert not am.review_evidence(e.id, "SUPPORTS_CONTROL", "Ann").corrected_since_review
    assert am.overview()["evidence_corrected"] == []


@pytest.mark.parametrize("reason,fields,why", [
    ("", {"reference": "case 71"}, "Say why"), ("x", {"reference": " "}, "where it is kept"),
    ("x", {"reference": "case 17"}, "Nothing is changed"), ("x", {}, "Nothing is changed"),
    ("x", {"control_ids": []}, "Name the controls"), ("x", {"period_end": "2025-01-01"}, "ends before it starts"),
    ("x", {"state": "REVIEWED"}, "Unknown fields"), ("x", {"limitations": "none"}, "Unknown fields")])
def test_a_correction_that_does_not_hold_is_refused(am, evidence, reason, fields, why):  # noqa: F811
    am.review_evidence(evidence.id, "SUPPORTS_CONTROL", "Ann")
    with pytest.raises(ValidationError, match=why):
        am.correct_evidence(evidence.id, reason, **fields)
    assert am.evidence_history(evidence.id)["corrections"] == [] and am.evidence()[0].reference == "case 17"


def test_the_history_cannot_be_changed_or_deleted(am, evidence):  # noqa: F811
    am.review_evidence(evidence.id, "REVIEWED", "Ann")
    am.correct_evidence(evidence.id, "Wrong case", reference="case 71")
    for cls, field in ((models.EvidenceReview, "reviewed_by"), (models.EvidenceCorrection, "reason")):
        with pytest.raises(Exception, match=cls.__name__), am.write() as s:
            setattr(s.query(cls).one(), field, "someone else")
        with pytest.raises(Exception, match=cls.__name__), am.write() as s:
            s.delete(s.query(cls).one())
    assert am.verify_audit()["ok"]


@pytest.mark.parametrize("then", ["review", "correct"])
def test_a_review_from_an_earlier_version_becomes_the_first(tmp_path, then):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    old = AssuranceMesh(db.open_database(url))
    e = old.register_evidence("Log", "case 1")
    old.review_evidence(e.id, "REVIEWED", "Ann", "Only May", "2026-06-01")
    with old.sessions.kw["bind"].begin() as c:      # as a database was before there was a history
        c.execute(text("DROP TABLE evidence_reviews"))
        c.execute(text("DROP TABLE evidence_corrections"))
        c.execute(text("ALTER TABLE evidence DROP COLUMN corrected_since_review"))
    old.sessions.kw["bind"].dispose()
    new = AssuranceMesh(db.open_database(url))
    only, = new.evidence_history(e.id)["reviews"]
    assert (only.number, only.reviewed_by, only.limitations) == (1, "Ann", "Only May")
    if then == "review":
        new.review_evidence(e.id, "INSUFFICIENT", "Bo", "Too short")
        assert [(r.number, r.reviewed_by) for r in new.evidence_history(e.id)["reviews"]] == [(1, "Ann"), (2, "Bo")]
    else:
        assert new.correct_evidence(e.id, "Wrong case", reference="case 2").corrected_since_review
        found = new.evidence_history(e.id)
        assert found["reviews"][0].looked_at["reference"] == "case 1" and found["corrections"][0].after_review == 1


def test_over_the_api(am, evidence):  # noqa: F811
    client = TestClient(create_app(am))
    viewer, editor = ({"Authorization": f"Bearer {am.create_token(r, r)}"} for r in ("viewer", "editor"))
    path = f"/api/v1/evidence/{evidence.id}"
    client.post(f"{path}/review", json={"state": "REVIEWED", "reviewed_by": "Ann"}, headers=editor)
    body = {"reason": "Wrong case", "reference": "case 71"}
    assert client.post(f"{path}/correct", json=body, headers=viewer).status_code == 403
    assert client.post(f"{path}/correct", json={"reference": "case 71"}, headers=editor).status_code == 422
    assert client.post(f"{path}/correct", json=body, headers=editor).json()["corrected_since_review"] is True
    found = client.get(path, headers=viewer).json()
    assert found["evidence"]["reference"] == "case 71" and found["reviews"][0]["reviewed_by"] == "Ann"
    assert found["corrections"][0]["changes"] == {"reference": ["case 17", "case 71"]}
    assert client.get("/api/v1/evidence/none", headers=viewer).status_code == 404


def test_a_viewer_corrects_nothing(am, evidence):  # noqa: F811
    am.act_as("reader", role="viewer")
    with pytest.raises(PermissionDenied):
        am.correct_evidence(evidence.id, "x", reference="case 71")


def test_a_corrected_period_counts_as_proof_for_the_period_it_became(am):  # noqa: F811
    c = am.create_control("C-1", "Access review", "Each year.", frequency="YEARLY")
    am.add_implementation(c.id, "Everywhere", state="IMPLEMENTED", implemented_on="2024-01-01")
    e = am.register_evidence("Review", "case 1", control_ids=[c.id], period_start="2023-01-01", period_end="2023-12-31")
    am.review_evidence(e.id, "SUPPORTS_CONTROL", "Ann")

    def lacking():
        return {p["period"] for x in am.overview()["missing_periods"] for p in x["periods"]}
    assert "2024" in lacking()
    am.correct_evidence(e.id, "The year was wrong", period_start="2024-01-01", period_end="2024-12-31")
    assert "2024" not in lacking()


def test_the_correction_names_who_is_signed_in(am, evidence):  # noqa: F811
    client = TestClient(create_app(am))
    client.post(f"/api/v1/evidence/{evidence.id}/correct", json={"reason": "Wrong case", "reference": "case 71"},
                headers={"Authorization": f"Bearer {am.create_token('lead', 'editor')}"})
    assert am.evidence_history(evidence.id)["corrections"][0].corrected_by == "token:lead"
