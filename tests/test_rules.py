"""Rules are worked out from what is recorded, and are unknown when that is missing or too old."""

import datetime as dt
import json

import pytest
from coremesh.errors import ConflictError, NotFoundError, PermissionDenied, ValidationError
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli, db, models, rules
from assurancemesh.api import create_app
from assurancemesh.service import AssuranceMesh

TODAY = dt.date.today()
OE = "OPERATING_EFFECTIVENESS"


def ago(n):
    return TODAY - dt.timedelta(days=n)


@pytest.fixture
def later(monkeypatch):
    """Lets time pass."""
    return lambda n: monkeypatch.setattr(rules, "_today", lambda: ago(-n))


def rule(am, kind, key="R-1", days=14, **more):  # noqa: F811
    if kind != "OBJECTIVE_TARGET":
        more.setdefault("control_ids", ["CTL-BACKUP-01"])
    if kind == "FINDINGS_OPEN":
        more = {"severity": "HIGH", "fresh_days": 31, **more}
    return am.create_rule(key, "A rule", kind, "Ida", days, **more)


def answer(am, key="R-1"):  # noqa: F811
    x = am.rule(key)["status"]
    return x["outcome"], [r["code"] for r in x["reasons"]]


def tested(am, control, days_ago=0, result="PASSED", **more):  # noqa: F811
    return am.record_test(control.key, "INSPECTION", result, "Bo", performed_on=ago(days_ago), **more)


def evidence(am, control, start, end, **more):  # noqa: F811
    return am.register_evidence("Scan", "case 1", period_start=ago(start), period_end=ago(end),
                                control_ids=[control.id], **more)


# -- findings ------------------------------------------------------------------------------------------------

def test_no_findings_is_unknown_until_something_shows_that_someone_looked(am, control):  # noqa: F811
    rule(am, "FINDINGS_OPEN")
    assert answer(am) == ("UNKNOWN", ["NEVER_LOOKED"])
    evidence(am, control, 60, 32)
    assert answer(am) == ("UNKNOWN", ["LOOKED_LONG_AGO"])
    evidence(am, control, 40, 31)
    assert answer(am) == ("MET", [])


def test_the_limit_is_the_last_day_that_is_allowed(am, control):  # noqa: F811
    rule(am, "FINDINGS_OPEN")
    tested(am, control)
    f = am.create_finding("F-1", "Old TLS", severity="CRITICAL", control_id=control.id, found_on=ago(14))
    assert answer(am) == ("MET", [])
    am.update_finding(f.id, found_on=ago(15))
    x = am.rule("R-1")["status"]
    assert x["outcome"] == "NOT_MET" and x["reasons"][0]["text"] == "F-1 Old TLS: open for 15 days"
    am.update_finding(f.id, "Not reachable from outside", severity="MEDIUM")
    assert answer(am)[0] == "MET"


def test_a_known_late_finding_counts_also_when_nobody_looked_since(am, control):  # noqa: F811
    rule(am, "FINDINGS_OPEN")
    f = am.create_finding("F-1", "Old TLS", severity="HIGH", control_id=control.id, found_on=ago(200))
    assert answer(am) == ("NOT_MET", ["FINDING_LATE", "NEVER_LOOKED"])
    tested(am, control)
    am.set_finding_state(f.id, "REMEDIATED")                        # said to be remedied, not verified
    assert answer(am) == ("NOT_MET", ["FINDING_LATE"])
    e = evidence(am, control, 5, 0)
    am.set_finding_state(f.id, "VERIFIED", evidence_ids=[e.id])
    assert answer(am) == ("MET", [])


def test_a_finding_that_names_no_control_makes_it_unknown_and_one_on_another_does_not(am, control):  # noqa: F811
    rule(am, "FINDINGS_OPEN")
    tested(am, control)
    other = am.create_control("C-2", "Logs", "Kept.")
    f = am.create_finding("F-1", "Old TLS", severity="HIGH", control_id=other.id, found_on=ago(99))
    assert answer(am) == ("MET", [])
    am.update_finding(f.id, control_id=None)
    assert answer(am) == ("UNKNOWN", ["NO_CONTROL_NAMED"])


def test_an_accepted_risk_is_left_out_until_its_date(am, control, later):  # noqa: F811
    rule(am, "FINDINGS_OPEN", fresh_days=300)
    tested(am, control)
    f = am.create_finding("F-1", "Old TLS", severity="HIGH", control_id=control.id, found_on=ago(99))
    am.set_finding_state(f.id, "RISK_ACCEPTED", acceptance={
        "decided_by": "CISO", "decided_on": str(TODAY), "until": str(ago(-30)), "justification": "Replaced in May"})
    assert answer(am) == ("MET", ["ACCEPTED"])
    later(30)
    assert answer(am) == ("MET", ["ACCEPTED"])
    later(31)
    assert answer(am) == ("NOT_MET", ["FINDING_LATE"])


