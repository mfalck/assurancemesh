"""The desktop program, without a screen. Skipped where PySide6 is not installed."""

import ast
import datetime as dt
import os
import string
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from PySide6.QtCore import Qt  # noqa: E402
from test_assurance import SERVICE, SUPPLIER, am, control  # noqa: E402, F401
from test_import_controls import BACKUP, book  # noqa: E402
from test_import_findings import LEAVERS  # noqa: E402
from test_import_findings import book as findings_book  # noqa: E402
from test_import_report import reviewed, soc2  # noqa: E402

from assurancemesh import (  # noqa: E402
    cli,
    import_controls,
    import_findings,
    import_report,
    models,
    policies,
    read_scan,
    report_pdf,
    rules,
    scans,
    service,
    sheets,
)
from assurancemesh.gui import dialogs, i18n, pages, widgets  # noqa: E402
from assurancemesh.gui.app import MainWindow  # noqa: E402

(ATTENTION, CONTROLS, OBJECTIVES, POLICIES, EXCEPTIONS, RULES, FINDINGS, TASKS, SCANS, REPORTS, EVIDENCE,
 IMPORT, IMPORT_FINDINGS) = range(13)
OE = "OPERATING_EFFECTIVENESS"


@pytest.fixture
def said(monkeypatch):
    """What the message boxes said. Without this a message box would wait for a click."""
    out = []
    monkeypatch.setattr(widgets.QMessageBox, "warning", lambda parent, title, text: out.append(text))
    monkeypatch.setattr(i18n, "store_language", lambda code: None)
    i18n.set_language("en")
    yield out
    i18n.set_language("en")


@pytest.fixture
def window(am, control, said):  # noqa: F811
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow(am, "here.db")
    w.app = app
    assert w.stack.currentIndex() == ATTENTION         # what needs someone comes first
    w.nav.setCurrentRow(CONTROLS)
    yield w
    w.deleteLater()


def cells(table, column):
    return [table.item(r, column).text() for r in range(table.rowCount())]


def fill(form, **values):
    for name, value in values.items():
        field = getattr(form, name)
        if hasattr(field, "setPlainText"):
            field.setPlainText(value)
        elif hasattr(field, "setCurrentIndex"):
            field.setCurrentIndex(field.findData(value))
            assert field.currentData() == value
        else:
            field.setText(value)
    form.accept()
    return form.result_value


def tick(ticks, value, on=True):
    item = next(ticks.item(i) for i in range(ticks.count()) if ticks.item(i).data(Qt.ItemDataRole.UserRole) == value)
    item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)


def shown(window, page, item_id):
    window.refresh()
    window.open_item(pages.PAGES[page][0], item_id)
    return window.pages[page].text.toPlainText()


# -- language ---------------------------------------------------------------------------------------------

NAMES = {"CONCLUSION": models.CONCLUSIONS, "DIMENSION": models.DIMENSIONS, "KIND": models.CONTROL_KINDS,
         "CONTROL_STATE": models.CONTROL_STATES, "FREQUENCY": models.FREQUENCIES,
         "IMPLEMENTATION_STATE": models.IMPLEMENTATION_STATES, "METHOD": models.TEST_METHODS,
         "RESULT": models.TEST_RESULTS, "SEVERITY": models.SEVERITY, "SOURCE": models.FINDING_SOURCES,
         "FINDING_STATE": models.FINDING_STATES, "REPORT_KIND": models.REPORT_KINDS,
         "REPORT_TYPE": models.REPORT_TYPES, "OPINION": models.OPINIONS,
         "EVIDENCE": (*models.EVIDENCE_STATES, "EXPIRED"), "STATEMENT": models.STATEMENT_KINDS,
         "OBJECTIVE": ("NOT_ASSESSED", *models.OBJECTIVE_CONCLUSIONS), "COMPARISON": models.COMPARISONS,
         "TASK_STATE": models.TASK_STATES, "TASK_DECISION": models.TASK_DECISIONS,
         "POLICY_DECISION": models.POLICY_DECISIONS, "EXCEPTION_DECISION": models.EXCEPTION_DECISIONS,
         "POLICY_VERSION": ("IN_FORCE", "WAITING", "APPROVED", "SENT_BACK", "SUPERSEDED", "NOT_APPROVED"),
         "POLICY_EXCEPTION": ("REQUESTED", "APPROVED", "IN_FORCE", "EXPIRED", "REJECTED", "ENDED"),
         "RULE_KIND": models.RULE_KINDS, "RULE_OUTCOME": models.RULE_OUTCOMES, "DATE_ORDER": read_scan.DATE_ORDERS,
         "ACCEPTANCE": ("INTERNAL", "CUSTOMER", "REGULATORY")}


def test_every_state_has_a_name():
    assert {name: set(getattr(widgets, name)) for name in NAMES} == {name: set(v) for name, v in NAMES.items()}


def test_every_text_in_the_code_has_a_danish_one_with_the_same_values():
    danish, used = i18n.load("da"), {"Active and retired", "Not finished", "All states", "Any answer"}
    for file in Path(i18n.__file__).parent.glob("*.py"):
        for n in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and isinstance(n.args[0], ast.Constant):
                used.add(n.args[0].value)
    for name in NAMES:
        used |= set(getattr(widgets, name).values())
    used |= set(pages.ACTIONS.values()) | set(dialogs.FIELD_NAMES.values())
    used |= set(rules.STATEMENTS.values()) | set(rules.REASONS.values())
    used |= set(scans.NOTES.values())
    used |= {x[1] for x in pages.PAGES} | {x[1] for x in pages.ATTENTION}
    assert sorted(used - set(danish)) == []

    def values(text):
        return sorted(f for _, f, _, _ in string.Formatter().parse(text) if f is not None)
    for english, text in danish.items():
        if "{}" in english:
            assert english.count("{}") == text.count("{}") + text.count("{!}") or english.startswith("A {} with")
        else:
            assert values(english) == values(text), english


