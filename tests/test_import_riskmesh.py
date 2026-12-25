"""Moving controls, tests, findings and reports from RiskMesh: same ids, no made-up conclusions."""

from pathlib import Path

import pytest
from test_assurance import am  # noqa: F401  (the fixture)

from assurancemesh import import_riskmesh, models

EXPORT = Path(__file__).parent / "data" / "riskmesh_export.json"


def test_a_dry_run_writes_nothing_and_says_what_stays_in_riskmesh(am):  # noqa: F811
    data = import_riskmesh.read_export(str(EXPORT))
    p = import_riskmesh.plan(am, data)
    assert [x["kind"] for x in p["create"]].count("Control") == len(data["controls"])
    assert am.count(models.Control) == 0
    assert any("frequency_reduction" in x["stays_in_riskmesh"] or "impact_reduction" in x["stays_in_riskmesh"]
               for x in p["not_moved"])


def test_the_import_keeps_ids_and_makes_no_assessment(am):  # noqa: F811
    data = import_riskmesh.read_export(str(EXPORT))
    result = import_riskmesh.apply(am, data)
    assert {c.id: c.kind for c in am.controls()} == {c["id"]: c["control_type"] for c in data["controls"]}
    assert {c.kind for c in am.controls()} == set(models.CONTROL_KINDS)
    for c in am.controls():
        dims = am.status(c.id)["dimensions"]
        assert {v["conclusion"] for v in dims.values()} == {"NOT_ASSESSED"}
    done = [e for e in data["control_events"] if e["status"] != "IN_PROGRESS"]
    with am.read() as s:
        assert {t.id for t in s.query(models.ControlTest)} == {e["id"] for e in done}
        assert {f.id for f in s.query(models.Finding)} == {f["id"] for f in data["findings"]}
        report = s.query(models.AssuranceReport).one()
    assert report.kind == "ISAE_3402" and report.report_type == "TYPE_2" and report.opinion == "QUALIFIED"
    assert report.subject["app"] == "contractmesh" and report.subject["id"] == data["suppliers"][0]["id"]
    assert report.exceptions == [{"control": "Backups are restored quarterly", "text": "1 restore not documented"}]
    assert report.carve_outs == "Example Datacentre ApS" and report.reviewed_by is None
    iso = [c for c in am.controls() if c.framework_refs]
    assert iso and all(r["version"] == "2022" for c in iso for r in c.framework_refs)
    again = import_riskmesh.apply(am, data)
    assert again["created"] == 0 and again["already_here"] == result["created"]
    assert am.verify_audit()["ok"]


FULL = {"tester": "Test Person", "method": "reperformance", "dimension": "DESIGN", "sample_size": 25, "exceptions": 2}
MARK = "recorded in RiskMesh"


@pytest.mark.parametrize("event, stored, stays", [
    (FULL, ("Test Person", "REPERFORMANCE", "DESIGN", 25, 2), None),
    # one part that cannot be read back as it was: what is known is stored, under the mark
    ({**FULL, "method": "Re-performance"}, (MARK, "REPERFORMANCE", "DESIGN", 25, 2), "tester, method"),
    ({**FULL, "method": "walkthrough"}, (MARK, "REPERFORMANCE", "DESIGN", 25, 2), "tester, method"),
    ({**FULL, "method": "inspection"}, (MARK, "REPERFORMANCE", "DESIGN", 25, 2), "tester, method"),   # a REVIEW there
    ({**FULL, "evidence": "Binder 4"}, (MARK, "REPERFORMANCE", "DESIGN", 25, 2), "tester, evidence"),
    ({**FULL, "dimension": None}, (MARK, "REPERFORMANCE", "OPERATING_EFFECTIVENESS", 25, 2), "tester"),
    ({**FULL, "exceptions": None}, (MARK, "REPERFORMANCE", "DESIGN", None, 0), "tester, sample_size"),
    ({**FULL, "status": "PASSED"}, (MARK, "REPERFORMANCE", "DESIGN", None, 0), "tester, sample_size, exceptions"),
    ({"tester": "Test Person"}, (MARK, "REPERFORMANCE", "OPERATING_EFFECTIVENESS", None, 0), "tester"),
    ({}, (MARK, "REPERFORMANCE", "OPERATING_EFFECTIVENESS", None, 0), None),
])
def test_how_a_test_was_done_is_moved_whole_or_marked(am, event, stored, stays):  # noqa: F811
    data = {"controls": [{"id": "c-1", "name": "Backup"}], "control_events": [
        {"id": "t-1", "control_id": "c-1", "event_type": "TEST", "status": "PARTIAL", "date": "2026-03-31", **event}]}
    notes = import_riskmesh.apply(am, data)["notes"]
    with am.read() as s:
        t = s.query(models.ControlTest).one()
        assert (t.performed_by, t.method, t.dimension, t.sample_size, t.exceptions) == stored
    said = [n for n in notes if "not moved" in n]
    assert said == ([f"Backup, test of 2026-03-31: {stays} not moved, see RiskMesh."] if stays else [])
    assert import_riskmesh.apply(am, data)["notes"] == []       # already here: nothing left to say


def test_references_to_every_framework_are_moved_or_named(am):  # noqa: F811
    refs = ["A.8.13", "A.12.6.1", "CIS 11.2", "GDPR Art. 32", "NIS2 Art. 21.2(d)", "PR.AA-01", "Access policy 4.2",
            "GOV-01"]
    data = {"version": 1, "controls": [{"id": "c-1", "name": "Backup", "iso_refs": refs}]}
    notes = import_riskmesh.apply(am, data)["notes"]
    assert [(r["framework"], r["version"], r["ref"]) for r in am.controls()[0].framework_refs] == [
        ("ISO/IEC 27001", "2022", "A.8.13"), ("ISO/IEC 27001", "2013", "A.12.6.1"),
        ("CIS Controls", "not stated", "11.2"), ("GDPR", "2016/679", "Art. 32"),
        ("NIS2", "2022/2555", "Art. 21.2(d)"), ("NIST CSF", "not stated", "PR.AA-01"),
        ("Access policy", "not stated", "4.2")]
    assert len(notes) == 2 and "'GOV-01'" in notes[0] and "Backup" in notes[0]
    assert "Access policy, CIS Controls, NIST CSF" in notes[1]
