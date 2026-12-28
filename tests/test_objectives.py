"""Control objectives: the target, what was measured against it, and that only a person concludes that it is met."""

import datetime as dt

import pytest
from coremesh.errors import ConflictError, NotFoundError, ValidationError
from fastapi.testclient import TestClient
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli, models
from assurancemesh.api import create_app

DORA = {"framework": "DORA", "version": "2022/2554", "ref": "Art. 12"}
OE = "OPERATING_EFFECTIVENESS"


@pytest.fixture
def objective(am, control):  # noqa: F811
    return am.create_objective("OBJ-BACKUP", "Data can be restored", "Customer data can be restored after a failure.",
                               "Share of restore tests without errors in the quarter", 98, unit="%", owner="Ops lead",
                               provisions=[DORA], control_ids=[control.key])


def conclude(am, control, conclusion):  # noqa: F811
    am.assess(control.key, "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead")
    test = am.record_test(control.key, "INSPECTION", "PASSED", "Auditor")
    am.assess(control.key, OE, conclusion, "Tested.", "Lead", test_ids=[test.id])


def test_neither_a_measurement_nor_an_effective_control_makes_it_met(am, control, objective):  # noqa: F811
    conclude(am, control, "EFFECTIVE")
    m = am.record_measurement(objective.key, 100, "Ops", period_start="2026-07-01", period_end="2026-09-30")
    x = am.objective_status(objective.key)
    assert x["conclusion"] == "NOT_ASSESSED" and x["last_measurement"]["reaches_target"] is True
    assert x["controls"][0]["dimensions"][OE] == "EFFECTIVE" and x["provisions"] == [DORA]
    with pytest.raises(ValidationError, match="rests on measurements"):
        am.assess_objective(objective.key, "MET", "Fine.", "Lead")
    am.assess_objective(objective.key, "MET", "Every restore worked.", "Lead", measurement_ids=[m.id])
    assert am.objective_status(objective.key)["conclusion"] == "MET"


def test_a_measurement_off_the_target_changes_no_conclusion_but_is_shown(am, objective):  # noqa: F811
    m = am.record_measurement(objective.key, 99, "Ops", period_end="2026-06-30")
    am.assess_objective(objective.key, "MET", "Fine.", "Lead", measurement_ids=[m.id])
    am.record_measurement(objective.key, 90, "Ops", period_end="2026-09-30")
    x = am.objective_status(objective.key)
    assert (x["conclusion"], x["missed_since"], x["last_measurement"]["value"]) == ("MET", 1, 90)
    assert [o["key"] for o in am.overview()["objectives_missed_since"]] == ["OBJ-BACKUP"]
    low = am.record_measurement(objective.key, 91, "Ops")
    am.assess_objective(objective.key, "NOT_MET", "Too many errors.", "Lead", measurement_ids=[low.id])
    assert am.objective_status(objective.key)["missed_since"] == 0
    assert am.overview()["objectives_not_met"] and not am.overview()["objectives_missed_since"]


@pytest.mark.parametrize("comparison, value, reached", [
    ("AT_LEAST", 98, True), ("AT_LEAST", 97.9, False), ("AT_MOST", 98, True), ("AT_MOST", 98.1, False)])
def test_at_least_and_at_most(am, comparison, value, reached):  # noqa: F811
    am.create_objective("O", "T", "S", "M", 98, comparison=comparison)
    am.record_measurement("O", value, "Ops")
    assert am.objective_status("O")["last_measurement"]["reaches_target"] is reached


def test_the_newest_measurement_is_the_one_about_the_latest_period(am, objective):  # noqa: F811
    am.record_measurement(objective.key, 99, "Ops", period_end="2026-09-30")
    am.record_measurement(objective.key, 80, "Ops", period_end="2026-03-31")       # recorded late
    assert am.objective_status(objective.key)["last_measurement"]["value"] == 99


def test_a_new_target_keeps_what_was_on_the_earlier_one(am, objective):  # noqa: F811
    m = am.record_measurement(objective.key, 98.5, "Ops")
    am.assess_objective(objective.key, "MET", "Fine.", "Lead", measurement_ids=[m.id])
    with pytest.raises(ValidationError, match="why"):
        am.revise_objective(objective.key, " ", target=99.5)
    v = am.revise_objective(objective.key, "The customer asked for more.", target=99.5)
    assert (v.number, v.unit, v.measure) == (2, "%", "Share of restore tests without errors in the quarter")
    d = am.objective(objective.key)
    assert d["reaches_target"][m.id] is True and d["status"]["on_current_version"] is False
    assert d["status"]["last_measurement"]["on_current_version"] is False
    assert am.overview()["objectives_on_an_older_version"]


def test_a_control_that_does_not_work_is_shown_beside_a_met_objective(am, control, objective):  # noqa: F811
    m = am.record_measurement(objective.key, 99, "Ops")
    am.assess_objective(objective.key, "MET", "Fine.", "Lead", measurement_ids=[m.id], review_by="2020-01-01")
    before = am.objective_status(objective.key)["changed_at"]
    conclude(am, control, "INEFFECTIVE")
    seen = am.overview()
    assert seen["objectives_control_fails"] and seen["objectives_overdue"] and seen["by_objective"] == {"MET": 1}
    assert am.objective_status(objective.key)["changed_at"] > before