# -- proof, tests and reports ----------------------------------------------------------------------------------

def test_proof_counts_for_its_period_and_not_when_it_is_insufficient(am, control):  # noqa: F811
    rule(am, "PROOF_AGE", days=90)
    assert answer(am) == ("NOT_MET", ["NO_PROOF"])
    am.register_evidence("No period", "case 0", control_ids=[control.id])
    assert answer(am) == ("NOT_MET", ["NO_PROOF"])
    old = evidence(am, control, 120, 91)
    assert answer(am) == ("NOT_MET", ["PROOF_OLD"])
    new = evidence(am, control, 60, 30)
    assert answer(am) == ("MET", [])
    am.review_evidence(new.id, "INSUFFICIENT", "Bo", "Another system")
    assert answer(am) == ("NOT_MET", ["PROOF_OLD"]) and old.id


def test_evidence_for_days_to_come_grows_old_from_the_day_it_was_registered(am, control, later):  # noqa: F811
    rule(am, "PROOF_AGE", days=30)
    evidence(am, control, 0, -365)
    assert answer(am) == ("MET", [])
    later(40)
    assert answer(am) == ("NOT_MET", ["PROOF_OLD"])


def test_every_control_must_have_it(am, control):  # noqa: F811
    c = am.create_control("C-2", "Logs", "Kept.")
    rule(am, "PROOF_AGE", days=90, control_ids=[control.id, "C-2", "C-2"])
    tested(am, control)
    assert answer(am) == ("NOT_MET", ["NO_PROOF"])
    am.update_control("C-2", "Not needed", state="RETIRED")
    assert answer(am) == ("MET", ["RETIRED"]) and am.rule("R-1")["status"]["control_ids"] == [control.id, c.id]
    am.update_control(control.id, "Not needed", state="RETIRED")
    assert answer(am) == ("UNKNOWN", ["RETIRED", "RETIRED", "NOTHING_ACTIVE"])


def test_a_test_that_failed_counts_however_old_and_a_missing_one_is_unknown(am, control):  # noqa: F811
    rule(am, "TEST_AGE", days=365)
    tested(am, control, result="NOT_PERFORMED")
    am.record_test(control.key, "INSPECTION", "PASSED", "Bo", dimension="DESIGN")      # not of whether it works
    assert answer(am) == ("UNKNOWN", ["NO_TEST"])
    tested(am, control, 900, "FAILED")
    assert answer(am) == ("NOT_MET", ["TEST_FAILED"])
    tested(am, control, 400)
    assert answer(am) == ("UNKNOWN", ["TEST_OLD"])
    tested(am, control, 3, "PASSED_WITH_EXCEPTIONS")
    assert answer(am) == ("MET", ["WITH_EXCEPTIONS"])
    tested(am, control, 3, "FAILED")                                 # on the same day: the failure counts
    assert answer(am) == ("NOT_MET", ["TEST_FAILED"])


def test_a_test_that_passed_in_one_place_does_not_hide_one_that_failed_in_another(am, control):  # noqa: F811
    rule(am, "TEST_AGE", days=365)
    a, b = (am.add_implementation(control.id, name, state="IMPLEMENTED", implemented_on=ago(500)) for name in "AB")
    tested(am, control, 20, "FAILED", implementation_id=a.id)
    tested(am, control, 5, implementation_id=b.id)
    assert answer(am) == ("NOT_MET", ["TEST_FAILED"])
    tested(am, control, 2)                                           # names no place: about both
    assert answer(am) == ("MET", [])


def test_a_place_in_use_without_a_test_is_said_and_one_no_longer_used_does_not_count(am, control):  # noqa: F811
    rule(am, "TEST_AGE", days=90)
    a, b = (am.add_implementation(control.id, x, state="IMPLEMENTED") for x in ("Us", "Fjordby"))
    tested(am, control, implementation_id=a.id)
    assert answer(am) == ("UNKNOWN", ["NO_TEST_THERE"])
    tested(am, control, result="FAILED", implementation_id=b.id)
    assert answer(am) == ("NOT_MET", ["TEST_FAILED"])
    am.update_implementation(b.id, "The agreement ended", state="RETIRED")
    assert answer(am) == ("MET", [])


def test_one_suppliers_report_does_not_hide_anothers(am, control):  # noqa: F811
    rule(am, "REPORT_AGE", days=365)
    for name, opinion, ended in (("Fjordby", "ADVERSE", ago(100)), ("Klippe", "UNQUALIFIED", ago(10))):
        r = am.register_report(f"ISAE {name}", "ISAE_3402", f"dms://{name}", control_ids=[control.id], opinion=opinion,
                               report_type="TYPE_2", period_start=ago(400),
                               period_end=ended, subject={"app": "contractmesh", "type": "supplier", "id": name,
                                                          "label": name})
        am.review_report(r.id, "Read", "Lead")
    assert answer(am) == ("NOT_MET", ["REPORT_ADVERSE"])