def test_every_refusal_of_the_service_has_a_danish_text(said):
    i18n.set_language("da")
    messages = []
    trees = [ast.parse(Path(m.__file__).read_text(encoding="utf-8")) for m in (
        service, policies, rules, scans, read_scan, sheets, import_controls, import_findings, import_report,
        report_pdf)]
    for n in (n for tree in trees for n in ast.walk(tree)):
        said_of_a_row = (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "append"
                         and getattr(n.func.value, "attr", getattr(n.func.value, "id", "")) in (
                             "problems", "warnings", "notes"))
        call = n.exc if isinstance(n, ast.Raise) else n if said_of_a_row else None
        if isinstance(call, ast.Call) and call.args and isinstance(call.args[0], (ast.Constant, ast.JoinedStr)):
            text = call.args[0]
            parts = text.values if isinstance(text, ast.JoinedStr) else [text]
            messages.append("".join(p.value if isinstance(p, ast.Constant) else "X" for p in parts))
    assert len(messages) > 30 and [m for m in messages if i18n.tr_message(m) == m] == []


def test_what_the_user_wrote_is_not_translated(window, am):  # noqa: F811
    c = am.create_control("Design", "Controls", "Evidence", owner="Critical")
    window.language.setCurrentIndex(window.language.findData("da"))
    window.change_language()
    page = window.pages[CONTROLS]
    assert window.nav.item(CONTROLS).text() == "Kontroller" and page.table.horizontalHeaderItem(1).text() == "Titel"
    page.choose(c.id)
    row = page.table.currentRow()
    assert [page.table.item(row, i).text() for i in (0, 1, 2, 6)] == ["Design", "Controls", "Ikke vurderet", "Critical"]


# -- controls ----------------------------------------------------------------------------------------------

def test_controls_are_searched_filtered_and_sorted(window, am, control):  # noqa: F811
    for key in ("C-10", "C-2"):
        am.create_control(key, "Logs", "Logs are kept.")
    am.update_control("C-10", "Not needed", state="RETIRED")
    window.refresh()
    page = window.pages[CONTROLS]
    assert cells(page.table, 0) == ["C-2", "CTL-BACKUP-01"] and page.count.text() == "Showing 2 of 3"
    page.search.setText("a.8.13 backup")
    assert cells(page.table, 0) == ["CTL-BACKUP-01"]
    retired = am.control("C-10")["control"].id
    page.choose(retired)                        # whatever was filtered
    assert page.table.key() == retired and cells(page.table, 0) == ["C-2", "C-10", "CTL-BACKUP-01"]
    assert "Logs (retired)" in cells(page.table, 1)
    page.conclusion.setCurrentIndex(page.conclusion.findData("EFFECTIVE"))
    assert cells(page.table, 0) == [] and not page.buttons[0].isEnabled()


def test_what_someone_wrote_is_not_read_as_markup(window, am):  # noqa: F811
    bad = '<img src="file:///c:/x.png"><b>Bold</b> & more'
    c = am.create_control("X", bad, bad, objective=bad, owner=bad, notes=bad)
    f = am.create_finding("F", bad, description=bad, control_id=c.id)
    e = am.register_evidence(bad, bad, control_ids=[c.id])
    o = am.create_objective("O", bad, bad, bad, 1, unit=bad, owner=bad, notes=bad)
    for page, item, times in ((CONTROLS, c, 5), (OBJECTIVES, o, 6), (FINDINGS, f, 3), (EVIDENCE, e, 2)):
        text = shown(window, page, item.id)
        assert text.count(bad) == times and "<img" not in window.pages[page].text.toHtml()


def test_a_control_from_new_to_concluded(window, am, said):  # noqa: F811
    page = window.pages[CONTROLS]
    form = dialogs.ControlForm(page, am)
    assert fill(form, key="C1", title="Logs", description="Logs are kept.", refs="A.8.15") is None
    assert "names the framework, its version" in said.pop()
    c = fill(form, refs="ISO/IEC 27001:2022:A.8.15\n\nCIS Controls:8:8.2", frequency="DAILY")
    assert [r["ref"] for r in c.framework_refs] == ["A.8.15", "8.2"] and c.framework_refs[0]["version"] == "2022"
    c = fill(dialogs.ControlForm(page, am, c), owner="Lead")
    assert (c.owner, c.frequency, len(c.framework_refs)) == ("Lead", "DAILY", 2)

    i = fill(dialogs.ImplementationForm(page, am, c, []), scope="Portal", state="IMPLEMENTED", on="31.3.2026")
    assert i.implemented_on == dt.date(2026, 3, 31)
    form = dialogs.ImplementationForm(page, am, c, [i])
    form.which.setCurrentIndex(1)
    assert form.scope.text() == "Portal" and form.on.text() == "2026-03-31"
    assert fill(form, operator="Ops").id == i.id and am.control(c.id)["implementations"][0].operator == "Ops"

    form = dialogs.TestForm(page, am, c, [i])
    assert fill(form) is None and "Choose the result" in said.pop()
    assert fill(form, outcome="PASSED", sample="many") is None and "Sample must be a whole number" in said.pop()
    assert fill(form, sample="25", on="03/04/2026") is None and "write the date as" in said.pop()
    t = fill(form, on="", population="300", implementation=i.id)
    assert (t.sample_size, t.population, t.exceptions, t.performed_on) == (25, 300, 0, dt.date.today())

    form = dialogs.AssessmentForm(page, am, c, [i], [t])
    assert form.conclusion.currentData() == "NOT_ASSESSED" and form.tests.ticked() == []
    assert fill(form, dimension=OE, conclusion="EFFECTIVE", why="Tested.") is None and "rests on tests" in said.pop()
    tick(form.tests, t.id)
    assert fill(form) is None and "Conclude on the implementation first" in said.pop()
    fill(dialogs.AssessmentForm(page, am, c, [i], [t]), dimension="IMPLEMENTATION", conclusion="EFFECTIVE", why="Seen.")
    assert fill(form).test_ids == [t.id]
    text = shown(window, CONTROLS, c.id)
    assert "Tested." in text and "Portal: Implemented" in text and "0 exceptions in 25 tested" in text and said == []


