"""The tasks of a finding: done and approved apart, by two people, and an approval of one version only."""

import datetime as dt

import pytest
from coremesh.errors import ConflictError, ValidationError
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli, db, models
from assurancemesh.api import create_app
from assurancemesh.service import AssuranceMesh

TODAY = dt.date.today()


@pytest.fixture
def finding(am, control):  # noqa: F811
    return am.create_finding("F-1", "Not restored", control_id=control.id)


@pytest.fixture
def task(am, finding):  # noqa: F811
    return am.create_task(finding.id, "Test the restore", owner="Ida", due="2020-01-01")


def one(am):  # noqa: F811
    return am.tasks()[0]["task"]


def test_the_tasks_are_numbered_steps_of_their_finding(am, finding, task):  # noqa: F811
    am.create_task(finding.id, "Write it down")
    other = am.create_finding("F-2", "Other")
    am.create_task(other.id, "Something")
    assert [x["key"] for x in am.tasks()] == ["F-1/1", "F-1/2", "F-2/1"]
    assert [x["key"] for x in am.tasks("F-2")] == ["F-2/1"] and [x["key"] for x in am.tasks(owner=" ida ")] == ["F-1/1"]
    with pytest.raises(ValidationError, match="Say what is to be done"):
        am.create_task(finding.id, " ")


def test_nobody_approves_their_own_work(am, task):  # noqa: F811
    with pytest.raises(ConflictError, match="Only a task that is done"):
        am.decide_task(task.id, 1, "APPROVED", "Bo")
    t = am.report_task(task.id, "Ida Holm", "Restored in 3 hours")
    for name in ("Ida Holm", " ida  HOLM "):
        with pytest.raises(ValidationError, match="own work"):
            am.decide_task(t.id, t.version, "APPROVED", name)
    assert am.decide_task(t.id, t.version, "APPROVED", "Bo").state == "APPROVED"


def test_with_a_login_the_account_counts_and_not_only_the_name(am, task):  # noqa: F811
    am.act_as("ida", "u1", "editor")
    t = am.report_task(task.id, "Ida", "Restored")
    with pytest.raises(ValidationError, match="own work"):
        am.decide_task(t.id, t.version, "APPROVED", "Bo")               # another name, the same account
    am.act_as("bo", "u2", "editor")
    with pytest.raises(ValidationError, match="own work"):
        am.decide_task(t.id, t.version, "APPROVED", "Ida")
    assert am.decide_task(t.id, t.version, "APPROVED", "Bo").state == "APPROVED"


def test_an_approval_is_of_the_version_that_was_read(am, task):  # noqa: F811
    t = am.report_task(task.id, "Ida", "Restored")
    seen = t.version
    e = am.register_evidence("Log", "Case 7")
    assert am.update_task(t.id, evidence_ids=[e.id]).version == seen + 1
    with pytest.raises(ConflictError, match=f"now version {seen + 1}"):
        am.decide_task(t.id, seen, "APPROVED", "Bo")
    am.decide_task(t.id, seen + 1, "APPROVED", "Bo")
    d, = am.tasks()[0]["decisions"]
    assert (d.version, d.what, d.outcome, d.evidence_ids, d.done_by, d.decided_by, d.decided_on) == (
        seen + 1, "Test the restore", "Restored", [e.id], "Ida", "Bo", TODAY)


def test_a_change_after_the_approval_needs_a_new_one(am, task):  # noqa: F811
    t = am.report_task(task.id, "Ida", "Restored")
    am.decide_task(t.id, t.version, "APPROVED", "Bo")
    assert am.update_task(t.id, owner="Eva").state == "APPROVED"          # who and when is not what was approved
    e = am.register_evidence("Log", "Case 7")
    changed = am.update_task(t.id, evidence_ids=[e.id])
    assert (changed.state, changed.done_by) == ("DONE", "Ida")
    am.decide_task(t.id, changed.version, "APPROVED", "Bo")
    with pytest.raises(ValidationError, match="why a task that was done"):
        am.update_task(t.id, what="Test every restore")
    changed = am.update_task(t.id, "One is not enough", what="Test every restore")
    assert (changed.state, changed.done_by, changed.version) == ("IN_PROGRESS", None, 4)
    assert [d.what for d in am.tasks()[0]["decisions"]] == ["Test the restore"] * 2


def test_a_decision_is_kept_as_it_was(am, task):  # noqa: F811
    t = am.report_task(task.id, "Ida", "Restored")
    with pytest.raises(ValidationError, match="why it is sent back"):
        am.decide_task(t.id, t.version, "SENT_BACK", "Bo")
    t = am.decide_task(t.id, t.version, "SENT_BACK", "Ida", "I was too quick")    # sending one's own back is fine
    assert (t.state, t.done_by) == ("IN_PROGRESS", None)
    for change in (lambda s, d: setattr(d, "decision", "APPROVED"), lambda s, d: s.delete(d)):
        with pytest.raises(Exception, match=r"(?i)never|not (be )?(changed|deleted)|history"), am.write() as s:
            change(s, s.query(models.TaskDecision).one())
    assert am.tasks()[0]["decisions"][0].decision == "SENT_BACK" and am.verify_audit()["ok"]