def test_a_report_counts_when_it_is_reviewed_and_new_enough(am, control):  # noqa: F811
    rule(am, "REPORT_AGE", days=365)
    r = am.register_report("SOC 2", "SOC_2", "case 3", report_type="TYPE_2",
                           control_ids=[control.id], period_start=ago(500),
                           period_end=ago(200), opinion="QUALIFIED")
    assert answer(am) == ("NOT_MET", ["NO_REPORT"])
    am.review_report(r.id, "Fine", "Bo")
    assert answer(am) == ("MET", ["REPORT_QUALIFIED"])
    am.revise_rule("R-1", "Stricter", days=199)
    assert answer(am) == ("NOT_MET", ["REPORT_OLD", "REPORT_QUALIFIED"])
    bad = am.register_report("ISAE", "ISAE_3402", "case 4", report_type="TYPE_2",
                             control_ids=[control.id], period_start=ago(300),
                             period_end=ago(100), opinion="ADVERSE")
    am.review_report(bad.id, "Bad", "Bo")
    assert answer(am) == ("NOT_MET", ["REPORT_ADVERSE"])


# -- an objective's measurements ---------------------------------------------------------------------------------

def test_a_figure_from_elsewhere_is_compared_with_the_objectives_target(am):  # noqa: F811
    am.create_objective("O-1", "Patching", "Patched in time", "Days the oldest is open", 14, comparison="AT_MOST")
    rule(am, "OBJECTIVE_TARGET", days=7, objective_id="O-1")
    assert answer(am) == ("UNKNOWN", ["NO_MEASUREMENT"])
    am.record_measurement("O-1", 3, "scanner", measured_on=ago(8))
    assert answer(am) == ("UNKNOWN", ["MEASUREMENT_OLD"])
    am.record_measurement("O-1", 14, "scanner")
    assert answer(am) == ("MET", [])
    am.revise_objective("O-1", "Stricter", target=10)
    assert answer(am) == ("UNKNOWN", ["EARLIER_TARGET"])
    am.record_measurement("O-1", 10.5, "scanner")
    assert am.rule("R-1")["status"]["reasons"][0]["text"] == f"O-1 Patching: 10.5 does not reach the target, {TODAY}"
    am.update_objective("O-1", state="RETIRED")
    assert answer(am) == ("UNKNOWN", ["RETIRED", "NOTHING_ACTIVE"])


# -- making and changing them ----------------------------------------------------------------------------------

def test_what_a_rule_needs(am, control):  # noqa: F811
    for problem, more in (("whole number", {"days": 0}), ("whole number", {"days": True}),
                          ("whole number", {"days": 1.5}),
                          ("whole number", {"fresh_days": None}), ("severity", {"severity": None}),
                          ("which controls", {"control_ids": []})):
        with pytest.raises(ValidationError, match=problem):
            rule(am, "FINDINGS_OPEN", **more)
    with pytest.raises(ValidationError, match="which control objective"):
        rule(am, "OBJECTIVE_TARGET")
    with pytest.raises(ValidationError, match="owner"):
        am.create_rule("R", "T", "PROOF_AGE", " ", 5, control_ids=[control.id])
    with pytest.raises(NotFoundError):
        rule(am, "PROOF_AGE", control_ids=["nope"])
    with pytest.raises(ValidationError, match="Unknown"):
        rule(am, "PROOF_AGE", outcome="MET")                         # the answer is never typed
    assert am.rules() == []


def test_new_limits_are_a_version_with_a_reason(am, control):  # noqa: F811
    rule(am, "PROOF_AGE", days=90)
    with pytest.raises(ValidationError, match="why"):
        am.revise_rule("R-1", " ", days=30)
    with pytest.raises(ValidationError, match="Unknown"):
        am.revise_rule("R-1", "x", outcome="MET")
    am.check_rules()
    am.revise_rule("R-1", "The customer asks for it", days=30)
    d = am.rule("R-1")
    assert [(v.number, v.days, v.change_reason) for v in d["versions"]] == [
        (1, 90, None), (2, 30, "The customer asks for it")]
    assert d["versions"][1].control_ids == [control.id] and "30 days" in d["status"]["statement"]
    with pytest.raises(ValidationError, match="retired"):
        am.update_rule("R-1", state="RETIRED")
    am.update_rule("R-1", "Replaced", state="RETIRED")
    assert answer(am) == (None, []) and am.check_rules() == []
    with pytest.raises(ConflictError, match="retired"):
        am.revise_rule("R-1", "x", days=3)


