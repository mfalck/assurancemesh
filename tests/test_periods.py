"""Which finished periods lack proof that a recurring control ran."""

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from test_assurance import am  # noqa: F401

from assurancemesh import models, service
from assurancemesh.api import create_app

D = dt.date.fromisoformat


@pytest.fixture
def on(monkeypatch):
    """Sets which day it is."""
    def set_day(day):
        monkeypatch.setattr(service, "today", lambda: D(day))
    set_day("2026-04-01")
    return set_day


@pytest.fixture
def make(am, on):  # noqa: F811
    def control(frequency, since="2026-01-01", key="C-1", **more):
        c = am.create_control(key, "Log report", "The logs are read.", frequency=frequency)
        i = am.add_implementation(c.id, "Portal", state="IMPLEMENTED", implemented_on=since, **more)
        return c, i
    return control


def proof(am, c, start, end, **more):  # noqa: F811
    return am.register_evidence(f"Report {start}", "Case 1", period_start=start, period_end=end, control_ids=[c.id],
                                **more)


def checked(am, c, start, end, result="PASSED", **more):  # noqa: F811
    return am.record_test(c.id, "INSPECTION", result, "Lead", period_start=start, period_end=end, **more)


def lacking(am, key="C-1"):  # noqa: F811
    return [x["period"] for x in am.control(key)["missing_periods"]]


def gaps(am, key="C-1"):  # noqa: F811
    return {x["period"]: [(str(d["start"]), str(d["end"])) for d in x["lacks"]]
            for x in am.control(key)["missing_periods"]}


# -- which periods there are ----------------------------------------------------------------------------------

@pytest.mark.parametrize("frequency", ["DAILY", "WEEKLY", "MONTHLY"])
def test_a_month_counts_from_the_day_after_it_ended(am, make, on, frequency):  # noqa: F811
    make(frequency)
    on("2026-01-31")
    assert lacking(am) == []
    on("2026-02-01")
    assert lacking(am) == ["2026-01"]
    on("2026-02-28")
    assert lacking(am) == ["2026-01"]
    on("2026-03-01")
    assert lacking(am) == ["2026-01", "2026-02"]


def test_months_follow_each_other_over_a_new_year_and_a_leap_day(am, make, on):  # noqa: F811
    make("MONTHLY", "2027-11-01")
    on("2028-03-01")
    found = am.control("C-1")["missing_periods"]
    assert [(x["period"], str(x["start"]), str(x["end"])) for x in found] == [
        ("2027-11", "2027-11-01", "2027-11-30"), ("2027-12", "2027-12-01", "2027-12-31"),
        ("2028-01", "2028-01-01", "2028-01-31"), ("2028-02", "2028-02-01", "2028-02-29")]


def test_quarters_and_years_end_where_the_calendar_says(am, make, on):  # noqa: F811
    make("QUARTERLY", "2025-10-01")
    make("YEARLY", "2025-01-01", key="C-2")
    on("2025-12-31")
    assert lacking(am) == [] and lacking(am, "C-2") == []
    on("2026-01-01")
    assert lacking(am) == ["2025-Q4"] and lacking(am, "C-2") == ["2025"]
    on("2026-03-31")
    assert lacking(am) == ["2025-Q4"]
    on("2026-04-01")
    assert lacking(am) == ["2025-Q4", "2026-Q1"] and lacking(am, "C-2") == ["2025"]


def test_half_years_run_from_january_and_july(am, make, on):  # noqa: F811
    c, _ = make("HALF_YEARLY", "2025-08-15")
    on("2025-12-31")
    assert lacking(am) == []
    on("2026-07-01")
    assert gaps(am) == {"2025-H2": [("2025-08-15", "2025-12-31")], "2026-H1": [("2026-01-01", "2026-06-30")]}
    checked(am, c, "2025-11-03", "2025-11-03")
    assert lacking(am) == ["2026-H1"]
    proof(am, c, "2026-06-20", "2026-07-05")                                  # does not say which one it ran in
    assert gaps(am) == {"2026-H1": [("2026-01-01", "2026-06-19")]}
    proof(am, c, "2026-03-01", "2026-03-31")
    assert lacking(am) == []