def test_one_control_can_serve_several_and_one_objective_several_controls(am, control, objective):  # noqa: F811
    am.create_control("CTL-2", "Restore test", "Restores are tested.")
    am.update_objective(objective.key, control_ids=["CTL-2", control.id, "CTL-2"])
    other = am.create_objective("OBJ-2", "Second", "S", "M", 1, control_ids=[control.key])
    assert [c["key"] for c in am.objective_status(objective.key)["controls"]] == ["CTL-2", control.key]
    assert [o.id for o in am.control(control.key)["objectives"]] == [other.id, objective.id]
    am.update_control("CTL-2", "Not needed", state="RETIRED")
    am.update_objective(objective.key, control_ids=["CTL-2"])
    assert [x["key"] for x in am.overview()["objectives_without_control"]] == ["OBJ-BACKUP"]
    am.update_objective(objective.key, state="RETIRED")
    assert am.overview()["objectives"] == 1


def test_what_is_refused(am, control, objective):  # noqa: F811
    for target in ("98", True, float("nan"), None):
        with pytest.raises(ValidationError, match="must be a number"):
            am.create_objective("X", "T", "S", "M", target)
    with pytest.raises(ValidationError, match="what is measured"):
        am.create_objective("X", "T", "S", " ", 1)
    with pytest.raises(ConflictError):
        am.create_objective("OBJ-BACKUP", "T", "S", "M", 1)
    with pytest.raises(NotFoundError):
        am.create_objective("X", "T", "S", "M", 1, control_ids=["none"])
    with pytest.raises(ValidationError, match="its version"):
        am.update_objective(objective.key, provisions=[{"framework": "DORA", "ref": "Art. 12"}])
    with pytest.raises(ValidationError, match="Unknown fields"):
        am.revise_objective(objective.key, "Why", title="No")
    with pytest.raises(ValidationError, match="ends before"):
        am.record_measurement(objective.key, 1, "Ops", period_start="2026-02-01", period_end="2026-01-01")
    am.create_objective("OBJ-2", "T", "S", "M", 1)
    m = am.record_measurement("OBJ-2", 1, "Ops")
    with pytest.raises(ValidationError, match="another objective"):
        am.assess_objective(objective.key, "MET", "Fine.", "Lead", measurement_ids=[m.id])
    assert len(am.objectives()) == 2                                      # nothing half made was stored


def test_measurements_and_conclusions_are_never_changed(am, objective):  # noqa: F811
    m = am.record_measurement(objective.key, 1, "Ops")
    with pytest.raises(Exception, match=r"(?i)chang|history|never"), am.write() as s:
        s.get(models.Measurement, m.id).value = 100
    assert am.objective(objective.key)["measurements"][0].value == 1
    assert "Measurement" in {e["entity_type"] for e in am.audit_log(limit=100)}


def test_the_api_and_the_command_line(am, control, objective, capsys, monkeypatch):  # noqa: F811
    client = TestClient(create_app(am, open_without_token=True), base_url="http://127.0.0.1")
    made = client.post("/api/v1/objectives", json={
        "key": "OBJ-PATCH", "title": "Patched in time", "statement": "Critical flaws are closed in time.",
        "measure": "Days to patch", "target": 14, "comparison": "AT_MOST", "unit": "days",
        "control_ids": [control.key]})
    assert made.status_code == 201
    base = "/api/v1/objectives/OBJ-PATCH"
    m = client.post(f"{base}/measurements", json={"value": 12, "measured_by": "Ops"}).json()
    assert client.post(f"{base}/assessments", json={"conclusion": "MET", "rationale": "In time.", "assessed_by": "Lead",
                                                    "measurement_ids": [m["id"]]}).status_code == 201
    assert client.post(f"{base}/versions", json={"reason": "Stricter", "target": 7}).json()["number"] == 2
    assert client.patch(base, json={"owner": "CISO"}).json()["owner"] == "CISO"
    status = client.get("/api/v1/objectives/status").json()
    assert [x["key"] for x in status] == ["OBJ-BACKUP", "OBJ-PATCH"]
    assert status[1]["last_measurement"]["reaches_target"] is True and status[1]["target"] == 7
    assert client.get(f"{base}/status").json()["owner"] == "CISO"
    assert len(client.get(base).json()["versions"]) == 2
    assert [x["key"] for x in client.get("/api/v1/objectives?framework=DORA").json()] == ["OBJ-BACKUP"]
    monkeypatch.setenv("ASSURANCEMESH_DB", str(am.sessions.kw["bind"].url.render_as_string(hide_password=False)))
    assert cli.main(["objective", "list", "--search", "patch"]) == 0
    line = capsys.readouterr().out
    assert "OBJ-PATCH" in line and "<= 7" in line and "OBJ-BACKUP" not in line
    assert cli.main(["objective", "status", "OBJ-BACKUP"]) == 0
    assert '"NOT_ASSESSED"' in capsys.readouterr().out


def test_a_review_date_that_is_today_is_not_overdue(am, objective):  # noqa: F811
    am.assess_objective(objective.key, "NOT_MET", "No.", "Lead", review_by=dt.date.today())
    assert am.objective_status(objective.key)["overdue_review"] is False