def test_a_conclusion_that_may_no_longer_hold_is_marked(window, am, control, said):  # noqa: F811
    am.assess(control.id, "DESIGN", "EFFECTIVE", "Fits.", "Lead", review_by="2020-01-01")
    page = window.pages[CONTROLS]
    form = dialogs.DescriptionForm(page, am, control, am.control(control.id)["versions"][-1])
    assert fill(form) is None and "same as before" in said.pop()
    assert fill(form, description="Backed up hourly.") is None and "Say why" in said.pop()
    assert fill(form, reason="New need").number == 2
    fill(dialogs.TestForm(page, am, control, []), dimension="DESIGN", outcome="FAILED")
    text = shown(window, CONTROLS, control.id)
    assert "Effective · look again" in cells(page.table, 2)
    for why in ("1 failed tests since", "Concluded on an earlier description", "To be assessed again"):
        assert why in text


def test_a_title_can_be_read_also_in_a_narrow_window(window, am, control):  # noqa: F811
    window.resize(900, 600)
    window.show()
    window.app.processEvents()
    for index in (CONTROLS, FINDINGS, REPORTS, EVIDENCE):
        window.nav.setCurrentRow(index)
        window.app.processEvents()
        assert window.pages[index].table.columnWidth(1) >= widgets.MIN_STRETCH
    form = dialogs.FindingForm(window, am)
    assert form.control.count() == 2


# -- findings ------------------------------------------------------------------------------------------------

def test_a_finding_from_new_to_closed_and_accepted(window, am, control, said):  # noqa: F811
    page = window.pages[FINDINGS]
    t = am.record_test(control.id, "INSPECTION", "FAILED", "Lead")
    f = fill(dialogs.FindingForm(page, am, control_id=control.id), key="F-1", title="Not restored", due="1.2.2020")
    assert (f.control_id, f.due, f.found_on) == (control.id, dt.date(2020, 2, 1), dt.date.today())
    am.update_finding(f.id, test_id=t.id)
    text = shown(window, FINDINGS, f.id)
    assert "CTL-BACKUP-01" in text and page.buttons[2].isEnabled()
    assert fill(dialogs.FindingForm(page, am, am.findings()[0]), control=None).test_id is None

    form = dialogs.FindingStateForm(page, am, f)
    assert form.form.isRowVisible(form.until) is False
    assert fill(form, state="CLOSED") is None and "Name the evidence" in said.pop()
    assert form.form.isRowVisible(form.until) is False
    assert fill(form, state="RISK_ACCEPTED") is None and "Say who accepted" in said.pop()
    assert form.form.isRowVisible(form.until)
    f = fill(form, decided_by="CIO", decided_on="2026-01-01", until="31.12.2026", justification="Replaced soon")
    assert f.acceptance["until"] == "2026-12-31" and "Replaced soon" in shown(window, FINDINGS, f.id)

    e = am.register_evidence("Restore log", "Case 7")
    form = dialogs.FindingStateForm(page, am, f)
    tick(form.evidence, e.id)
    assert fill(form, state="CLOSED").closure_evidence_ids == [e.id]
    window.refresh()
    assert "Restore log" in shown(window, FINDINGS, f.id) and not page.buttons[1].isEnabled()
    page.state.setCurrentIndex(0)
    assert cells(page.table, 0) == [] and said == []


def test_a_new_deadline_needs_a_reason_and_shows_it(window, am, control, said):  # noqa: F811
    page = window.pages[FINDINGS]
    f = am.create_finding("F-1", "Not restored", due="2026-03-31", control_id=control.id)
    assert "Deadline changed" not in shown(window, FINDINGS, f.id)
    form = dialogs.FindingForm(page, am, f)
    assert fill(form, due="30.6.2026") is None and "Say why the deadline is changed" in said.pop()
    assert fill(form, reason="Waits for new storage").due == dt.date(2026, 6, 30)
    text = shown(window, FINDINGS, f.id)
    assert "Deadline changed" in text and "2026-03-31 → 2026-06-30" in text and "Waits for new storage" in text
    assert fill(dialogs.FindingForm(page, am, am.findings()[0]), severity="HIGH").severity == "HIGH" and said == []


def test_a_task_from_new_to_approved(window, am, control, said):  # noqa: F811
    findings, page = window.pages[FINDINGS], window.pages[TASKS]
    f = am.create_finding("F-1", "Not restored", control_id=control.id)
    e = am.register_evidence("Restore log", "Case 7", control_ids=[control.id])
    shown(window, FINDINGS, f.id)
    assert findings.buttons[3].isEnabled()
    t = fill(dialogs.TaskForm(findings, am, finding_id=f.id), what="Test the restore", owner="IT", due="1.2.2020")
    assert (t.finding_id, t.number, t.due) == (f.id, 1, dt.date(2020, 2, 1))
    assert "1. Test the restore" in shown(window, FINDINGS, f.id)

    row = lambda: am.tasks()[0]  # noqa: E731
    shown(window, TASKS, t.id)
    assert [b.isEnabled() for b in page.buttons] == [True, False, True, True] and cells(page.table, 0) == ["F-1/1"]
    form = dialogs.TaskStateForm(page, am, row(), control.id)
    assert not form.form.isRowVisible(form.reason) and form.done_by.text() == "IT"
    assert fill(form) is None and "Say what was done" in said.pop()
    tick(form.evidence, e.id)
    assert fill(form, outcome="Restored in 3 hours").state == "DONE"
    shown(window, TASKS, t.id)
    assert page.buttons[1].isEnabled()
    form = dialogs.TaskDecisionForm(page, am, row())
    assert fill(form) is None and "Choose whether" in said.pop()       # nothing is decided beforehand
    assert fill(form, decision="APPROVED", by=" it ") is None and "Nobody approves their own work" in said.pop()
    assert fill(form, decision="SENT_BACK", by="CISO") is None and "Say why it is sent back" in said.pop()
    assert fill(form, decision="APPROVED").state == "APPROVED"
    text = shown(window, TASKS, t.id)
    assert "Approved: version 2" in text and "CISO" in text and "It said then" not in text and "Restore log" in text

    form = dialogs.TaskForm(page, am, row())
    assert fill(form, what="Test every restore") is None and "Say why" in said.pop()
    assert fill(form, reason="One is not enough").state == "IN_PROGRESS"
    text = shown(window, TASKS, t.id)
    assert "It said then" in text and "Test the restore" in text
    form = dialogs.TaskStateForm(page, am, row(), None)
    assert fill(form, state="CANCELLED") is None and "Say why" in said.pop()
    assert fill(form, reason="Moved to F-2").state == "CANCELLED"
    assert "Why it was cancelled" in shown(window, TASKS, t.id)
    page.open_finding()
    assert findings.chosen().id == f.id and said == []