@pytest.mark.parametrize("frequency", [None, "AD_HOC", "CONTINUOUS"])
def test_a_control_without_a_fixed_frequency_has_no_periods(am, make, frequency):  # noqa: F811
    make(frequency)
    assert lacking(am) == [] and am.overview()["missing_periods"] == []


def test_a_retired_control_or_one_not_in_place_has_no_periods(am, make):  # noqa: F811
    c, i = make("MONTHLY")
    am.update_implementation(i.id, "Moved to a new system", state="IN_PROGRESS")
    assert lacking(am) == []
    am.update_implementation(i.id, state="IMPLEMENTED")
    assert len(lacking(am)) == 3
    am.update_control(c.id, "Not needed", state="RETIRED")
    assert lacking(am) == [] and am.overview()["missing_periods"] == []


def test_a_control_implemented_inside_a_period_counts_from_that_day(am, make):  # noqa: F811
    c, _ = make("DAILY", "2026-02-15")
    assert gaps(am) == {"2026-02": [("2026-02-15", "2026-02-28")], "2026-03": [("2026-03-01", "2026-03-31")]}
    proof(am, c, "2026-02-15", "2026-02-28")
    assert lacking(am) == ["2026-03"]
    make("QUARTERLY", "2026-02-15", key="C-2")
    assert gaps(am, "C-2") == {"2026-Q1": [("2026-02-15", "2026-03-31")]}
    proof(am, am.control("C-2")["control"], "2026-01-01", "2026-01-31")       # before it was in place
    assert lacking(am, "C-2") == ["2026-Q1"]


def test_a_control_implemented_on_the_last_day_of_a_period(am, make):  # noqa: F811
    make("MONTHLY", "2026-02-28")
    assert gaps(am) == {"2026-02": [("2026-02-28", "2026-02-28")], "2026-03": [("2026-03-01", "2026-03-31")]}


# -- what covers them -------------------------------------------------------------------------------------------

def test_a_missing_month_between_two_reports_is_found(am, make):  # noqa: F811
    c, _ = make("MONTHLY")
    proof(am, c, "2026-01-01", "2026-01-31")
    proof(am, c, "2026-03-01", "2026-03-31")
    assert lacking(am) == ["2026-02"]
    checked(am, c, "2026-02-01", "2026-02-28")
    assert lacking(am) == []


def test_a_month_covered_in_part_shows_the_days_that_lack(am, make):  # noqa: F811
    c, _ = make("WEEKLY", "2026-03-01")
    proof(am, c, "2026-03-02", "2026-03-15")
    proof(am, c, "2026-03-10", "2026-03-20")                                  # overlaps the first
    found = am.control("C-1")["missing_periods"]
    assert [x["partly"] for x in found] == [True]
    assert gaps(am) == {"2026-03": [("2026-03-01", "2026-03-01"), ("2026-03-21", "2026-03-31")]}
    proof(am, c, "2026-02-20", "2026-03-01")
    proof(am, c, "2026-03-21", "2026-04-02")                                  # the next day, and past the end
    assert lacking(am) == []


def test_proof_inside_a_quarter_or_a_year_is_enough(am, make):  # noqa: F811
    c, _ = make("QUARTERLY", "2025-07-01")
    y, _ = make("YEARLY", "2025-01-01", key="C-2")
    proof(am, c, "2025-08-01", "2025-08-31")
    checked(am, y, "2025-06-10", "2025-06-10")
    assert lacking(am) == ["2025-Q4", "2026-Q1"] and lacking(am, "C-2") == []


def test_proof_across_two_quarters_does_not_say_which_one_it_ran_in(am, make):  # noqa: F811
    c, _ = make("QUARTERLY", "2025-10-01")
    proof(am, c, "2025-12-01", "2026-01-31")
    assert gaps(am) == {"2025-Q4": [("2025-10-01", "2025-11-30")], "2026-Q1": [("2026-02-01", "2026-03-31")]}
    assert all(x["partly"] for x in am.control("C-1")["missing_periods"])
    proof(am, c, "2025-01-01", "2026-12-31")                                  # all of both
    assert lacking(am) == []


