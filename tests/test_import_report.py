"""Assurance reports from PDF (invented ones, made by pdf_maker): what is read, what a person must say, and what is
stored."""

import json

import pytest
from coremesh.errors import ValidationError
from pdf_maker import make_pdf
from test_assurance import SUPPLIER, am  # noqa: F401

from assurancemesh import cli, report_pdf
from assurancemesh import import_report as imp

W = (40, 150, 150, 150)
HEAD = ["No.", "Control activity", "Tests performed", "Results of tests"]


@pytest.fixture
def pdfs():
    pytest.importorskip("pdfplumber")


def soc2():
    return make_pdf([
        ["SOC 2 Type II Report on Cloud Hosting", "Independent Service Auditor's Report",
         "for the period January 1, 2025 to December 31, 2025", "Complementary User Entity Controls ........ 3",
         "In our opinion, in all material respects, except for the matter described, it was suitable.",
         "Example & Partners LLP", "The carve-out method was used."],
        ["Control objective 1: Logical access is restricted",
         ("table", [HEAD, ["CC6.1", "Access is approved", "A sample of 25 requests", "No exceptions noted."],
                    ["CC6.2", "Leavers are removed", "A sample of 40 leavers", "2 of 40 leavers kept access."],
                    ["", "", "Inspected the procedure", "Exception: it was not updated."]], W)],
        [("table", [["CC6.3", "Reviews of access", "Inspected 4 reviews", "One review was late."]], W),
         "Complementary User Entity Controls", "User entities are responsible for:",
         "1. Approving the access of their own users", "and removing it when they leave.",
         "2. Reviewing the reports they receive.", "Section V Other Information", "1. Not one of them."]])


def reviewed(**changes):
    return {"format": report_pdf.FORMAT, "version": 1, "title": "SOC 2 Cloud Hosting", "kind": "SOC_2",
            "report_type": "TYPE_2", "opinion": "QUALIFIED", "reference": "case 7", "issued": "2026-01-31",
            "supplier": {"id": SUPPLIER["id"], "label": SUPPLIER["label"]}, "period_start": "2025-01-01",
            "period_end": "2025-12-31", "finding_prefix": "SOC2-2025", "source": {"filename": "r.pdf", "sha256": "ab"},
            "tested_controls": [
                {"reference": "CC6.1", "control": "Access is approved", "result": "Fine.", "deviation": False},
                {"reference": "CC6.2", "control": "Leavers are removed", "test": "40 leavers",
                 "result": "2 of 40 kept access.", "response": "Fixed.", "deviation": True},
                {"reference": "CC6.2", "control": "Leavers are removed", "result": "Procedure old.", "deviation": True},
                {"reference": "CC6.3", "control": "Reviews", "result": "Late.", "deviation": None}], **changes}


def test_an_english_report_becomes_a_draft(pdfs):
    d = report_pdf.extract(soc2(), r"C:\r\soc.pdf")
    assert (d["kind"], d["report_type"], d["period_start"], d["period_end"]) == (
        "SOC_2", "TYPE_2", "2025-01-01", "2025-12-31")
    assert (d["opinion"], d["issuer"], d["finding_prefix"]) == ("QUALIFIED", "Example & Partners", "SOC2-2025")
    assert [(c["reference"], c["deviation"], c["page"]) for c in d["tested_controls"]] == [
        ("CC6.1", False, 2), ("CC6.2", True, 2), ("CC6.2", True, 2), ("CC6.3", None, 3)]
    assert d["user_entity_controls"] == ["Approving the access of their own users and removing it when they leave.",
                                         "Reviewing the reports they receive."]
    assert d["found"]["opinion"] == {"page": 1, "sure": False} and d["source"]["filename"] == "soc.pdf"
    assert d["reference"] is None and d["carve_outs"] is None and any("Write which" in n for n in d["notes"])


