"""What a sample was planned to show, what a report leaves open, and what the others read about a control."""
import datetime as dt
import threading

import pytest
from coremesh.errors import ValidationError
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from test_assurance import am, control  # noqa: F401
from test_rules import ago, answer, rule

from assurancemesh import db
from assurancemesh.api import create_app
from assurancemesh.service import AssuranceMesh


def report(am, control, **fields):  # noqa: F811
    given = {"report_type": "TYPE_2", "period_start": ago(300), "period_end": ago(30), "opinion": "UNQUALIFIED",
             "control_ids": [control.id], **fields}
    return am.register_report("ISAE", "ISAE_3402", "case 1", **given)


def test_the_plan_of_a_sample_is_kept_and_nothing_tested_is_no_pass(am, control):  # noqa: F811
    t = am.record_test(control.id, "INSPECTION", "PASSED", "Bo", sample_size=25, population=400, selection="RANDOM",
                       tolerable=0.1, confidence=0.9, expected_exceptions=0, population_source="Change log 2026")
    assert (t.selection, t.tolerable, t.confidence, t.population_source) == ("RANDOM", 0.1, 0.9, "Change log 2026")
    for wrong in ({"sample_size": 0}, {"selection": "ALL", "sample_size": 3, "population": 9}, {"tolerable": 5},
                  {"confidence": 95}, {"selection": "x"}):
        with pytest.raises(ValidationError):
            am.record_test(control.id, "INSPECTION", "PASSED", "Bo", **wrong)


def test_a_type_1_report_does_not_show_that_a_control_works(am, control):  # noqa: F811
    rule(am, "REPORT_AGE", days=365)
    r = report(am, control, report_type="TYPE_1", period_start=None)
    am.review_report(r.id, "Design only", "Bo")
    assert answer(am) == ("UNKNOWN", ["REPORT_TYPE_1"])


def test_what_a_report_leaves_open_is_said_and_a_bridge_letter_does_not_count(am, control):  # noqa: F811
    rule(am, "REPORT_AGE", days=365)
    r = report(am, control, opinion="QUALIFIED", carve_outs="The data centre", exceptions=[{"text": "2 of 25"}])
    am.review_report(r.id, "Read", "Bo", bridge_until=ago(1), bridge_reference="case 2")
    assert answer(am) == ("MET", ["REPORT_QUALIFIED", "REPORT_EXCEPTIONS", "REPORT_LEAVES_OUT", "BRIDGE_LETTER"])
    am.revise_rule("R-1", "Stricter", days=10)
    assert answer(am)[0] == "NOT_MET"
    with pytest.raises(ValidationError, match="bridge letter"):
        am.review_report(r.id, "Read", "Bo", bridge_until=ago(1), bridge_reference="")


def test_every_review_of_a_report_is_kept(am, control):  # noqa: F811
    r = report(am, control)
    assert am.report_history(r.id) == []
    am.review_report(r.id, "First", "Bo")
    am.review_report(r.id, "Second", "Ida", exceptions=[{"text": "late"}])
    first, second = am.report_history(r.id)
    assert (first.conclusion, first.looked_at["exceptions"], second.number) == ("First", [], 2)


def test_what_we_must_do_ourselves_keeps_its_id_when_the_text_is_corrected(am, control):  # noqa: F811
    r = report(am, control, user_entity_controls=["Review acces", "Report leavers"])
    a, b = (x["id"] for x in r.user_entity_refs)
    r = am.review_report(r.id, "Read", "Bo", user_entity_controls=["Review access", "Report leavers"])
    assert [x["id"] for x in r.user_entity_refs] == [a, b]
    r = am.review_report(r.id, "Read", "Bo", user_entity_controls=["Report leavers"])
    assert r.user_entity_refs == [{"id": b, "text": "Report leavers"}]


def test_the_status_and_the_list_say_what_the_conclusion_rests_on(am, control):  # noqa: F811
    am.update_control(control.id, "Monthly", frequency="MONTHLY")
    am.add_implementation(control.id, "Fjordby", state="IMPLEMENTED", implemented_on=ago(100))
    status = am.status(control.id)
    assert status["missing_periods"] and status["missing_periods"][0]["scope"] == "Fjordby"
    row = am.export_rows()[0]
    assert set(row) == set(am.EXPORT_COLUMNS) and "Fjordby" in row["missing_periods"]
    assert row["as_of"] == dt.date.today() and row["places"] == "Fjordby"


def test_the_review_form_keeps_the_bridge_letter(am, control):  # noqa: F811
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from assurancemesh.gui.dialogs import ReportReviewForm
    assert widgets.QApplication.instance() or widgets.QApplication([])
    r = report(am, control)
    r = am.review_report(r.id, "Read", "Bo", bridge_until=ago(1), bridge_reference="case 2")
    kept = ReportReviewForm(None, am, r).save()
    assert (kept.bridge_until, kept.bridge_reference) == (ago(1), "case 2")


def test_two_names_from_one_login_are_pointed_out(am, control):  # noqa: F811
    f = am.create_finding("F-1", "Late", control_id=control.id)
    t = am.create_task(f.id, "Fix it")
    done = am.report_task(t.id, "Bo", "Fixed")
    am.decide_task(t.id, done.version, "APPROVED", "Ida")
    assert am.tasks()[0]["same_login"]
    am.create_policy("P-1", "Access", "Ida", "Least privilege", "case 3", "Bo")
    d = am.decide_policy("P-1", 1, "APPROVED", "Ida", review_by=dt.date.today() + dt.timedelta(days=300))
    assert am.policy("P-1")["same_login"] == [d.id]


def test_a_change_waits_for_one_that_is_being_stored(tmp_path):
    am = AssuranceMesh(db.open_database(f"sqlite:///{tmp_path / 'a.db'}"), "tester")  # noqa: F811
    with am.write() as s:
        am._add_control(s, "C-1", "One", "x", None, {})
        s.flush()
        other = threading.Thread(target=lambda: am.create_control("C-2", "Two", "x"))
        other.start()
        other.join(0.5)
        assert other.is_alive()
    other.join(20)
    assert [c.key for c in am.controls()] == ["C-1", "C-2"]


def test_a_locked_database_is_said_to_be_busy(am, monkeypatch):  # noqa: F811
    def locked():
        raise OperationalError("x", {}, Exception("database is locked"))
    monkeypatch.setattr(am, "reports", locked)
    client = TestClient(create_app(am, open_without_token=True), base_url="http://127.0.0.1")
    r = client.get("/api/v1/reports")
    assert r.status_code == 503 and "try again" in r.json()["detail"] and "x" not in r.json()