def test_late_and_unapproved_tasks_need_attention(window, am, control, said):  # noqa: F811
    f = am.create_finding("F-1", "Not restored")
    late = am.create_task(f.id, "Test the restore", due="2020-01-01")
    done = am.create_task(f.id, "Write it down")
    am.report_task(done.id, "IT", "Written")
    page = window.pages[ATTENTION]
    window.nav.setCurrentRow(ATTENTION)
    assert {"Task past its deadline", "Task done, waiting for approval"} <= set(cells(page.kinds, 0))
    page.kinds.choose("tasks_overdue")
    assert [cells(page.items, i) for i in range(3)] == [["F-1/1"], ["Test the restore"], ["2020-01-01"]]
    page.items.choose(late.id)
    page.open_chosen()
    assert window.pages[TASKS].chosen()["task"].id == late.id and said == []


# -- reports and evidence -------------------------------------------------------------------------------------

def test_a_report_is_registered_and_reviewed(window, am, control, said):  # noqa: F811
    page = window.pages[REPORTS]
    form = dialogs.ReportForm(page, am)
    assert fill(form, title="ISAE", reference="Case 9") is None and "type 1" in said.pop()
    r = fill(form, type="TYPE_2", start="2025-01-01", end="2025-12-31", opinion="QUALIFIED")
    assert "Not reviewed" in shown(window, REPORTS, r.id)
    kept = {"control": "7.1", "text": "One backup failed"}
    r = am.review_report(r.id, "x", "y", exceptions=[kept])
    form = dialogs.ReportReviewForm(page, am, r)
    tick(form.controls, control.id)
    r = fill(form, exceptions="One backup failed\nAnother", own="Review access\n", conclusion="Covers backup.")
    assert r.exceptions == [kept, {"text": "Another"}] and r.control_ids == [control.id]
    assert r.user_entity_controls == ["Review access"]
    text = shown(window, REPORTS, r.id)
    assert "7.1: One backup failed" in text and "Covers backup." in text and said == []


def test_evidence_is_registered_from_a_form_and_reviewed(window, am, control, said, monkeypatch):  # noqa: F811
    monkeypatch.setattr(dialogs.EvidenceForm, "exec",
                        lambda form: fill(form, title="Restore log", reference="Case 7") is not None)
    form = dialogs.TestForm(window, am, control, [])
    form.register()
    e = am.evidence()[0]
    assert form.evidence.ticked() == [e.id] and e.control_ids == [control.id]
    form = dialogs.EvidenceReviewForm(window, am, e)
    assert fill(form) is None and "Choose the conclusion" in said.pop()
    assert fill(form, state="INSUFFICIENT") is None and "Say why it is not enough" in said.pop()
    assert fill(form, limits="Half the year").state == "INSUFFICIENT"
    assert "Half the year" in shown(window, EVIDENCE, e.id)
    assert cells(window.pages[EVIDENCE].table, 0) == ["Not sufficient"]


def test_evidence_is_corrected_and_its_history_is_shown(window, am, control, said):  # noqa: F811
    e = am.register_evidence("Restore log", "case 17", control_ids=[control.id], period_end="2026-03-31")
    am.review_evidence(e.id, "INSUFFICIENT", "Ann", "March is missing", "2026-04-02")
    e = am.review_evidence(e.id, "SUPPORTS_CONTROL", "Bo", "", "2026-04-09")
    form = dialogs.EvidenceCorrectionForm(window, am, e)
    assert fill(form, reference="case <71>") is None and "Say why" in said.pop()
    assert fill(form, end="", reason="Mistyped").reference == "case <71>"
    form = dialogs.EvidenceCorrectionForm(window, am, am.evidence()[0])
    assert fill(form, reason="Again") is None and "Nothing is changed" in said.pop()
    i18n.set_language("da")
    text = shown(window, EVIDENCE, e.id)
    assert text.index("Bo, 2026-04-09") < text.index("Ann, 2026-04-02") and "March is missing" in text
    assert "case 17 → case <71>" in text and "2026-03-31 → ingenting" in text and "Mistyped" in text
    assert "Rettet efter gennemgangen" in text and "se på igen" in cells(window.pages[EVIDENCE].table, 0)[0]
    window.nav.setCurrentRow(ATTENTION)
    assert "Bevis rettet efter gennemgangen" in cells(window.pages[ATTENTION].kinds, 0)
    assert said == []


# -- what needs attention -------------------------------------------------------------------------------------

def test_what_needs_attention_opens_what_it_is_about(window, am, control, said):  # noqa: F811
    f = am.create_finding("F-1", "Not restored", due="2020-01-01")
    r = am.register_report("Test", "PENETRATION_TEST", "Case 1", expires="2020-01-01")
    window.nav.setCurrentRow(ATTENTION)
    page = window.pages[ATTENTION]
    assert cells(page.kinds, 0) == ["Finding past its deadline", "Report expired", "Report not reviewed",
                                    "Not concluded whether it works"]
    page.kinds.choose("findings_overdue")
    assert page.summary.text() == "Of 1 controls: Not assessed 1" and cells(page.items, 1) == ["Not restored"]
    for kind, index, item in (("findings_overdue", FINDINGS, f), ("reports_expired", REPORTS, r),
                              ("no_operating_evidence", CONTROLS, control)):
        window.nav.setCurrentRow(ATTENTION)
        page.kinds.choose(kind)
        page.items.setCurrentCell(0, 0)
        page.open_chosen()
        assert window.stack.currentIndex() == index and window.pages[index].table.key() == item.id
    assert said == []


