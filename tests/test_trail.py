"""What a conclusion rests on, and that what is changed or dated back can be seen."""

import datetime as dt

import pytest
from coremesh.errors import ValidationError
from fastapi.testclient import TestClient
from test_assurance import am, control  # noqa: F401
from test_rules import ago, answer, rule

from assurancemesh import cli
from assurancemesh.api import create_app

OE = "OPERATING_EFFECTIVENESS"


@pytest.fixture
def ready(am, control):  # noqa: F811
    am.assess(control.id, "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead")
    return control


def checked(am, c, result="PASSED", **more):  # noqa: F811
    return am.record_test(c.id, "INSPECTION", result, "Lead", **more)


def works(am, c, conclusion="EFFECTIVE", **more):  # noqa: F811
    am.assess(c.id, OE, conclusion, "Read.", "Lead", **more)
    return am.status(c.id)["dimensions"][OE]["weak_basis"]


PERIOD = {"period_start": ago(60), "period_end": ago(1)}


# -- the basis ---------------------------------------------------------------------------------------------------

def test_what_does_not_show_that_it_works_is_refused(am, ready):  # noqa: F811
    a, b = (am.add_implementation(ready.id, x, state="IMPLEMENTED") for x in ("Us", "Fjordby"))
    for t, why in ((checked(am, ready, "NOT_PERFORMED"), "not performed"),
                   (checked(am, ready, dimension="DESIGN"), "design or the implementation"),
                   (checked(am, ready, implementation_id=b.id), "another place")):
        with pytest.raises(ValidationError, match=why):
            works(am, ready, test_ids=[t.id], implementation_id=a.id)
    with pytest.raises(ValidationError):
        works(am, ready, test_ids=[checked(am, ready).id], period_start=ago(1), period_end=ago(9))
    am.assess(ready.id, OE, "INSUFFICIENT_EVIDENCE", "Not performed.", "Lead",
              test_ids=[checked(am, ready, "NOT_PERFORMED").id])                  # that is a reason to say so


def test_a_basis_that_may_not_carry_it_is_said_and_the_conclusion_stays(am, ready):  # noqa: F811
    assert works(am, ready, test_ids=[checked(am, ready, **PERIOD).id]) == []
    assert am.overview()["weak_basis"] == []
    assert works(am, ready, test_ids=[checked(am, ready).id]) == ["NO_PERIOD"]
    failed = checked(am, ready, "FAILED", **PERIOD)
    assert works(am, ready, test_ids=[failed.id]) == ["FAILED_TEST"]
    assert works(am, ready, "PARTIALLY_EFFECTIVE", test_ids=[failed.id]) == []
    e = am.register_evidence("Log", "Case 1", control_ids=[ready.id], **PERIOD)
    assert works(am, ready, evidence_ids=[e.id]) == ["EVIDENCE_NOT_REVIEWED"]
    assert am.status(ready.id)["dimensions"][OE]["conclusion"] == "EFFECTIVE"
    assert [x["key"] for x in am.overview()["weak_basis"]] == [ready.key]
    am.review_evidence(e.id, "SUPPORTS_CONTROL", "Lead")
    assert am.status(ready.id)["dimensions"][OE]["weak_basis"] == []              # it follows what is known now


def test_the_period_it_is_about_must_be_covered(am, ready):  # noqa: F811
    t = checked(am, ready, period_start=ago(60), period_end=ago(30))
    assert works(am, ready, test_ids=[t.id], **PERIOD) == ["PERIOD_NOT_COVERED"]
    assert works(am, ready, test_ids=[t.id], period_start=ago(60), period_end=ago(30)) == []


# -- what makes it look better ------------------------------------------------------------------------------------

def test_how_often_it_runs_is_changed_with_a_reason_and_shown(am, control):  # noqa: F811
    am.update_control(control.id, frequency="MONTHLY")                            # said for the first time
    for change in ({"frequency": "YEARLY"}, {"frequency": None}, {"state": "RETIRED"}):
        with pytest.raises(ValidationError, match="Say why"):
            am.update_control(control.id, " ", **change)
    am.update_control(control.id, owner="Another")
    am.update_control(control.id, "Agreed with the customer", frequency="YEARLY")
    changes = am.control(control.id)["control_changes"]
    assert changes == am.control_changes(control.key)
    assert (changes[-1]["changes"], changes[-1]["reason"]) == (
        {"frequency": ["MONTHLY", "YEARLY"]}, "Agreed with the customer")


