"""Controls from a workbook: what is recognised, what is refused, and what a later edition changes.
Invented data only."""

import datetime as dt
import io

import pytest
from coremesh.errors import PermissionDenied, ValidationError
from openpyxl import Workbook
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli, models
from assurancemesh import import_controls as imp

HEADER = ["Kontrol nr.", "Titel", "Beskrivelse", "Kontroltype", "Frekvens", "Ansvarlig", "ISO 27001", "Status"]
BACKUP = ["K-1", "Backup", "Drift tager backup hver nat.", "Forebyggende", "Dagligt", "Drift", "A.8.13", "Effektiv"]
ISO = "ISO/IEC 27001:2022"


def book(*rows, header=HEADER, before=(), title="Kontroller"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    for r in [*before, header, *rows]:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def plan(am, *rows, framework=ISO, **kw):  # noqa: F811
    return imp.plan(am, imp.read(book(*rows, **kw)), framework=framework)


def apply(am, *rows, framework=ISO, **kw):  # noqa: F811
    return imp.apply(am, imp.read(book(*rows), "kontroller.xlsx"), framework=framework, **kw)


def test_danish_headers_below_a_title_are_found_and_the_rest_is_named():
    sheet = imp.read(book(BACKUP, before=[["Katalog"], []]), r"C:\k\liste.xlsx")
    assert (sheet.header_row, sheet.filename, sheet.unused) == (3, "liste.xlsx", ["Status"])
    assert sheet.columns["key"] == "Kontrol nr." and sheet.columns["references"] == "ISO 27001"
    assert sheet.rows[0].number == 4


@pytest.mark.parametrize("header, title, description", [
    (["Nr", "Kontrol", "Beskrivelse"], "Kontrol", "Beskrivelse"), (["Nr", "Titel", "Kontrol"], "Titel", "Kontrol"),
    (["ID", "Control name", "Control activity"], "Control name", "Control activity"),
    (["Nr", "Kontrol"], None, "Kontrol")])
def test_the_word_control_is_the_title_or_what_it_does(header, title, description):
    columns = imp.read(book(["K-1", "a", "b"], header=header)).columns
    assert (columns.get("title"), columns["description"]) == (title, description)


@pytest.mark.parametrize("word", ["Halvårlig", "halvårligt", "Hvert halve år", "Semi-annually", "HALF_YEARLY"])
def test_a_half_yearly_control_is_recognised(am, word):  # noqa: F811
    apply(am, [*BACKUP[:4], word, *BACKUP[5:]])
    assert am.controls()[0].frequency == "HALF_YEARLY"


def test_a_plan_writes_nothing_and_apply_concludes_nothing(am):  # noqa: F811
    assert [(i.action, i.key, i.problems, i.warnings) for i in plan(am, BACKUP)] == [("create", "K-1", [], [])]
    assert am.count(models.Control) == 0
    assert apply(am, BACKUP)["created"] == 1
    c = am.control("K-1")["control"]
    assert (c.title, c.kind, c.frequency, c.owner) == ("Backup", "PREVENTIVE", "DAILY", "Drift")
    assert c.framework_refs == [{"framework": "ISO/IEC 27001", "version": "2022", "ref": "A.8.13"}]
    assert {d["conclusion"] for d in am.status("K-1")["dimensions"].values()} == {"NOT_ASSESSED"}
    event = next(e for e in am.audit_log() if e["action"] == "IMPORT")
    assert event["changes"]["file"] == "kontroller.xlsx" and len(event["changes"]["sha256"]) == 64
    assert am.verify_audit()["ok"]


def test_references_say_their_framework_or_are_given_one(am):  # noqa: F811
    row = ["K-1", "T", "Text", None, None, None, "A.8.13, A.8.14\nCIS Controls:8:11.2; A.8.13"]
    refs = plan(am, row)[0].fields["framework_refs"]
    assert [(r["framework"], r["version"], r["ref"]) for r in refs] == [
        ("ISO/IEC 27001", "2022", "A.8.13"), ("ISO/IEC 27001", "2022", "A.8.14"), ("CIS Controls", "8", "11.2")]
    item = plan(am, row, framework=None)[0]
    assert item.action == "error" and len(item.problems) == 2 and "give the framework" in item.problems[0]
    with pytest.raises(ValidationError, match="with its version"):
        plan(am, row, framework="ISO/IEC 27001")


def test_what_excel_has_changed_or_is_not_known_is_said(am):  # noqa: F811
    date, number, words = plan(am, [dt.datetime(2026, 2, 4), "A", "Text"], [4.1, "B", "Text"],
                               ["K-3", "C", "Text", "Magisk", "Af og til"])
    assert date.action == "error" and "made the number a date" in date.problems[0]
    assert (number.action, number.key) == ("create", "4.1") and "drops a last 0" in number.warnings[0]
    assert words.action == "create" and len(words.warnings) == 2 and "kind" not in words.fields


def test_rows_that_cannot_be_used_stop_everything_unless_left_out(am, control):  # noqa: F811
    rows = (BACKUP, ["K-2", "a", "Text"], ["k-2", "b", "Text"], [None, "c", "Text"], ["K-4", "Heading"],
            [control.key.lower(), "d", "Text"])
    assert [i.action for i in plan(am, *rows)] == ["create", "error", "error", "error", "skip", "error"]
    with pytest.raises(ValidationError, match="4 rows cannot be used, and nothing was written"):
        apply(am, *rows)
    assert am.count(models.Control) == 1
    result = apply(am, *rows, skip_errors=True)
    assert (result["created"], result["left_out"], am.count(models.Control)) == (1, 5, 2)


def test_a_new_edition_makes_new_versions_only_when_asked(am):  # noqa: F811
    apply(am, BACKUP)
    am.assess("K-1", "DESIGN", "EFFECTIVE", "Covers all.", "Lead")
    assert plan(am, BACKUP)[0].action == "same"
    new = ["K-1", None, "Drift tager backup hver time.", None, None, "Platform"]
    assert set(plan(am, new)[0].changes) == {"description", "owner"}
    assert apply(am, new)["not_changed"] == 1 and len(am.control("K-1")["versions"]) == 1
    with pytest.raises(ValidationError, match="Say why"):
        apply(am, new, update=True)
    result = apply(am, new, update=True, reason="Version 1.3")
    assert (result["changed"], result["new_versions"]) == (1, 1)
    found = am.control("K-1")
    c = found["control"]
    assert (c.owner, c.title, c.kind) == ("Platform", "Backup", "PREVENTIVE")
    assert "Version 1.3 (kontroller.xlsx" in found["versions"][-1].change_reason
    assert am.status("K-1")["dimensions"]["DESIGN"]["conclusion"] == "EFFECTIVE"
    apply(am, ["K-1", None, "Drift tager backup hver time.", None, None, "Drift"], update=True, reason="Owner")
    assert len(am.control("K-1")["versions"]) == 2


def test_columns_by_hand_and_what_is_wrong_with_them(am):  # noqa: F811
    content = book(["K1", "Logs are read", "A"], header=["Our code", "What", "Who"])
    with pytest.raises(ValidationError, match="Name the columns by hand"):
        imp.read(content)
    by_hand = {"key": "Our code", "description": "What"}
    assert imp.read(content, columns=by_hand).rows[0].values == {"key": "K1", "description": "Logs are read"}
    assert imp.headers(content) == {"Kontroller": ["Our code", "What", "Who"]}
    with pytest.raises(ValidationError, match="has no column for owner='Boss'"):
        imp.read(content, columns={**by_hand, "owner": "Boss"})
    with pytest.raises(ValidationError, match="Unknown column fields"):
        imp.read(content, columns={"color": "What"})
    with pytest.raises(ValidationError, match="no sheet called 'Other'"):
        imp.read(content, sheet="Other")
    with pytest.raises(ValidationError, match="could not be used"):
        imp.read(b"not a workbook")


def test_a_viewer_cannot_import(am):  # noqa: F811
    am.act_as("reader", role="viewer")
    with pytest.raises(PermissionDenied):
        apply(am, BACKUP)


def test_the_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "am.db"))
    file = tmp_path / "kontroller.xlsx"
    file.write_bytes(book(BACKUP, ["K-2", "Log", "Logs kept.", "Magisk"]))
    command = ["control", "import", str(file), "--framework", ISO]
    assert cli.main(command) == 0
    shown = capsys.readouterr()
    assert "not read: 'Status'" in shown.out and "2 new, 0 changed" in shown.out
    assert "note: the kind 'Magisk'" in shown.out and "Nothing written" in shown.err
    assert cli.main([*command, "--apply"]) == 0
    assert cli.main(command) == 0 and "0 new, 0 changed, 2 the same" in capsys.readouterr().out
    assert cli.main([*command, "--column", "key"]) == 1 and "FIELD=HEADER" in capsys.readouterr().err
    assert cli.main(["control", "import", str(tmp_path / "none.xlsx")]) == 1