def test_periods_without_proof_are_shown(window, am, said, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service, "today", lambda: dt.date(2026, 10, 5))
    c = am.create_control("L-1", "Log report", "The logs are read.", frequency="MONTHLY")
    page = window.pages[CONTROLS]
    assert "Not counted: it is not implemented anywhere yet." in shown(window, CONTROLS, c.id)
    am.add_implementation(c.id, "Portal", state="IMPLEMENTED", implemented_on="2026-02-10")
    for start, end in (("2026-05-01", "2026-05-31"), ("2026-07-01", "2026-07-20"), ("2026-09-01", "2026-09-30")):
        am.register_evidence("Report", "Case 1", period_start=start, period_end=end, control_ids=[c.id])
    am.register_evidence("Certificate", "Case 2", expires="2026-10-20", control_ids=[c.id])
    q = am.create_control("Q-1", "Restore test", "A restore is tested.", frequency="QUARTERLY")
    am.add_implementation(q.id, "Portal", state="IMPLEMENTED", implemented_on="2026-01-01")
    text = shown(window, CONTROLS, c.id)
    assert ("Portal, since 2026-02-10: no proof for 2026-02 – 2026-04, 2026-06, "
            "2026-07 in part (lacks 2026-07-21 – 2026-07-31), 2026-08") in text
    assert "Evidence expires soon: Certificate, 2026-10-20" in text and "counts for every place" not in text
    assert page.table.item(page.table.currentRow(), 4).text() == "Not assessed"         # no conclusion, and no mark
    assert "no proof for Q1 2026 – Q3 2026" in shown(window, CONTROLS, q.id)

    y = am.create_control("Y-1", "Yearly test", "The plan is tested.", frequency="YEARLY")
    am.add_implementation(y.id, "Portal", state="IMPLEMENTED", implemented_on="2026-01-01")
    assert "Y-1 Yearly test" in shown(window, CONTROLS, y.id) and said == []           # in place, and nothing missing

    h = am.create_control("H-1", "Access review", "All access is reviewed.", frequency="HALF_YEARLY")
    am.add_implementation(h.id, "Portal", state="IMPLEMENTED", implemented_on="2025-07-01")
    assert "no proof for H2 2025 – H1 2026" in shown(window, CONTROLS, h.id)

    window.nav.setCurrentRow(ATTENTION)
    board = window.pages[ATTENTION]
    board.kinds.choose("missing_periods")
    assert cells(board.items, 0) == ["L-1", "H-1", "Q-1"]
    assert cells(board.items, 2) == ["2026-02 – 2026-04, 2026-06 – 2026-08", "H2 2025 – H1 2026", "Q1 2026 – Q3 2026"]
    board.items.choose(c.id)
    board.open_chosen()
    assert window.stack.currentIndex() == CONTROLS and page.table.key() == c.id
    board.kinds.choose("evidence_expiring")
    assert cells(board.items, 1) == ["Certificate"] and cells(board.items, 2) == ["2026-10-20"] and said == []
    i18n.set_language("da")
    assert "intet bevis for 1. kvartal 2026 – 3. kvartal 2026" in shown(window, CONTROLS, q.id)
    assert "intet bevis for 2. halvår 2025 – 1. halvår 2026" in shown(window, CONTROLS, h.id)


def test_the_page_knows_every_list_of_the_overview(am):  # noqa: F811
    assert {k for k, v in am.overview().items() if isinstance(v, list)} == {x[0] for x in pages.ATTENTION}


# -- from a workbook --------------------------------------------------------------------------------------

@pytest.fixture
def page(window):
    window.nav.setCurrentRow(IMPORT)
    return window.pages[IMPORT]


def opened(page, tmp_path, content):
    file = tmp_path / "kontroller.xlsx"
    file.write_bytes(content)
    page.open_file(str(file))


def test_what_is_wrong_with_a_workbook_is_said_in_danish(am, control, said):  # noqa: F811
    i18n.set_language("da")
    rows = [[None, "No number", "Text"], [4.1, "A", "Text"], [dt.datetime(2026, 2, 4), "B", "Text"],
            ["X", "C", "Text", "Unknown", "Now and then", None, "A.8.13"], ["Y", "", "Text"], ["y", "", "Text"],
            ["Z", "Only"], ["ctl-backup-01", "", "Text"], ["W", "a" * 301, "Text"]]
    items = import_controls.plan(am, import_controls.read(book(*rows)))
    messages = [m for i in items for m in (*i.problems, *i.warnings)]
    assert len(messages) >= 11 and [m for m in messages if i18n.tr_message(m) == m] == []
    for content in (b"no", book(["a"], header=["Nothing"])):
        with pytest.raises(ValueError) as e:
            import_controls.read(content)
        assert i18n.tr_message(str(e.value)) != str(e.value)


def test_a_workbook_is_shown_and_then_stored(page, am, control, tmp_path, said):  # noqa: F811
    opened(page, tmp_path, book(BACKUP, ["K-2", "Heading"]))
    assert cells(page.table, 1) == ["Cannot be used", "Skipped"] and not page.store_button.isEnabled()
    page.framework.setText("ISO/IEC 27001:2022")
    page.framework.editingFinished.emit()
    assert cells(page.table, 1) == ["New", "Skipped"] and am.count(models.Control) == 1
    page.table.choose(2)
    assert "ISO/IEC 27001:2022:A.8.13" in page.detail.toPlainText()
    page.store_button.click()
    assert am.count(models.Control) == 2 and page.summary.text().startswith("Stored: 1 new")
    assert not page.store_button.isEnabled() and said == []


def test_changes_need_a_tick_and_a_reason_and_bad_rows_a_tick(page, am, control, tmp_path, said):  # noqa: F811
    opened(page, tmp_path, book([control.key, "", "Backed up every hour."], [None, "x", "No number"]))
    assert cells(page.table, 1) == ["Changed", "Cannot be used"] and not page.store_button.isEnabled()
    page.table.choose(2)
    assert "Now: Backed up every hour." in page.detail.toPlainText()
    page.skip_errors.setChecked(True)
    page.update_changed.setChecked(True)
    assert not page.store_button.isEnabled()
    page.reason.setText("Version 1.3")
    page.store_button.click()
    versions = am.control(control.key)["versions"]
    assert versions[-1].description == "Backed up every hour." and "Version 1.3" in versions[-1].change_reason
    assert said == []