def test_what_does_not_show_that_the_control_ran(am, make):  # noqa: F811
    c, _ = make("MONTHLY", "2026-03-01")
    march = ("2026-03-01", "2026-03-31")
    checked(am, c, *march, result="NOT_PERFORMED")
    checked(am, c, *march, dimension="DESIGN")
    checked(am, c, None, None, performed_on="2026-03-15")                      # no period
    proof(am, c, "2026-03-01", None)
    with am.write() as s:       # ends before it starts: refused now, but an older database can have it
        s.add(models.Evidence(title="Backwards", reference="Case 1", control_ids=[c.id],
                              period_start=dt.date(2026, 3, 31), period_end=dt.date(2026, 3, 1)))
    am.register_evidence("Of another control", "Case 2", period_start=march[0], period_end=march[1])
    e = proof(am, c, *march)
    assert lacking(am) == []
    am.review_evidence(e.id, "INSUFFICIENT", "Lead", "Only the front page")
    assert lacking(am) == ["2026-03"]
    checked(am, c, *march, result="FAILED")
    assert lacking(am) == []


def test_evidence_that_has_expired_still_shows_what_happened_then(am, make):  # noqa: F811
    c, _ = make("MONTHLY", "2026-03-01")
    proof(am, c, "2026-03-01", "2026-03-31", expires="2026-03-31")
    assert lacking(am) == [] and len(am.overview()["evidence_expired"]) == 1


def test_each_implementation_is_counted_for_itself(am, make):  # noqa: F811
    c, a = make("MONTHLY", "2026-02-01")
    b = am.add_implementation(c.id, "Archive", state="IMPLEMENTED", implemented_on="2026-03-01")
    old = am.add_implementation(c.id, "Old system", state="IMPLEMENTED", implemented_on="2026-01-01")
    am.update_implementation(old.id, "Closed", state="RETIRED")

    def found():
        return [(x["scope"], x["period"]) for x in am.control("C-1")["missing_periods"]]
    assert found() == [("Archive", "2026-03"), ("Portal", "2026-02"), ("Portal", "2026-03")]
    checked(am, c, "2026-03-01", "2026-03-31", implementation_id=a.id)         # says nothing about the archive
    assert found() == [("Archive", "2026-03"), ("Portal", "2026-02")]
    proof(am, c, "2026-02-01", "2026-03-31")                                  # evidence does not say which: all
    assert found() == [] and b.id


# -- where it is shown ----------------------------------------------------------------------------------------

def test_a_missing_period_changes_no_conclusion(am, make):  # noqa: F811
    c, _ = make("MONTHLY")
    t = checked(am, c, "2026-01-01", "2026-01-31", performed_on="2026-02-01")
    am.assess(c.id, "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead", assessed_on="2026-02-01")
    am.assess(c.id, "OPERATING_EFFECTIVENESS", "EFFECTIVE", "Tested.", "Lead", test_ids=[t.id],
              assessed_on="2026-02-01")
    assert lacking(am) == ["2026-02", "2026-03"]
    d = am.status(c.id)["dimensions"]["OPERATING_EFFECTIVENESS"]
    assert d["conclusion"] == "EFFECTIVE" and d["failed_tests_since"] == 0 and not d["overdue_review"]
    board = am.overview()
    assert board["by_dimension"]["OPERATING_EFFECTIVENESS"] == {"EFFECTIVE": 1}
    assert board["ineffective"] == board["insufficient_evidence"] == board["failed_tests_since_assessment"] == []


def test_the_api_gives_the_missing_periods(am, make):  # noqa: F811
    c, i = make("MONTHLY", "2026-02-10")
    proof(am, c, "2026-03-01", "2026-03-31")
    client = TestClient(create_app(am, open_without_token=True), "http://localhost")
    missing = [{"implementation_id": i.id, "scope": "Portal", "period": "2026-02", "start": "2026-02-10",
                "end": "2026-02-28", "partly": False, "lacks": [{"start": "2026-02-10", "end": "2026-02-28"}]}]
    assert client.get("/api/v1/controls/C-1").json()["missing_periods"] == missing
    assert client.get("/api/v1/overview").json()["missing_periods"] == [{"id": c.id, "key": "C-1", "periods": missing}]