def test_a_danish_report_becomes_a_draft(pdfs):
    d = report_pdf.extract(make_pdf([
        ["ISAE 3402 type 2-erklæring om generelle it-kontroller", "i perioden fra 1. januar 2025 til 31. december 2025",
         "Det er vores opfattelse, at kontrollerne har fungeret effektivt.",
         "Eksempel Revision Statsautoriseret Revisionspartnerselskab",
         ("table", [["Nr.", "Kontrolaktivitet", "Revisors test", "Resultat af test"],
                    ["A.5.15", "Adgang godkendes", "Stikprøve på 20", "Ingen afvigelser konstateret."],
                    ["A.8.8", "Rettelser", "Stikprøve på 10", "1 ud af 10 var forsinket."]], W)]]))
    assert (d["kind"], d["report_type"], d["opinion"], d["period_end"]) == (
        "ISAE_3402", "TYPE_2", "UNQUALIFIED", "2025-12-31")
    assert "Eksempel Revision" in d["issuer"] and [c["deviation"] for c in d["tested_controls"]] == [False, True]


@pytest.mark.parametrize("result, expected", [
    ("No exceptions noted.", False), ("No exceptions were noted", False), ("0 of 25 failed", False),
    ("No exceptions noted, except for 2 of 25 requests.", True), ("No deviations noted; however, one was late.", None),
    ("Ingen afvigelser, dog var en forsinket", None), ("3 ud af 25 manglede", True), ("Deviation noted.", True),
    ("No exceptions noted, though one was late.", None), ("Ingen afvigelser ud over en forsinket.", None),
    ("No exceptions or deviations were noted.", False), ("One review was late.", None), ("", None), (None, None)])
def test_only_a_clear_result_is_read_as_one(result, expected):
    assert report_pdf.deviates(result) is expected


@pytest.mark.parametrize("text, opinion", [
    ("We have issued an unqualified opinion.", "UNQUALIFIED"), ("Basis for qualified opinion", "QUALIFIED"),
    ("Efter vores opfattelse var de effektive fra 1. januar til 31. december 2025, bortset fra ét forhold.",
     "QUALIFIED"), ("Except for the matter above, in our opinion it was suitable.", "QUALIFIED"),
    ("In our opinion it was suitable. We do not express an opinion on Section V.", "UNQUALIFIED"),
    ("Efter vores opfattelse er den dækkende. Vi afstår fra at udtrykke en konklusion om afsnit 5.", "UNQUALIFIED"),
    ("Efter vores opfattelse var materialet for lidt. Grundlag for manglende konklusion", "DISCLAIMER"),
    ("Vi udtrykker derfor ingen konklusion.", "DISCLAIMER"),
    ("Accordingly, we do not express an opinion.", "DISCLAIMER"), ("Disclaimer of opinion", "DISCLAIMER"),
    ("In our opinion it was suitable. Tested except for the last month.", "UNQUALIFIED")])
def test_an_unqualified_opinion_is_not_read_as_a_qualified_one(pdfs, text, opinion):
    assert report_pdf.extract(make_pdf([[text]]))["opinion"] == opinion


@pytest.mark.parametrize("text", [
    "In our opinion it was suitable. We do not express an opinion on Section V.",
    "Efter vores opfattelse er den dækkende. Vi udtrykker ingen konklusion om afsnit 5."])
def test_a_part_without_an_opinion_is_for_a_person_to_check(pdfs, text):
    d = report_pdf.extract(make_pdf([[text]]))
    assert d["opinion"] == "UNQUALIFIED" and d["found"]["opinion"] == {"page": 1, "sure": False}
    assert any("no opinion on something (page 1)" in n for n in d["notes"])


def test_what_is_not_found_is_empty_and_said(pdfs):
    d = report_pdf.extract(make_pdf([["A letter about nothing"]]))
    assert [d[k] for k in ("kind", "report_type", "opinion", "issuer", "period_end", "finding_prefix")] == [None] * 6
    assert len(d["notes"]) == 5


def test_what_is_not_a_readable_pdf_is_refused(pdfs, monkeypatch):
    for content, said in ((b"PK", "not a PDF"), (b"%PDF-1.4 broken", "cannot be read"), (make_pdf([[]]), "no text")):
        with pytest.raises(ValidationError, match=said):
            report_pdf.extract(content)
    monkeypatch.setattr(report_pdf, "MAX_PAGES", 2)
    with pytest.raises(ValidationError, match="more than 2 pages"):
        report_pdf.extract(soc2())


def test_the_reader_can_be_stopped(pdfs):
    seen = []

    def progress(done, total):
        seen.append((done, total))
        if done == 1:
            raise InterruptedError
    with pytest.raises(InterruptedError):
        report_pdf.extract(soc2(), progress=progress)
    assert seen == [(0, 3), (1, 3)]