def test_columns_that_are_not_recognised_are_chosen_by_hand(page, tmp_path, said, monkeypatch):
    opened(page, tmp_path, book(["K1", "Logs are read", "A"], header=["Our code", "What", "Who"], before=[["A list"]]))
    assert "Name the columns by hand" in said.pop() and page.columns.isEnabled() and page.items == []

    def choose(form):
        for f, h in (("key", "Our code"), ("description", "What"), ("owner", "Who")):
            form.columns[f].setCurrentIndex(form.columns[f].findData(h))
        form.accept()
        return True
    monkeypatch.setattr(dialogs.ColumnsForm, "exec", choose)
    page.columns.click()
    assert [(i.action, i.key, i.fields["owner"]) for i in page.items] == [("create", "K1", "A")] and said == []


def test_a_database_that_cannot_be_read_is_said(window, am, said, monkeypatch):  # noqa: F811
    def fail(*_):
        raise OSError("the disk is gone")
    monkeypatch.setattr(am, "statuses", fail)
    window.refresh()
    assert "the disk is gone" in said.pop() and window.pages[CONTROLS].rows == []


def test_the_command_says_what_is_missing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "x.db"))
    monkeypatch.setitem(__import__("sys").modules, "PySide6.QtWidgets", None)
    assert cli.main(["gui"]) == 1 and "needs PySide6" in capsys.readouterr().err


# -- findings from a workbook, and a report from a PDF ----------------------------------------------------

def test_a_list_of_findings_is_shown_and_then_stored(window, am, control, tmp_path, said):  # noqa: F811
    window.nav.setCurrentRow(IMPORT_FINDINGS)
    page = window.pages[IMPORT_FINDINGS]
    opened(page, tmp_path, findings_book(LEAVERS))
    assert cells(page.table, 1) == ["Cannot be used"]
    for field, text in ((page.prefix, "AUD"), (page.found_on, "1.2.2026")):
        field.setText(text)
        field.editingFinished.emit()
    assert cells(page.table, 2) == ["AUD-1"] and cells(page.table, 1) == ["New"]
    page.table.choose(2)
    assert control.key in page.detail.toPlainText() and "High" in page.detail.toPlainText()
    page.store_button.click()
    assert am.findings()[0].key == "AUD-1" and page.summary.text().startswith("Stored: 1 new")
    opened(page, tmp_path, findings_book([1, "Leavers", None, None, "Lav", "I gang", None, None, None, None]))
    page.table.choose(2)
    assert f"Now: {widgets.FINDING_STATE['IN_REMEDIATION']}" in page.detail.toPlainText()
    page.update_changed.setChecked(True)
    page.reason.setText("March")
    page.store_button.click()
    assert am.findings()[0].state == "IN_REMEDIATION" and said == []


def test_a_report_is_read_from_a_pdf_corrected_and_stored(window, am, tmp_path, said, monkeypatch):  # noqa: F811
    pytest.importorskip("pdfplumber")
    am.register_report("Old", "OTHER", "case 1", subject=SUPPLIER)
    window.nav.setCurrentRow(REPORTS)
    file = tmp_path / "r.pdf"
    file.write_bytes(soc2())

    def correct(form):
        assert form.tested.item(0).text().startswith("Unclear · page 3") and "Write which" in form.draft["notes"][0]
        form.accept()
        assert "approved copy" in said.pop() and am.count(models.AssuranceReport) == 1
        tick(form.tested, 3)
        fill(form, reference="case 7", supplier=SUPPLIER["id"], carve_outs="Example Colocation")
        return True
    monkeypatch.setattr(dialogs.ReportDraftForm, "exec", correct)
    window.pages[REPORTS].open_pdf(str(file))
    r = next(r for r in am.reports() if r.title != "Old")
    assert (r.subject["label"], r.carve_outs, len(r.exceptions)) == (SUPPLIER["label"], "Example Colocation", 3)
    assert [f.key for f in am.findings()] == ["SOC2-2025-CC6.2", "SOC2-2025-CC6.3"] and said == []
    assert "Not reviewed" in window.pages[REPORTS].text.toPlainText()
    file.write_bytes(b"no")
    window.pages[REPORTS].open_pdf(str(file))
    assert "not a PDF" in said.pop()


def test_what_is_wrong_with_a_list_or_a_draft_is_said_in_danish(am, control, said):  # noqa: F811
    i18n.set_language("da")
    rows = [[None, "A", None, None, "4", "Hm", "03/04/2026", None, "X", None], [1, "B"], [2, "C"], [2, "D"],
            [3, "E", None, None, "Lav", "Lukket"], [4, "F", None, None, "Lav", "Accepteret"],
            [5, None, None, None, "Lav"]]
    items = import_findings.plan(am, import_findings.read(findings_book(*rows)))
    p = import_report.plan(am, reviewed(reference=None, supplier={"label": "Unknown"}, extra=1, title=2))
    messages = [m for i in items for m in (*i.problems, *i.warnings)] + p.problems + p.warnings
    assert len(messages) > 20 and [m for m in messages if i18n.tr_message(m) == m] == []


def test_why_a_place_was_changed_is_asked_for_and_shown(window, am, control, said):  # noqa: F811
    page = window.pages[CONTROLS]
    i = am.add_implementation(control.id, "Portal", state="IMPLEMENTED", implemented_on="2026-02-01")
    form = dialogs.ImplementationForm(page, am, control, [i])
    form.which.setCurrentIndex(1)
    assert fill(form, state="RETIRED") is None and "Say why the state" in said.pop()
    assert fill(form, reason="Closed down").state == "RETIRED"
    text = shown(window, CONTROLS, control.id)
    assert "In place → " in text or "Implemented → " in text
    assert "Closed down" in text and said == []