def test_a_task_is_cancelled_and_reopened_with_a_reason(am, task):  # noqa: F811
    with pytest.raises(ValidationError, match="why the task is cancelled"):
        am.set_task_state(task.id, "CANCELLED")
    assert am.set_task_state(task.id, "CANCELLED", "The system is closed").outcome == "The system is closed"
    with pytest.raises(ConflictError, match="cancelled"):
        am.update_task(task.id, owner="Bo")
    with pytest.raises(ConflictError, match="already done or cancelled"):
        am.report_task(task.id, "Ida", "Restored")
    with pytest.raises(ValidationError, match="reopened"):
        am.set_task_state(task.id, "OPEN")
    assert am.set_task_state(task.id, "OPEN", "It is not").outcome is None
    with pytest.raises(ValidationError, match="The state"):
        am.set_task_state(task.id, "APPROVED", "Because")


def test_a_deadline_is_moved_with_a_reason(am, task):  # noqa: F811
    with pytest.raises(ValidationError, match="why the deadline"):
        am.update_task(task.id, due="2030-01-01")
    assert am.update_task(task.id, "Waits for storage", due="2030-01-01").version == 1


def test_tasks_change_nothing_else_and_hold_a_finding_open(am, control, finding, task):  # noqa: F811
    before = am.status(control.id)["dimensions"]
    e = am.register_evidence("Log", "Case 7")
    with pytest.raises(ValidationError, match="neither approved nor cancelled: 1"):
        am.set_finding_state(finding.id, "CLOSED", evidence_ids=[e.id])
    t = am.report_task(task.id, "Ida", "Restored")
    am.decide_task(t.id, t.version, "APPROVED", "Bo")
    assert am.findings()[0].state == "OPEN" and am.status(control.id)["dimensions"] == before
    am.set_finding_state(finding.id, "CLOSED", evidence_ids=[e.id])
    with pytest.raises(ConflictError, match="verified or closed"):
        am.create_task(finding.id, "More")
    with pytest.raises(ConflictError, match="verified or closed"):
        am.update_task(t.id, "Why not", what="Other")


def test_what_to_be_reminded_of(am, finding, task):  # noqa: F811
    soon = am.create_task(finding.id, "Soon", owner="Bo", due=TODAY + dt.timedelta(days=5))
    am.create_task(finding.id, "Later", due=TODAY + dt.timedelta(days=50))
    done = am.create_task(finding.id, "Done", due="2020-01-01")
    am.report_task(done.id, "Ida", "Done")
    am.update_finding(finding.id, due=TODAY + dt.timedelta(days=5))
    assert [(x["key"], x["overdue"], x["soon"]) for x in am.tasks(within_days=14)] == [
        ("F-1/1", True, False), ("F-1/2", False, True), ("F-1/4", False, False)]
    o = am.overview(14)
    assert [[x["id"] for x in o[k]] for k in ("tasks_overdue", "tasks_soon", "tasks_to_approve", "findings_soon")] == [
        [task.id], [soon.id], [done.id], [finding.id]]


def test_the_command_lists_them_with_their_dates(monkeypatch, tmp_path, capsys):
    file = tmp_path / "a.db"
    monkeypatch.setenv("ASSURANCEMESH_DB", str(file))
    service = AssuranceMesh(db.open_database(f"sqlite:///{file.as_posix()}"), actor="Ida")
    f = service.create_finding("F-1", "Not restored", due="2020-01-02")
    service.create_task(f.id, "Test the restore", owner="Ida", due="2020-01-01")
    service.create_task(f.id, "Write it down", owner="Bo")
    assert cli.main(["task", "list", "--days", "14"]) == 0
    out = capsys.readouterr().out
    assert "F-1/1" in out and "2020-01-01" in out and "LATE" in out and "F-1/2" not in out
    assert cli.main(["finding", "list"]) == 0 and "2020-01-02" in capsys.readouterr().out


def test_over_the_api(am, finding):  # noqa: F811
    api = TestClient(create_app(am, open_without_token=True), "http://localhost")
    t = api.post(f"/api/v1/findings/{finding.id}/tasks", json={"what": "Test it", "due": "2020-01-01"}).json()
    where = f"/api/v1/tasks/{t['id']}"
    assert api.patch(where, json={"owner": "Ida"}).json()["owner"] == "Ida"
    assert api.post(f"{where}/state", json={"state": "IN_PROGRESS"}).json()["state"] == "IN_PROGRESS"
    t = api.post(f"{where}/done", json={"done_by": "Ida", "outcome": "Tested"}).json()
    assert api.post(f"{where}/decisions", json={"decision": "APPROVED", "decided_by": "Bo"}).status_code == 422
    body = {"version": t["version"], "decision": "APPROVED", "decided_by": "Ida"}
    assert api.post(f"{where}/decisions", json=body).status_code == 422
    assert api.post(f"{where}/decisions", json={**body, "decided_by": "Bo"}).json()["state"] == "APPROVED"
    row, = api.get("/api/v1/tasks", params={"finding": "F-1"}).json()
    assert row["key"] == "F-1/1" and row["decisions"][0]["decided_by"] == "Bo"
    assert api.get("/api/v1/tasks", params={"within_days": 14}).json() == []


def test_an_older_database_gets_the_tables(tmp_path):
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    f = AssuranceMesh(db.open_database(url), actor="t").create_finding("F-1", "Old")
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(text("DROP TABLE finding_task_decisions"))
        c.execute(text("DROP TABLE finding_tasks"))
    engine.dispose()
    service = AssuranceMesh(db.open_database(url), actor="t")
    assert service.tasks() == [] and service.create_task(f.id, "New").number == 1
