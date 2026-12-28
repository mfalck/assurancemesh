"""What has happened is not dated in the future, and what is recorded late is not hidden by the conclusion before it."""

import datetime as dt

import pytest
from coremesh.errors import ValidationError
from test_assurance import am, control  # noqa: F401

from assurancemesh.gui import i18n

TODAY = dt.date.today()
LATER = TODAY + dt.timedelta(days=1)


def ago(days):
    return TODAY - dt.timedelta(days=days)


@pytest.fixture
def objective(am):  # noqa: F811
    return am.create_objective("O-1", "Restored", "Data can be restored.", "Restores that succeed", 98, unit="%")


@pytest.mark.parametrize("record", [
    lambda mesh, c, o: mesh.record_test(c, "INSPECTION", "PASSED", "Lead", performed_on=LATER),
    lambda mesh, c, o: mesh.assess(c, "DESIGN", "EFFECTIVE", "Fine.", "Lead", assessed_on=LATER),
    lambda mesh, c, o: mesh.record_measurement(o, 99, "Lead", measured_on=dt.date(2099, 1, 1)),
    lambda mesh, c, o: mesh.assess_objective(o, "NOT_MET", "Not measured.", "Lead", assessed_on=LATER),
    lambda mesh, c, o: mesh.create_finding("F-1", "Old", found_on=LATER),
    lambda mesh, c, o: mesh.register_report("ISAE 3402", "ISAE_3402", "doc/1", issued=LATER),
    lambda mesh, c, o: mesh.review_evidence(mesh.register_evidence("Log", "doc/2").id, "REVIEWED", "Lead",
                                        reviewed_on=LATER)])
def test_what_has_happened_is_not_in_the_future(am, control, objective, record):  # noqa: F811
    with pytest.raises(ValidationError, match="in the future") as e:
        record(am, control.key, objective.key)
    i18n.set_language("da")
    try:
        said = i18n.tr_message(str(e.value))
        assert said.startswith("Datoen ligger i fremtiden: hvorn") and "when" not in said
    finally:
        i18n.set_language("en")


def test_a_period_ends_at_the_latest_the_day_it_was_tested_or_measured(am, control, objective):  # noqa: F811
    for start, end in ((ago(40), ago(9)), (ago(9), None)):
        with pytest.raises(ValidationError, match="beyond the day"):
            am.record_test(control.key, "INSPECTION", "PASSED", "Lead", performed_on=ago(10), period_start=start,
                           period_end=end)
        with pytest.raises(ValidationError, match="beyond the day"):
            am.record_measurement(objective.key, 99, "Lead", measured_on=ago(10), period_start=start, period_end=end)
    am.record_test(control.key, "INSPECTION", "PASSED", "Lead", performed_on=ago(10), period_start=ago(40),
                   period_end=ago(10))


def concluded(am, control, **more):  # noqa: F811
    am.assess(control.key, "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead", assessed_on=ago(5))
    t = am.record_test(control.key, "INSPECTION", "PASSED", "Lead", performed_on=ago(30))
    am.assess(control.key, "OPERATING_EFFECTIVENESS", "EFFECTIVE", "It works.", "Lead", assessed_on=ago(5),
              test_ids=[t.id], **more)


@pytest.mark.parametrize("period, performed, counts", [
    ({}, 20, 1), ({}, 30, 1), ({}, 31, 0),                                      # older than all it rests on: superseded
    ({"period_start": ago(60), "period_end": ago(6)}, 60, 1), ({"period_start": ago(60), "period_end": ago(6)}, 61, 0)])
def test_a_failed_test_recorded_after_the_conclusion_counts(am, control, period, performed, counts):  # noqa: F811
    concluded(am, control, **period)
    am.record_test(control.key, "INSPECTION", "FAILED", "Lead", performed_on=ago(performed))
    assert am.status(control.key)["dimensions"]["OPERATING_EFFECTIVENESS"]["failed_tests_since"] == counts


def test_the_severe_findings_are_named(am, control):  # noqa: F811
    _, b = (am.add_implementation(control.key, x, state="IMPLEMENTED") for x in ("A", "B"))
    am.create_finding("F-1", "Low", control_id=control.id, severity="LOW")
    am.create_finding("F-2", "All", control_id=control.id, severity="HIGH")
    am.create_finding("F-3", "Only B", control_id=control.id, severity="CRITICAL", implementation_id=b.id)
    st = am.status(control.key)

    def keys(x):
        return [f["key"] for f in x["severe_findings"]]
    assert keys(st) == ["F-3", "F-2"]
    assert {i["scope"]: keys(i) for i in st["implementations"]} == {"A": ["F-2"], "B": ["F-3", "F-2"]}