# -- control objectives -------------------------------------------------------------------------------------

def test_an_objective_from_new_to_concluded(window, am, control, said):  # noqa: F811
    page = window.pages[OBJECTIVES]
    form = dialogs.ObjectiveForm(page, am)
    tick(form.controls, control.id)
    assert fill(form, key="OBJ-1", title="Restored", statement="Data can be restored.", measure="Share") is None
    assert "Give the target" in said.pop()
    assert fill(form, target="1.000,5") is None and "must be a number" in said.pop()
    o = fill(form, target="99,5", unit="%", refs="DORA:2022/2554:Art. 12", owner="Lead")
    assert o.control_ids == [control.id] and o.provisions[0]["ref"] == "Art. 12"
    text = shown(window, OBJECTIVES, o.id)
    assert "At least 99.5 %" in text and "Not assessed" in text and "CTL-BACKUP-01" in text
    assert "OBJ-1 Restored" in shown(window, CONTROLS, control.id)

    version = am.objective(o.id)["versions"][-1]
    form = dialogs.MeasurementForm(page, am, o, version)
    assert fill(form) is None and "Give what was measured" in said.pop()
    m = fill(form, value="99.7", start="2026-07-01", end="2026-09-30")
    form = dialogs.ObjectiveAssessmentForm(page, am, o, am.objective(o.id))
    assert form.measurements.ticked() == [] and form.conclusion.currentData() is None       # nothing is suggested
    assert fill(form, why="It works.") is None and "Choose the conclusion" in said.pop()
    assert fill(form, conclusion="MET") is None and "rests on measurements" in said.pop()
    tick(form.measurements, m.id)
    assert fill(form).conclusion == "MET"

    form = dialogs.TargetForm(page, am, o, version)
    assert fill(form, reason="Stricter") is None and "same as before" in said.pop()
    assert fill(form, target="99.9").number == 2
    text = shown(window, OBJECTIVES, o.id)
    assert "Concluded on an earlier target" in text and "Changed because: Stricter" in text
    assert "99.7 % · reaches the target (At least 99.5 %)" in text
    assert "look again" in cells(page.table, 4)[0]
    assert fill(dialogs.ObjectiveForm(page, am, o), owner="CISO").owner == "CISO"


def test_an_objective_is_opened_from_what_needs_attention(window, am, control):  # noqa: F811
    o = am.create_objective("OBJ-1", "Restored", "S", "M", 98)
    am.record_measurement(o.id, 90, "Ops")
    am.assess_objective(o.id, "NOT_MET", "Too low.", "Lead")
    window.nav.setCurrentRow(ATTENTION)
    page = window.pages[ATTENTION]
    page.kinds.choose("objectives_not_met")
    assert cells(page.items, 1) == ["Restored"]
    page.items.choose(o.id)
    page.open_chosen()
    assert window.stack.currentIndex() == OBJECTIVES and window.pages[OBJECTIVES].table.key() == o.id
    assert cells(window.pages[OBJECTIVES].table, 5) == ["None"]


def test_a_policy_from_new_to_in_force_and_its_exception(window, am, control, said):  # noqa: F811
    page = window.pages[POLICIES]
    form = dialogs.PolicyForm(window, am)
    tick(form.controls, control.id)
    p = fill(form, key="POL-1", title="Access", owner="Ida", requires="MFA for all", reference="case 17", by="Ida")
    text = shown(window, POLICIES, p.id)
    assert "No version is in force" in text and "Waiting for approval" in text and "case 17" in text
    assert "POL-1 Access" in shown(window, CONTROLS, control.id)
    assert [b.isEnabled() for b in page.buttons] == [True, True, True, False]              # nothing to be excepted from

    def decide(waits, **values):
        d = am.policy(p.id)
        return fill(dialogs.PolicyDecisionForm(window, am, d["policy"], d["versions"][-1]["version"], waits), **values)
    assert decide(True, decision="APPROVED", by="Ida", review="2999-01-01") is None and "own work" in said.pop()
    decide(True, decision="APPROVED", by="Bo", review="2999-01-01")
    assert "In force from" in shown(window, POLICIES, p.id) and page.buttons[3].isEnabled()
    assert fill(dialogs.PolicyVersionForm(window, am, p, am.policy(p.id)["versions"][0]["version"]),
                reason="x") is None and "same as before" in said.pop()

    form = dialogs.ExceptionForm(window, am, p.id)
    tick(form.controls, control.id)
    x = fill(form, key="EXC-1", what="No MFA", scope="Old system", why="It cannot", until="2998-01-01", by="Ida")
    text = shown(window, EXCEPTIONS, x.id)
    assert "Waiting for approval" in text and "Nothing" in text                            # what is done instead
    assert "EXC-1: No MFA" in shown(window, CONTROLS, control.id)
    assert fill(dialogs.ExceptionDecisionForm(window, am, am.exceptions()[0]), decision="APPROVED", by="Bo")
    window.pages[EXCEPTIONS].refresh()
    assert cells(window.pages[EXCEPTIONS].table, 4) == ["In force"]
    new = dialogs.ExceptionForm(window, am, renews=am.exceptions()[0]["exception"])
    assert new.controls.ticked() == [control.id] and not new.policy.isEnabled() and new.why.toPlainText() == ""
    assert fill(new, key="EXC-2", why="Still", until="2999-01-01").renews_id == x.id and said == []
    assert "EXC-1" in shown(window, EXCEPTIONS, am.exceptions()[1]["exception"].id)


def test_the_program_is_in_english_until_another_language_is_chosen(monkeypatch):
    stored = {}
    monkeypatch.setattr(i18n, "_settings", lambda: type("S", (), {"value": staticmethod(stored.get)}))
    assert i18n.stored_language() == "en"
    stored["language"] = "da"
    assert i18n.stored_language() == "da"


# -- rules --------------------------------------------------------------------------------------------------

