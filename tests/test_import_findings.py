"""Findings from a workbook: what is recognised, what a list cannot decide, and its next edition.
Invented data only."""

import datetime as dt
import io

import pytest
from coremesh.errors import ValidationError
from openpyxl import Workbook
from openpyxl.styles import PatternFill
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli, models
from assurancemesh import import_findings as imp

HEADER = ["Nr.", "Fund", "Beskrivelse", "Anbefaling", "Alvorlighed", "Status", "Frist", "Example Ansvarlig",
          "Kontrolreference", "Revisor"]
LEAVERS = [1, "Leavers keep access", "2 of 40 kept it.", "Remove it the same day", "Høj", "Åben", "31.3.2026",
           "IT", "A.8.13", "NN"]
GREY = PatternFill("solid", fgColor="FFD9D9D9")


def book(*rows, header=HEADER, before=(), grey=()):
    wb = Workbook()
    ws = wb.active
    for r in [*before, header, *rows]:
        ws.append(r)
    for n in grey:
        for c in ws[n]:
            c.fill = GREY
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


OPTIONS = {"prefix": "AUD-2026", "found_on": "2026-02-01"}


def plan(am, *rows, options=OPTIONS, **kw):  # noqa: F811
    return imp.plan(am, imp.read(book(*rows, **kw)), **options)


def apply(am, *rows, grey=(), **kw):  # noqa: F811
    return imp.apply(am, imp.read(book(*rows, grey=grey), "fund.xlsx"), **{**OPTIONS, **kw})


def row(number, title="Something", state=None, **kw):
    out = [number, title, None, None, "Lav", state, None, None, None, None]
    for i, value in kw.items():
        out[HEADER.index(i)] = value
    return out


def test_a_danish_list_below_a_title_is_read(am, control):  # noqa: F811
    sheet = imp.read(book(LEAVERS, before=[["Revision 2026"], []]), r"C:\r\fund.xlsx")
    assert (sheet.header_row, sheet.filename, sheet.unused) == (3, "fund.xlsx", ["Revisor"])
    item, = imp.plan(am, sheet, **OPTIONS)
    assert (item.action, item.key, item.problems, item.warnings) == ("create", "AUD-2026-1", [], [])
    assert item.fields == {
        "title": "Leavers keep access", "description": "2 of 40 kept it.\n\nRecommendation: Remove it the same day",
        "severity": "HIGH", "state": "OPEN", "due": dt.date(2026, 3, 31), "owner": "IT", "control_id": control.id,
        "found_on": dt.date(2026, 2, 1), "source": "EXTERNAL_AUDIT"}
    assert am.findings() == []


def test_it_is_stored_and_the_same_list_again_changes_nothing(am, control):  # noqa: F811
    assert apply(am, LEAVERS)["created"] == 1
    f, = am.findings()
    assert (f.key, f.severity, f.state, f.control_id) == ("AUD-2026-1", "HIGH", "OPEN", control.id)
    assert apply(am, LEAVERS) == {"created": 0, "changed": 0, "not_changed": 0, "same": 1, "left_out": 0}
    assert am.verify_audit()["ok"]


def test_a_bare_number_or_none_needs_a_prefix(am):  # noqa: F811
    bare = {"found_on": "2026-02-01"}
    assert ["give a prefix" in i.problems[0] for i in plan(am, row(1), row(None), options=bare)] == [True, True]
    assert plan(am, row("F-7"), options=bare)[0].problems == []


def test_rows_without_a_number_get_one_and_keep_it(am):  # noqa: F811
    apply(am, row(1, "A"), row(None, "B"), row(None, "C"))
    assert {f.title: f.key for f in am.findings()} == {"A": "AUD-2026-1", "B": "AUD-2026-2", "C": "AUD-2026-3"}
    assert [(i.key, i.action) for i in plan(am, row(None, "New"), row(None, "C"), row(1, "A"))] == [
        ("AUD-2026-4", "create"), ("AUD-2026-3", "same"), ("AUD-2026-1", "same")]


def test_closed_in_the_list_is_remedied_here_until_there_is_evidence(am):  # noqa: F811
    items = plan(am, row(1, state="Lukket"), row(2, state="Åben"), row(3, state="Accepteret"), row(4), grey=(3, 5))
    assert [i.fields["state"] for i in items] == ["REMEDIATED", "REMEDIATED", "OPEN", "REMEDIATED"]
    assert "names the evidence" in items[0].warnings[0] and "grey" in items[1].warnings[0]
    assert "who accepted it" in items[2].warnings[0]
    kept = plan(am, row(2, state="Åben"), grey=(2,), options={**OPTIONS, "grey_is_closed": False})
    assert kept[0].fields["state"] == "OPEN"


