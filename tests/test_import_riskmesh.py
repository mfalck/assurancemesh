"""Moving controls, tests, findings and reports from RiskMesh: same ids, no made-up conclusions."""

from pathlib import Path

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
    assert {c.id for c in am.controls()} == {c["id"] for c in data["controls"]}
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