def test_a_reviewed_draft_is_stored_with_its_findings(am):  # noqa: F811
    p = imp.plan(am, reviewed())
    assert p.problems == [] and am.reports() == [] and "CC6.3" in p.warnings[0] and "reservation" in p.warnings[1]
    assert imp.apply(am, reviewed())["findings"] == 1
    r, f = am.reports()[0], am.findings()[0]
    assert (r.opinion, r.reviewed_by, r.subject["label"], len(r.exceptions)) == (
        "QUALIFIED", None, SUPPLIER["label"], 2)
    assert "Management's response: Fixed." in r.exceptions[0]["text"]
    assert (f.key, f.report_id, f.source, str(f.found_on)) == ("SOC2-2025-CC6.2", r.id, "ASSURANCE_REPORT",
                                                               "2026-01-31")
    assert "2 of 40" in f.description and "Procedure old." in f.description
    with pytest.raises(ValidationError, match="here already"):
        imp.apply(am, reviewed(finding_prefix="OTHER"))
    assert "another finding_prefix" in imp.plan(am, reviewed(title="Other")).problems[0]
    assert am.verify_audit()["ok"] and len(am.reports()) == 1


def test_the_supplier_is_known_by_name_once_it_is_here(am):  # noqa: F811
    only_name = {"label": SUPPLIER["label"].upper()}
    assert "its id" in imp.plan(am, reviewed(supplier=only_name)).problems[0]
    imp.apply(am, reviewed())
    p = imp.plan(am, reviewed(supplier=only_name, title="Next", finding_prefix="B"))
    assert p.problems == [] and p.fields["subject"]["id"] == SUPPLIER["id"]
    assert "RiskMesh" in imp.plan(am, reviewed(supplier=None, title="N", finding_prefix=None)).warnings[0]


@pytest.mark.parametrize("changes, said", [
    ({"reference": None}, "approved copy"), ({"opinion": None}, "opinion"), ({"kind": None}, "what kind"),
    ({"kind": "ISO"}, "must be one of"), ({"period_end": "31/12"}, "must be a date"), ({"title": 4}, "must be text"),
    ({"report_type": None}, "type 1"), ({"period_start": None}, "covers a period"), ({"extra": 1}, "unknown fields"),
    ({"tested_controls": [{"deviation": "yes"}]}, "true, false or null"),
    ({"tested_controls": {"a": 1}}, "must be a list"),
    ({"tested_controls": [{"deviation": True}]}, "not what it was"), ({"user_entity_controls": [1]}, "must be a list")])
def test_a_draft_that_is_not_complete_is_not_stored(am, changes, said):  # noqa: F811
    assert any(said in x for x in imp.plan(am, reviewed(**changes)).problems)
    with pytest.raises(ValidationError, match="nothing was written"):
        imp.apply(am, reviewed(**changes))
    assert am.reports() == [] and am.findings() == []


def test_only_a_draft_is_read():
    for content in (b"no", b"\xff\xfe", b"[]", b'{"format": "other"}'):
        with pytest.raises(ValidationError):
            imp.read_draft(content)


def test_the_commands_read_check_and_store(pdfs, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "x.db"))
    pdf, draft = tmp_path / "r.pdf", tmp_path / "draft.json"
    pdf.write_bytes(soc2())
    read = ["report", "read", str(pdf), "--out", str(draft)]
    assert cli.main(read) == 0
    out = capsys.readouterr().out
    assert "page 1, check it" in out and "4 tested controls, 2 with an exception" in out
    assert cli.main(read) == 1 and not (tmp_path / "x.db").exists()          # not written over, and no database
    assert cli.main(["report", "import", str(draft)]) == 1 and "approved copy" in capsys.readouterr().out
    data = json.loads(draft.read_text(encoding="utf-8"))
    draft.write_text(json.dumps({**data, "reference": "case 7"}), encoding="utf-8")
    assert [cli.main(["report", "import", str(draft), *more]) for more in ([], ["--apply"])] == [0, 0]
    assert '"exceptions": 2' in capsys.readouterr().out
    assert cli.main(["report", "list"]) == 0 and "SOC_2" in capsys.readouterr().out
