"""Backup and restore, a database from an earlier version, and the status of each implementation."""

import sqlite3

import pytest
from coremesh.errors import AuthenticationError, ConflictError, ValidationError
from sqlalchemy import text

from assurancemesh import cli, db, models
from assurancemesh.service import AssuranceMesh


def service(path):
    return AssuranceMesh(db.open_database(f"sqlite:///{path}"), actor="tester")


@pytest.fixture
def am(tmp_path):
    return service(tmp_path / "am.db")


def test_a_backup_brings_everything_back_and_no_revoked_token(am, tmp_path):
    am.create_control("C-1", "Backup", "Daily.")
    token = am.create_token("contractmesh", "viewer")
    made = am.backup(str(tmp_path / "b" / "one.db"))
    with pytest.raises(ConflictError, match="never replaces"):
        am.backup(made["file"])
    am.revoke_token("contractmesh")
    am.create_control("C-2", "Added later", "x")
    with pytest.raises(ConflictError, match="--replace"):
        am.restore(made["file"])
    out = am.restore(made["file"], replace=True)
    assert [c.key for c in am.controls()] == ["C-1"] and out["tokens_revoked"] == 1
    with pytest.raises(AuthenticationError):
        am.resolve_token(token)
    assert am.verify_audit()["ok"]
    assert [c.key for c in service(out["previous_kept_as"]).controls()] == ["C-1", "C-2"]


def test_a_changed_or_foreign_file_is_not_restored(am, tmp_path):
    am.create_control("C-1", "Backup", "Daily.")
    made = am.backup(str(tmp_path / "one.db"))["file"]
    with sqlite3.connect(made) as c:
        c.execute("UPDATE audit_log SET actor = 'someone else'")
    c.close()
    with pytest.raises(ValidationError, match="audit log"):
        am.restore(made, replace=True)
    (tmp_path / "text.db").write_text("not a database at all" * 100)
    with pytest.raises(ValidationError, match="not a SQLite"):
        am.restore(str(tmp_path / "text.db"), replace=True)
    sqlite3.connect(tmp_path / "empty.db").close()
    with pytest.raises(ValidationError, match="not a database of this program"):
        am.restore(str(tmp_path / "empty.db"), replace=True)
    assert [c.key for c in am.controls()] == ["C-1"]


def test_a_database_in_use_is_not_overwritten(am, tmp_path):
    am.create_control("C-1", "Backup", "Daily.")
    made = am.backup(str(tmp_path / "one.db"))["file"]
    other = sqlite3.connect(tmp_path / "am.db")
    other.execute("BEGIN")
    other.execute("SELECT * FROM controls").fetchall()
    try:
        with pytest.raises(ConflictError, match="in use"):
            am.restore(made, replace=True)
    finally:
        other.close()


def test_the_command_line_backs_up_and_restores(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "a.db"))
    assert cli.main(["control", "add", "C-1", "Backup", "--description", "Daily."]) == 0
    assert cli.main(["export", "--danish-excel", "--out", str(tmp_path / "da.csv")]) == 0
    assert "C-1;Backup;" in (tmp_path / "da.csv").read_text("utf-8-sig")
    assert cli.main(["backup", str(tmp_path / "copy.db")]) == 0
    monkeypatch.setenv("ASSURANCEMESH_DB", str(tmp_path / "new.db"))
    assert cli.main(["restore", str(tmp_path / "copy.db")]) == 0
    capsys.readouterr()
    assert cli.main(["control", "list"]) == 0
    assert "C-1" in capsys.readouterr().out


def test_a_database_from_0_1_gets_the_new_columns(am, tmp_path):
    c = am.create_control("C-1", "Backup", "Daily.")
    i = am.add_implementation("C-1", "Platform", owner="Ann")
    with sqlite3.connect(tmp_path / "am.db") as raw:
        for column in ("environment", "function", "operator", "assessor"):
            raw.execute(f'ALTER TABLE implementations DROP COLUMN "{column}"')
    raw.close()
    again = service(tmp_path / "am.db")
    again.update_implementation(i.id, operator="Operations", assessor="Internal audit", environment="Production")
    kept = again.control(c.id)["implementations"][0]
    assert (kept.owner, kept.operator, kept.assessor) == ("Ann", "Operations", "Internal audit")