def test_a_list_takes_a_finding_forward_and_never_back(am):  # noqa: F811
    apply(am, row(1, state="Åben"), row(2, state="Åben"), row(3, state="Åben"))
    _, two, three = am.findings()
    e = am.register_evidence("Access review", "case 1")
    am.set_finding_state(two.id, "CLOSED", evidence_ids=[e.id])
    am.set_finding_state(three.id, "RISK_ACCEPTED", acceptance={
        "decided_by": "CISO", "decided_on": "2026-02-01", "until": "2026-12-31", "justification": "Small"})
    items = plan(am, row(1, state="I gang"), row(2, "Other", state="Åben"), row(3, state="Accepteret"))
    assert items[0].changes == {"state": ("OPEN", "IN_REMEDIATION")}
    assert (items[1].action, items[1].changes) == ("same", {})
    assert "closed here" in items[1].warnings[1] and "kept" in items[1].warnings[0]
    assert (items[2].action, items[2].warnings) == ("same", [])
    assert plan(am, row(2, state="Lukket"))[0].warnings == []
    with pytest.raises(ValidationError, match="why the findings change"):
        apply(am, row(1, state="I gang"), update=True)
    assert apply(am, row(1, state="I gang"))["not_changed"] == 1
    assert apply(am, row(1, "New words", state="I gang"), update=True, reason="March")["changed"] == 1
    f = am.findings()[0]
    assert (f.state, f.title) == ("IN_REMEDIATION", "New words")


def test_what_is_not_clear_is_said_and_not_guessed(am, control):  # noqa: F811
    items = plan(am, row(1, Alvorlighed="4", Frist="03/04/2026", Kontrolreference="A.9.9"), row(2), row(2),
                 [4, None, None, "x"] + [None] * 6, [None, None, None, None, "Lav"] + [None] * 5)
    assert len(items[0].warnings) == 4 and items[0].fields["severity"] == "MEDIUM" and "due" not in items[0].fields
    assert items[0].fields["description"] == "Control: A.9.9"
    assert [i.action for i in items] == ["create", "error", "error", "create", "skip"]
    assert "give the date of the list" in plan(am, row(1), options={"prefix": "A"})[0].problems[0]
    with pytest.raises(ValidationError, match="nothing was written"):
        apply(am, row(1), row(2), row(2))
    assert am.findings() == [] and apply(am, row(1), row(2), row(2), skip_errors=True)["created"] == 1


@pytest.mark.parametrize("text", ["ctl-backup-01", "Backup of customer data", "A.8.13", "8.13", "ISO 27001 A.8.13",
                                  "ISO/IEC 27001:2022 A.8.13"])
def test_a_control_is_found_by_number_title_or_reference(am, control, text):  # noqa: F811
    assert plan(am, row(1, Kontrolreference=text))[0].fields["control_id"] == control.id


def test_a_reference_that_several_controls_have_is_not_chosen(am, control):  # noqa: F811
    am.create_control("K2", "Restore", "Restores are tested.", framework_refs=control.framework_refs)
    am.create_control("K3", "Logs", "Kept.", framework_refs=[{"framework": "CIS Controls", "version": "8",
                                                              "ref": "8.2"}])
    items = plan(am, row(1, Kontrolreference="A.8.13"), row(2, Kontrolreference="A.8.2"))
    assert "any of CTL-BACKUP-01, K2" in items[0].warnings[0] and "control_id" not in items[1].fields


def test_findings_belong_to_their_report(am):  # noqa: F811
    r = am.register_report("SOC 2", "SOC_2", "case 2", report_type="TYPE_2", period_start="2025-01-01",
                           period_end="2025-12-31")
    apply(am, row(1))
    assert "another place" in plan(am, row(1), options={**OPTIONS, "report": r.id})[0].problems[0]
    apply(am, row(1), prefix="SOC", report=r.id, source="ASSURANCE_REPORT")
    f = am.findings()[1]
    assert (f.key, f.report_id, f.source) == ("SOC-1", r.id, "ASSURANCE_REPORT")


def test_a_sheet_that_is_not_a_list_of_findings_is_refused():
    with pytest.raises(ValidationError, match="Name the columns by hand"):
        imp.read(book(["x"], header=["Fund"]))
    assert imp.read(book(["K1", "Late"], header=["Kode", "Hvad"]), columns={"key": "Kode", "title": "Hvad"}).rows


def test_the_command_shows_first_and_then_stores(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "x.db"))
    file = tmp_path / "fund.xlsx"
    file.write_bytes(book(LEAVERS))
    command = ["finding", "import", str(file), "--prefix", "AUD-2026", "--found-on", "2026-02-01"]
    assert cli.main(command) == 0
    out = capsys.readouterr()
    assert "AUD-2026-1" in out.out and "Nothing written" in out.err
    assert cli.main([*command, "--apply"]) == 0 and '"created": 1' in capsys.readouterr().out
    assert cli.main(["finding", "list"]) == 0 and "AUD-2026-1" in capsys.readouterr().out
    assert models.FINDING_STATES[0] == "OPEN"