def test_answers_are_kept_once_a_day_and_when_they_change(am, control, later):  # noqa: F811
    rule(am, "PROOF_AGE", days=90)
    am.act_as("ida", "u1", "editor")
    assert [(x["outcome"], x["kept"], x["before"]) for x in am.check_rules()] == [("NOT_MET", True, None)]
    assert [x["kept"] for x in am.check_rules()] == [False]
    tested(am, control)
    assert [(x["kept"], x["before"]) for x in am.check_rules()] == [(True, "NOT_MET")]
    later(1)
    am.check_rules()
    checks = am.rule("R-1")["checks"]
    assert [(c.outcome, c.checked_on, c.checked_by) for c in checks] == [
        ("NOT_MET", TODAY, "ida"), ("MET", TODAY, "ida"), ("MET", ago(-1), "ida")]
    assert checks[0].reasons == [{"code": "NO_PROOF", "what": f"{control.key} {control.title}"}]
    am.act_as("vera", "u2", "viewer")
    with pytest.raises(PermissionDenied):
        am.check_rules()
    assert am.verify_audit()["ok"]


def test_kept_answers_and_versions_are_never_changed(am, control):  # noqa: F811
    rule(am, "PROOF_AGE")
    am.check_rules()
    d = am.rule("R-1")
    for row, field in ((d["checks"][0], "outcome"), (d["versions"][0], "days")):
        with pytest.raises(ConflictError), am.sessions() as s, s.begin():
            setattr(s.merge(row), field, "MET" if field == "outcome" else 1)
            s.flush()


def test_a_rule_changes_no_conclusion(am, control):  # noqa: F811
    before = am.status(control.key)["dimensions"]
    rule(am, "TEST_AGE")
    am.check_rules()
    assert am.status(control.key)["dimensions"] == before
    board = am.overview()
    assert [x["key"] for x in board["rules_unknown"]] == ["R-1"] and board["rules_not_met"] == []


# -- the API, the command line and an earlier database ------------------------------------------------------------

def test_over_the_api(am, control):  # noqa: F811
    c = TestClient(create_app(am, open_without_token=True), base_url="http://127.0.0.1")
    r = c.post("/api/v1/rules", json={"key": "R-1", "title": "Patched", "kind": "FINDINGS_OPEN", "owner": "Ida",
                                      "days": 14, "severity": "CRITICAL", "fresh_days": 31,
                                      "control_ids": [control.key]})
    assert r.status_code == 201, r.text
    assert c.get("/api/v1/rules").json()[0]["outcome"] == "UNKNOWN"
    assert c.post("/api/v1/rule-checks").json()[0]["kept"] is True
    assert c.post("/api/v1/rules/R-1/versions", json={"reason": "Stricter", "days": 7}).status_code == 201
    assert c.patch("/api/v1/rules/R-1", json={"state": "RETIRED"}).status_code == 422
    over = {"X-Change-Reason": "Over"}
    assert c.patch("/api/v1/rules/R-1", json={"state": "RETIRED"}, headers=over).status_code == 200
    d = c.get("/api/v1/rules/R-1").json()
    assert [v["days"] for v in d["versions"]] == [14, 7] and len(d["checks"]) == 1 and d["status"]["outcome"] is None


def test_on_the_command_line(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    monkeypatch.setenv("ASSURANCEMESH_DB", url)
    mesh = AssuranceMesh(db.open_database(url), actor="ida")
    mesh.create_control("CTL-BACKUP-01", "Backup", "Daily.")
    rule(mesh, "PROOF_AGE")
    assert cli.main(["rule", "list"]) == 0 and mesh.rule("R-1")["checks"] == []
    out = capsys.readouterr().out
    assert "NOT_MET" in out and "CTL-BACKUP-01 Backup: no proof with a period" in out
    assert cli.main(["rule", "check"]) == 0 and len(mesh.rule("R-1")["checks"]) == 1
    capsys.readouterr()
    assert cli.main(["rule", "status", "R-1"]) == 0
    assert json.loads(capsys.readouterr().out)["status"]["outcome"] == "NOT_MET"


def test_a_database_from_before_gets_the_tables(tmp_path):
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    db.open_database(url).kw["bind"].dispose()
    engine = create_engine(url)
    with engine.begin() as c:
        for table in ("rule_checks", "rule_versions", "rules"):
            c.execute(text(f"DROP TABLE {table}"))
    engine.dispose()
    mesh = AssuranceMesh(db.open_database(url))
    mesh.create_control("CTL-BACKUP-01", "Backup", "Daily.")
    rule(mesh, "PROOF_AGE")
    assert mesh.count(models.Rule) == 1 and len(mesh.check_rules()) == 1