def test_each_implementation_has_its_own_status(am):
    am.create_control("C-1", "Backup", "Daily.")
    a = am.add_implementation("C-1", "Platform A", state="IMPLEMENTED")
    b = am.add_implementation("C-1", "Platform B", state="IMPLEMENTED")
    am.assess("C-1", "IMPLEMENTATION", "INEFFECTIVE", "Not configured.", "Lead", implementation_id=a.id)
    am.assess("C-1", "IMPLEMENTATION", "EFFECTIVE", "In place.", "Lead", implementation_id=b.id)
    am.create_finding("F-1", "A is not backed up", control_id=am.controls()[0].id, implementation_id=a.id)
    st = am.status("C-1")
    now = st["dimensions"]["IMPLEMENTATION"]      # the one that works, assessed last, does not hide the other
    assert (now["conclusion"], now["implementation_id"], now["not_assessed_in"]) == ("INEFFECTIVE", a.id, [])
    assert [x["key"] for x in am.overview()["ineffective"]] == ["C-1"]
    assert am.export_rows()[0]["implementation"] == "INEFFECTIVE"
    assert [(x["scope"], x["dimensions"]["IMPLEMENTATION"]["conclusion"], x["open_findings"])
            for x in st["implementations"]] == [("Platform A", "INEFFECTIVE", 1), ("Platform B", "EFFECTIVE", 0)]


def test_a_control_in_several_places_is_as_its_worst_place(am):
    am.create_control("C-1", "Backup", "Daily.")
    a, b, c = (am.add_implementation("C-1", x, state="IMPLEMENTED") for x in ("A", "B", "C"))

    def assess(conclusion, place=None, **more):
        am.assess("C-1", "DESIGN", conclusion, "Looked at.", "Lead", implementation_id=place and place.id, **more)

    def now():
        x = am.status("C-1")["dimensions"]["DESIGN"]
        return x["conclusion"], x.get("not_assessed_in")
    assert now() == ("NOT_ASSESSED", None)
    assess("INEFFECTIVE", a, review_by="2020-01-01")
    assess("EFFECTIVE", b)
    assert now() == ("INEFFECTIVE", ["C"])
    am.record_test("C-1", "INSPECTION", "FAILED", "Lead", dimension="DESIGN", implementation_id=b.id)
    assert am.status("C-1")["dimensions"]["DESIGN"]["failed_tests_since"] == 1
    assess("EFFECTIVE", a)
    assert now() == ("EFFECTIVE", ["C"]) and not am.status("C-1")["dimensions"]["DESIGN"]["overdue_review"]
    assess("PARTIALLY_EFFECTIVE")                       # one of the whole control replaces them all
    assert now() == ("PARTIALLY_EFFECTIVE", [])
    assess("INEFFECTIVE", c)
    assert now() == ("INEFFECTIVE", [])
    am.update_implementation(c.id, "Moved", state="RETIRED")
    assert now() == ("PARTIALLY_EFFECTIVE", [])


def change(am, sql):
    """In the database itself, past the program."""
    with am.sessions.kw["bind"].begin() as c:
        c.execute(text(sql))


@pytest.mark.parametrize("sql, said", [
    ("UPDATE controls SET owner = 'Nobody'", "was changed in the database, not in the log: owner"),
    ("UPDATE control_tests SET result = 'PASSED', exceptions = 0", "exceptions, result"),
    ("UPDATE control_tests SET performed_on = '2026-01-02'", "performed_on"),
    ("DELETE FROM findings", "is gone from the database"),
    ("INSERT", "does not say it was made"),
])
def test_a_record_changed_past_the_program_shows(tmp_path, sql, said):
    am = AssuranceMesh(db.open_database(f"sqlite:///{tmp_path / 'a.db'}"), actor="me")
    c = am.create_control("C-1", "Backup", "Daily.", owner="Lead", framework_refs=[
        {"framework": "ISO/IEC 27001", "version": "2022", "ref": "A.8.13"}])
    am.record_test("C-1", "REPERFORMANCE", "FAILED", "Lead", sample_size=5, exceptions=2, performed_on="2026-01-01")
    am.create_finding("F-1", "Restores fail", control_id=c.id)
    am.update_control("C-1", "Moved", owner="Another")
    am.backup(str(tmp_path / "before.db"))
    assert am.verify_audit() | {"entries": 0, "head_hash": ""} == {"ok": True, "entries": 0, "head_hash": "",
                                                                  "errors": []}
    if sql == "INSERT":
        columns = [x.name for x in models.Finding.__table__.columns]
        given = ", ".join({"id": "'other'", "key": "'F-9'"}.get(x, x) for x in columns)
        sql = f"INSERT INTO findings ({', '.join(columns)}) SELECT {given} FROM findings"
    change(am, sql)
    result = am.verify_audit()
    assert not result["ok"] and len(result["errors"]) == 1 and said in result["errors"][0]
    with pytest.raises(ValidationError, match="have been changed"):
        am.backup(str(tmp_path / "after.db"))


def test_insufficient_evidence_is_a_conclusion_of_its_own(am):
    c = am.create_control("C-1", "Backup", "Daily.")
    am.assess("C-1", "OPERATING_EFFECTIVENESS", "INSUFFICIENT_EVIDENCE", "Only one month of logs.", "Lead")
    assert [x["key"] for x in am.overview()["insufficient_evidence"]] == ["C-1"]
    e = am.register_evidence("Log", "dms://log", control_ids=[c.id])
    am.register_evidence("Other", "dms://other")
    assert [x.id for x in am.evidence("C-1")] == [e.id] and len(am.evidence()) == 2