def test_a_rule_from_new_to_kept_answers_and_new_limits(window, am, control, said):  # noqa: F811
    page = window.pages[RULES]
    form = dialogs.RuleForm(window, am)
    form.show()
    assert form.severity.isVisible() and form.controls.isVisible() and not form.objective.isVisible()
    tick(form.controls, control.id)
    r = fill(form, key="R-1", title="Patched in time", kind="FINDINGS_OPEN", severity="CRITICAL", days="14",
             fresh="31", owner="Ida")
    assert said == [] and r.key == "R-1"
    text = shown(window, RULES, r.id)
    assert "severity critical or worse has been open for more than 14 days" in text and "Answer now: Unknown" in text
    assert "nothing shows that anyone looked" in text and cells(page.table, 2) == ["Unknown"]
    page.check()
    assert len(am.rule("R-1")["checks"]) == 1 and page.count.text().startswith("1 answers kept")
    d = am.rule("R-1")
    same = dialogs.RuleForm(window, am, d["rule"], d["versions"][-1])
    fill(same, reason="x")
    assert "same as before" in said.pop()
    fill(dialogs.RuleForm(window, am, d["rule"], d["versions"][-1]), days="7", reason="Asked for")
    text = shown(window, RULES, r.id)
    assert "Earlier limits" in text and "Changed because: Asked for" in text and "Kept answers" in text
    fill(dialogs.RuleForm(window, am, d["rule"]), state="RETIRED")
    assert "why the rule is retired" in said.pop()
    fill(dialogs.RuleForm(window, am, d["rule"]), state="RETIRED", reason="Over")
    shown(window, RULES, r.id)
    assert cells(page.table, 1) == ["Patched in time (retired)"] and not page.buttons[0].isEnabled()


def test_a_rule_on_an_objective_shows_only_what_it_uses(window, am, said):  # noqa: F811
    o = am.create_objective("O-1", "Patching", "In time", "Days", 14, comparison="AT_MOST")
    form = dialogs.RuleForm(window, am)
    form.show()
    r = fill(form, key="R-2", title="On target", kind="OBJECTIVE_TARGET", objective=o.id, days="7", owner="Ida")
    assert not form.controls.isVisible() and said == []
    window.nav.setCurrentRow(ATTENTION)
    page = window.pages[ATTENTION]
    page.kinds.choose("rules_unknown")
    page.items.setCurrentCell(0, 0)
    page.open_chosen()
    assert window.nav.currentRow() == RULES and window.pages[RULES].table.key() == r.id


# -- vulnerability scans ------------------------------------------------------------------------------------

def test_a_scan_shows_what_it_does_before_it_is_stored(window, am, control, said, tmp_path):  # noqa: F811
    file = tmp_path / "scan.csv"
    file.write_text("Host;Name;Risk;CVE;First Found\nsrv-1;Old TLS;Critical;CVE-2026-1;2026-01-02\n"
                    "srv-2;<b>Bold</b>;Low;;\n", encoding="utf-8")
    form = dialogs.ScanForm(window, am)
    assert not form.save_button.isEnabled() and "Choose a file" in form.said.text()
    form.open_file(str(file))
    assert "Say which day" in form.said.text() or "Say which scan" in form.said.text()
    form.source.setEditText("Nessus")
    form.day.setText("2026-03-01")
    form.preview()
    assert "which controls" in form.said.text() and not form.save_button.isEnabled()
    tick(form.controls, control.id)
    assert form.said.text().startswith("2 new, 0 came back") and "not complete" in form.said.text()
    form.complete.setChecked(True)
    assert "1 new vulnerabilities were first found" in form.said.text() and form.save_button.isEnabled()
    form.accept()
    page = window.pages[SCANS]
    text = shown(window, SCANS, form.result_value["source_id"])
    assert [cells(page.table, i) for i in (1, 2, 5, 6)] == [["Nessus"], ["1"], ["1"], ["2026-01-02"]]
    assert "Old TLS (srv-1)" in text and "since 2026-01-02" in text and "<b>Bold</b> (srv-2)" in text
    assert "since 2026-03-01 or earlier" in text and "scan.csv (complete)" in text

    nxt = dialogs.ScanForm(window, am, page.chosen())
    assert nxt.controls.ticked() == [control.id] and nxt.source.currentText() == "Nessus"
    file.write_text("Host;Name;Risk;First Found\nsrv-1;Old TLS;Grim;03/04/2026\n", encoding="utf-8")
    nxt.open_file(str(file))
    assert "Grim" in said.pop() and not nxt.save_button.isEnabled()
    fill(dialogs.ScanSourceForm(window, am, page.shown["source"]), state="RETIRED")
    assert "why the scan source is retired" in said.pop()
    fill(dialogs.ScanSourceForm(window, am, page.shown["source"]), state="RETIRED", reason="Not used")
    shown(window, SCANS, form.result_value["source_id"])
    assert cells(page.table, 1) == ["Nessus (retired)"] and not page.buttons[0].isEnabled() and said == []


def test_a_rule_about_vulnerabilities_in_the_form(window, am, control, said):  # noqa: F811
    form = dialogs.RuleForm(window, am)
    form.show()
    tick(form.controls, control.id)
    r = fill(form, key="R-1", title="Patched", kind="VULNERABILITIES_OPEN", days="14", fresh="31", owner="Ida")
    assert "no scan is about it" in shown(window, RULES, r.id) and said == []


def test_what_a_complete_scan_lacked_is_confirmed(window, am, control, said):  # noqa: F811
    for host in ("srv-1", "srv-2"):
        file = read_scan.read(f"Host;Plugin ID;Name;Risk\n{host};1;Old TLS;High\n".encode(), "scan.csv")
        made = am.store_scan(file, "Nessus", dt.date.today(), complete=True, control_ids=[control.id])
    window.refresh()
    text = shown(window, SCANS, made["source_id"])
    page = window.pages[SCANS]
    assert "srv-1. Are they gone" in text and page.buttons[1].isEnabled()
    form = dialogs.ScanConfirmForm(page, am, page.shown["status"])
    form.reason.setText("srv-1 was taken down")
    form.save()
    window.refresh()
    assert "Are they gone" not in shown(window, SCANS, made["source_id"]) and not page.buttons[1].isEnabled()
    assert said == []