def test_a_finding_is_made_less_severe_or_later_with_a_reason_and_shown(am):  # noqa: F811
    f = am.create_finding("F-1", "Old TLS", severity="HIGH", found_on=ago(20))
    for change in ({"severity": "LOW"}, {"found_on": ago(3)}):
        with pytest.raises(ValidationError, match="Say why"):
            am.update_finding(f.id, **change)
    am.update_finding(f.id, severity="CRITICAL", found_on=ago(30))                # worse needs none
    am.update_finding(f.id, "Only inside", severity="LOW")
    last = am.finding_changes(f.id)[-1]
    assert (last["changes"], last["reason"]) == ({"severity": ["CRITICAL", "LOW"]}, "Only inside")


def test_evidence_found_insufficient_closes_nothing(am):  # noqa: F811
    f = am.create_finding("F-1", "Old TLS", severity="HIGH")
    e = am.register_evidence("Screenshot", "Case 1")
    am.review_evidence(e.id, "INSUFFICIENT", "Lead", limitations="Undated")
    with pytest.raises(ValidationError, match="insufficient"):
        am.set_finding_state(f.id, "CLOSED", None, [e.id])


def test_the_api_takes_the_reason_from_its_header(am, control):  # noqa: F811
    api = TestClient(create_app(am, open_without_token=True), "http://localhost")
    url = f"/api/v1/controls/{control.key}"
    assert api.patch(url, json={"state": "RETIRED"}).status_code == 422
    assert api.patch(url, json={"state": "RETIRED"}, headers={"X-Change-Reason": "Replaced"}).status_code == 200
    assert api.get(url).json()["control_changes"][-1]["reason"] == "Replaced"


# -- dated back ----------------------------------------------------------------------------------------------------

def test_a_conclusion_says_when_it_was_recorded(am, control):  # noqa: F811
    am.assess(control.id, "DESIGN", "EFFECTIVE", "Fine.", "Lead", assessed_on=ago(200))
    d = am.status(control.id)["dimensions"]["DESIGN"]
    assert (d["assessed_on"], d["recorded_on"]) == (ago(200), dt.date.today())


def test_the_command_line_shows_who_recorded_what(am, control, tmp_path, capsys, monkeypatch):  # noqa: F811
    am.update_control(control.id, "Replaced", state="RETIRED")
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "am.db"))
    base = ["audit-log"]
    assert cli.main([*base, "--type", "Control"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and "tester" in lines[1] and lines[1].endswith("why: Replaced") and "state" in lines[1]
    assert cli.main([*base, "--until", "2020-01-01"]) == 0 and capsys.readouterr().out == ""


# -- each place in the rules ----------------------------------------------------------------------------------------

def test_an_old_test_of_them_all_is_said_for_the_place_without_a_newer_one(am, control):  # noqa: F811
    rule(am, "TEST_AGE", days=90)
    a, _ = (am.add_implementation(control.id, x, state="IMPLEMENTED") for x in ("Us", "Fjordby"))
    checked(am, control, performed_on=ago(400))
    checked(am, control, implementation_id=a.id)
    assert answer(am) == ("UNKNOWN", ["TEST_OLD"])


def test_proof_from_one_place_does_not_hide_that_another_has_none(am, control):  # noqa: F811
    rule(am, "PROOF_AGE", days=90)
    a, _ = (am.add_implementation(control.id, x, state="IMPLEMENTED") for x in ("Us", "Fjordby"))
    assert answer(am)[1] == ["NO_PROOF"]                                          # the same everywhere: once
    checked(am, control, implementation_id=a.id)
    x = am.rule("R-1")["status"]
    assert x["outcome"] != "MET" and [r["text"] for r in x["reasons"]] == [
        "CTL-BACKUP-01 Backup of customer data, Fjordby: no proof with a period"]
    checked(am, control)
    assert answer(am) == ("MET", [])


def test_a_supplier_without_a_report_is_said_when_another_has_one(am, control):  # noqa: F811
    rule(am, "REPORT_AGE", days=365)

    def at(name):
        return {"app": "contractmesh", "type": "supplier", "id": name, "label": name}

    def report(name, subject):
        r = am.register_report(name, "ISAE_3402", "dms://1", control_ids=[control.id], opinion="UNQUALIFIED",
                               report_type="TYPE_2", period_start=ago(300), period_end=ago(10), subject=subject)
        am.review_report(r.id, "Read", "Lead")
    for name in ("Fjordby", "Klippe"):
        am.add_implementation(control.id, name, state="IMPLEMENTED", supplier=at(name))
    report("ISAE Fjordby", at("Fjordby"))
    assert answer(am)[1] == ["NO_REPORT"]
    report("ISAE Klippe", at("Klippe"))
    assert answer(am) == ("MET", [])