def test_evidence_that_expires_soon_is_reported(am, make):  # noqa: F811
    c, _ = make(None)
    for title, expires in (("Yesterday", "2026-03-31"), ("Today", "2026-04-01"), ("Day 30", "2026-05-01"),
                           ("Day 31", "2026-05-02"), ("Never", None)):
        am.register_evidence(title, "Case 1", expires=expires, control_ids=[c.id])
    am.register_evidence("Of no control", "Case 1", expires="2026-04-02")
    board = am.overview()
    assert {x["title"] for x in board["evidence_expiring"]} == {"Today", "Day 30", "Of no control"}
    assert [x["title"] for x in board["evidence_expired"]] == ["Yesterday"]
    client = TestClient(create_app(am, open_without_token=True), "http://localhost")
    found = client.get("/api/v1/controls/C-1?within_days=31").json()["evidence_expiring"]
    assert [(x["title"], x["expires"]) for x in found] == [("Day 30", "2026-05-01"), ("Day 31", "2026-05-02"),
                                                           ("Today", "2026-04-01")]
    assert len(client.get("/api/v1/overview?within_days=31").json()["evidence_expiring"]) == 4


# -- the last day there is proof for ---------------------------------------------------------------------------

def until(am, key="C-1"):  # noqa: F811
    found = am.status(key)["proven_until"]
    return str(found) if found else None


def test_the_last_proven_day_is_that_of_the_newest_proof(am, make, on):  # noqa: F811
    c, _ = make("DAILY")
    assert until(am) is None and am.status("C-1")["frequency"] == "DAILY"
    late = proof(am, c, "2026-02-01", "2026-02-28")
    proof(am, c, "2026-01-01", "2026-01-31")
    assert until(am) == "2026-02-28"
    checked(am, c, "2026-03-01", "2026-03-15", result="FAILED")                  # it was looked at
    assert until(am) == "2026-03-15"
    am.record_test(c.id, "INSPECTION", "PASSED", "Lead", performed_on="2026-03-20", dimension="DESIGN")
    assert until(am) == "2026-03-15"                                             # of its design only
    am.record_test(c.id, "INSPECTION", "PASSED", "Lead", performed_on="2026-03-20")
    assert until(am) == "2026-03-20"                                             # without a period: the day it was made
    on("2026-03-10")
    assert until(am) == "2026-03-10"                                             # never later than today
    assert late.period_end == D("2026-02-28")


def test_insufficient_evidence_and_evidence_of_other_controls_prove_nothing(am, make):  # noqa: F811
    c, _ = make("MONTHLY")
    other, _ = make("MONTHLY", key="C-2")
    proof(am, other, "2026-02-01", "2026-02-28")
    e = proof(am, c, "2026-01-01", "2026-01-31")
    am.review_evidence(e.id, "INSUFFICIENT", "Ann", limitations="Half of the days")
    am.register_evidence("No period", "Case 2", control_ids=[c.id])
    assert until(am) is None and until(am, "C-2") == "2026-02-28"


def test_with_several_places_it_is_the_one_whose_proof_is_oldest(am, make):  # noqa: F811
    c, first = make("DAILY")
    second = am.add_implementation(c.id, "Archive", state="IMPLEMENTED", implemented_on="2026-01-01")
    checked(am, c, "2026-03-01", "2026-03-31", implementation_id=first.id)
    assert until(am) == "2026-03-31"                       # the other has none, which missing_periods says
    assert {x["scope"] for x in am.control("C-1")["missing_periods"]} == {"Portal", "Archive"}
    checked(am, c, "2026-01-01", "2026-01-31", implementation_id=second.id)
    assert until(am) == "2026-01-31"
    am.update_implementation(second.id, state="RETIRED", reason="Closed")
    assert until(am) == "2026-03-31"
