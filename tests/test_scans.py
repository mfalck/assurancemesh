"""Vulnerability scans: read from any scanner's export, followed from scan to scan, and answered by a rule."""

import datetime as dt
import io

import pytest
from coremesh.errors import ConflictError, NotFoundError, PermissionDenied, ValidationError
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, text
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli, db, models, read_scan, rules, scans
from assurancemesh.api import create_app
from assurancemesh.service import AssuranceMesh

TODAY = dt.date.today()
SCANNER = "Nessus, operation"


def ago(n):
    return TODAY - dt.timedelta(days=n)


def csv(*rows, header="Plugin ID;CVE;Risk;Host;Name;First Found"):
    return read_scan.read("\n".join([header, *rows]).encode(), "scan.csv")


def one(host="srv-1", code="101", risk="Critical", name="Old TLS", first=""):
    return f"{code};CVE-2026-1;{risk};{host};{name};{first}"


def store(am, control, file, days_ago=0, complete=True, **more):  # noqa: F811
    return am.store_scan(file, SCANNER, ago(days_ago), complete=complete, control_ids=[control.id], **more)


def counts(x):
    return tuple(x[k] for k in ("new", "reopened", "still_open", "fixed"))


# -- reading ---------------------------------------------------------------------------------------------------

def test_a_qualys_export_with_a_report_header_and_american_dates():
    f = read_scan.read(b'"Report for","Someone"\n"Date","12/20/2026"\n\n'
                       b'"IP","DNS","QID","Title","Severity","CVE ID","Vuln Status","First Detected"\n'
                       b'"10.0.0.1","web1","38601","Old TLS","5","CVE-2026-1","Active","11/30/2026 10:11:12"\n'
                       b'"10.0.0.2","","38601","Old TLS","4","","Fixed","01/02/2026 01:00:00"\n'
                       b'"10.0.0.1","web1","45038","Scan time","1","","Active","11/30/2026 10:11:12"\n'
                       b'"","","","Total: 3","","","",""\n', "C:\\x\\q.csv")
    a, b = f.found.values()
    assert (a.host, a.severity, a.first_found, a.fixed) == ("web1", "CRITICAL", dt.date(2026, 11, 30), False)
    assert (b.host, b.severity, b.first_found, b.fixed) == ("10.0.0.2", "HIGH", dt.date(2026, 1, 2), True)
    assert f.informational == 1 and f.left_out == 1 and f.scale == "QUALYS" and f.filename == "q.csv"


def test_nessus_defender_and_danish_columns():
    nessus = read_scan.read(b"Plugin ID,CVE,CVSS v2.0 Base Score,Risk,Host,Protocol,Port,Name\n"
                            b"1,CVE-1,9.8,Critical,a,tcp,443,X\n1,CVE-1,9.8,Critical,a,tcp,8443,X\n2,,,None,b,tcp,0,Y\n")
    assert [x.severity for x in nessus.found.values()] == ["CRITICAL"] and nessus.hosts == {"a", "b"}
    defender = read_scan.read(b"DeviceName\tCveId\tVulnerabilitySeverityLevel\tFirstSeenTimestamp\n"
                              b"pc1\tCVE-2026-9\tHigh\t2026-12-01T08:00:00Z\n")
    x = next(iter(defender.found.values()))
    assert (x.title, x.severity, x.first_found) == ("CVE-2026-9", "HIGH", dt.date(2026, 12, 1))
    danish = read_scan.read("Maskine;Sårbarhed;Alvorlighed;Først fundet\n"
                            "pc1;Gammel TLS;Høj;1.12.2026\n".encode("cp1252"))
    x = next(iter(danish.found.values()))
    assert (x.severity, x.first_found) == ("HIGH", dt.date(2026, 12, 1))


def test_an_excel_workbook():
    book = Workbook()
    book.active.append(["Host", "Title", "CVSS", "First found"])
    book.active.append(["a", "X", 5, dt.datetime(2026, 12, 1)])
    out = io.BytesIO()
    book.save(out)
    x = next(iter(read_scan.read(out.getvalue(), "x.xlsx").found.values()))
    assert (x.severity, x.first_found) == ("MEDIUM", dt.date(2026, 12, 1))          # CVSS 5, not Qualys 5


@pytest.mark.parametrize("severity, others, expected", [
    ("5", "4", "CRITICAL"), ("5", "7.5", "MEDIUM"), ("5", "9", "MEDIUM"), ("7,5", "1", "HIGH"),
    ("9.0", "1", "CRITICAL"), ("3.9", "1", "LOW"), ("Urgent", "1", "CRITICAL"), ("lav", "1", "LOW")])
def test_severities(severity, others, expected):
    f = csv(one(risk=severity), one(host="srv-2", risk=others))
    assert next(x for x in f.found.values() if x.host == "srv-1").severity == expected


def test_what_cannot_be_read_stops_it():
    for problem, row in (("The first is row 2: the severity 'Grim' is not known", one(risk="Grim")),
                         ("no severity", one(risk="")),
                         ("the severity '11'", one(risk="11")), ("the date 'soon' is not known", one(first="soon")),
                         ("two ways", one(first="03/04/2026")), ("'31/13/2026' is not known", one(first="31/13/2026"))):
        with pytest.raises(ValidationError, match=problem):
            csv(row)
    for problem, content in (("No row has", b"a;b\n1;2\n"), ("No row has", b""), ("neither a CSV", b"Host\0;x"),
                             ("could not be used", b"PK\x03\x04junk")):
        with pytest.raises(ValidationError, match=problem):
            read_scan.read(content)
    with pytest.raises(ValidationError, match="larger than"):
        read_scan.read(b"x" * (read_scan.MAX_BYTES + 1))


def test_dates_with_slashes_need_something_that_says_the_order():
    rows = (one(first="03/04/2026"), one(host="srv-2", first="25/04/2026"))
    assert [x.first_found for x in csv(*rows).found.values()] == [dt.date(2026, 4, 3), dt.date(2026, 4, 25)]
    raw = b"Host;Name;Risk;First Found\na;X;High;03/04/2026\n"
    assert [next(iter(read_scan.read(raw, date_order=o).found.values())).first_found for o in ("DMY", "MDY")] == [
        dt.date(2026, 4, 3), dt.date(2026, 3, 4)]


def test_the_same_on_two_ports_is_one_and_open_if_one_is():
    f = read_scan.read(b"Host;Name;Risk;Status;First Found\na;X;Low;Fixed;2026-01-01\nA;x;High;Open;2026-03-01\n"
                       b"a;X;Medium;Open;2026-02-01\n")
    (x,) = f.found.values()
    assert (x.severity, x.fixed, x.first_found) == ("HIGH", False, dt.date(2026, 2, 1))


# -- from scan to scan -----------------------------------------------------------------------------------------

def test_a_vulnerability_is_followed_until_a_complete_scan_no_longer_has_it(am, control):  # noqa: F811
    x = store(am, control, csv(one(), one("srv-2", first=str(ago(90)))), 40)
    assert counts(x) == (2, 0, 0, 0) and x["open"]["CRITICAL"] == 2 and "NO_DATES" in [n["code"] for n in x["notes"]]
    x = store(am, control, csv(one("srv-3")), 30, complete=False)
    assert counts(x) == (1, 0, 0, 0) and x["open"]["CRITICAL"] == 3
    x = store(am, control, csv(one("SRV-1", risk="High", name="Old TLS 1.0"), one("srv-3")), 20)
    assert counts(x) == (0, 0, 2, 1) and x["open"] == {"CRITICAL": 1, "HIGH": 1, "MEDIUM": 0, "LOW": 0}
    assert x["notes"][0]["text"].startswith("1 hosts with open") and "srv-2" in x["notes"][0]["text"]
    x = store(am, control, csv(one("srv-1"), one("srv-2")), 10)
    assert counts(x) == (0, 1, 1, 1)
    d = am.scan_source(SCANNER)
    rows = {v.host: v for v in d["vulnerabilities"]}
    assert set(rows) == {"srv-1", "srv-2"}
    assert rows["srv-2"].first_found == ago(90)                         # it came back: from the first day
    assert [s.number for s in d["scans"]] == [1, 2, 3, 4] and d["status"]["oldest"] == ago(90)
    assert am.scan_sources()[0]["newest_complete"] == ago(10) and am.verify_audit()["ok"]


def test_a_scan_that_says_fixed_is_believed_also_when_it_is_not_complete(am, control):  # noqa: F811
    store(am, control, csv(one(), one("srv-2")), 5)
    head = "Plugin ID;CVE;Risk;Host;Name;Status"
    x = store(am, control, csv("101;CVE-2026-1;Critical;srv-1;Old TLS;Fixed", header=head), complete=False)
    assert counts(x) == (0, 0, 0, 1) and x["open"]["CRITICAL"] == 1


def test_a_plan_writes_nothing_and_says_the_same(am, control):  # noqa: F811
    store(am, control, csv(one()), 5)
    file = csv(one("srv-9"))
    plan = am.plan_scan(file, SCANNER, TODAY, complete=True)
    assert am.count(models.Scan) == 1 and counts(plan) == (1, 0, 0, 1)
    done = store(am, control, file)
    assert {k: v for k, v in done.items() if k != "source_id"} == plan


def test_what_is_refused(am, control):  # noqa: F811
    file = csv(one())
    for problem, args, more in (
            ("which controls", (file, "New", TODAY), {}), ("in the future", (file, "New", ago(-1)), {}),
            ("which scan", (file, " ", TODAY), {}), ("which day", (file, "New", None), {}),
            ("after the scan's date", (csv(one(first=str(ago(2)))), "New", ago(3)), {"control_ids": [control.id]}),
            ("says nothing", (csv(), "New", TODAY), {"control_ids": [control.id]})):
        with pytest.raises(ValidationError, match=problem):
            am.store_scan(*args, **more)
    store(am, control, file, 3)
    with pytest.raises(ConflictError, match="in the order"):
        store(am, control, file, 4)
    with pytest.raises(ValidationError, match="why"):
        am.update_scan_source(SCANNER, state="RETIRED")
    am.update_scan_source(SCANNER, "Another scanner", state="RETIRED")
    with pytest.raises(ConflictError, match="retired"):
        store(am, control, file)
    with pytest.raises(NotFoundError):
        am.scan_source("nope")
    am.act_as("vera", "u2", "viewer")
    with pytest.raises(PermissionDenied):
        store(am, control, file)


def test_a_clean_scan_and_the_same_file_twice(am, control):  # noqa: F811
    file = csv(one())
    store(am, control, file, 3)
    notes = am.plan_scan(file, SCANNER, TODAY, complete=True)["notes"]
    assert notes[0]["text"] == f"The same file was stored before, as the scan of {ago(3)}"
    x = store(am, control, csv())
    assert counts(x) == (0, 0, 0, 1) and {"EMPTY", "GONE"} <= {n["code"] for n in x["notes"]}


def test_a_stored_scan_is_never_changed(am, control):  # noqa: F811
    store(am, control, csv(one()))
    with pytest.raises(ConflictError), am.sessions() as s, s.begin():
        s.query(models.Scan).one().complete = False
        s.flush()


# -- the rule --------------------------------------------------------------------------------------------------

def rule(am, *controls, **more):  # noqa: F811
    return am.create_rule("R-1", "Patched", "VULNERABILITIES_OPEN", "Ida", 14, control_ids=list(controls),
                          **{"severity": "CRITICAL", "fresh_days": 31, **more})


def answer(am):  # noqa: F811
    x = am.rule("R-1")["status"]
    return x["outcome"], [r["code"] for r in x["reasons"]]


def test_the_rule_needs_a_complete_and_new_scan(am, control):  # noqa: F811
    rule(am, control.id)
    assert answer(am) == ("UNKNOWN", ["NO_SCAN"])
    store(am, control, csv(one(risk="Low")), 40, complete=False)
    assert answer(am) == ("UNKNOWN", ["NO_COMPLETE_SCAN"])
    store(am, control, csv(one(risk="High")), 32)
    assert answer(am) == ("UNKNOWN", ["SCAN_OLD"])
    store(am, control, csv(one(risk="High")), 31, complete=False)      # looked, but not at everything
    assert answer(am) == ("UNKNOWN", ["SCAN_OLD"])
    store(am, control, csv(one(risk="High")), 31)
    assert answer(am) == ("MET", [])


def test_the_limit_and_a_late_one_that_counts_however_old_the_scan_is(am, control):  # noqa: F811
    rule(am, control.id)
    store(am, control, csv(one(first=str(ago(14)))))
    assert answer(am) == ("MET", [])
    store(am, control, csv(one(first=str(ago(15))), one("srv-2", first=str(ago(16)))))
    x = am.rule("R-1")["status"]
    assert x["outcome"] == "NOT_MET"
    assert x["reasons"][0]["text"] == f"{SCANNER}: 2 open too long. The oldest, for 16 days: Old TLS (srv-2)"
    am.revise_rule("R-1", "Stricter", fresh_days=1)
    assert answer(am)[0] == "NOT_MET"


def test_what_was_there_in_the_first_scan_is_not_called_new(am, control, monkeypatch):  # noqa: F811
    rule(am, control.id)
    store(am, control, csv(one()), 3)
    assert answer(am) == ("UNKNOWN", ["AGE_UNKNOWN"])
    store(am, control, csv(one(first=str(ago(5))), one("srv-2")), 1)   # the file says it now; the other is new since
    assert answer(am) == ("MET", [])
    monkeypatch.setattr(rules, "_today", lambda: ago(-14))
    assert answer(am) == ("NOT_MET", ["VULNERABILITIES_LATE"])


def test_every_control_and_every_scan_of_it_counts(am, control):  # noqa: F811
    other = am.create_control("C-2", "Laptops", "Patched.")
    rule(am, control.id, other.id)
    store(am, control, csv())
    assert answer(am) == ("UNKNOWN", ["NO_SCAN", "SCAN_EMPTY"])
    am.confirm_scan(SCANNER, "Everything was patched on Friday")
    assert answer(am) == ("UNKNOWN", ["NO_SCAN"])
    am.store_scan(csv(), "Defender", ago(50), complete=True, control_ids=[other.id])
    am.confirm_scan("Defender", "New machines")
    assert answer(am) == ("UNKNOWN", ["SCAN_OLD"])
    am.update_scan_source("Defender", "Not used", state="RETIRED")
    assert answer(am) == ("UNKNOWN", ["NO_SCAN"])
    am.update_scan_source(SCANNER, control_ids=[control.id, "C-2"])
    assert answer(am) == ("MET", [])


def test_a_host_that_vanished_leaves_the_rule_unknown_until_someone_knows(am, control):  # noqa: F811
    rule(am, control.id)
    old = one("srv-1", first=str(ago(90)))
    store(am, control, csv(old, one("srv-2", first=str(ago(3)))), 2)
    assert answer(am) == ("NOT_MET", ["VULNERABILITIES_LATE"])
    renamed = one("10.0.0.7", first=str(ago(1)))
    said = store(am, control, csv(renamed, one("srv-2", first=str(ago(3)))), 1)
    assert "GONE" in [n["code"] for n in said["notes"]] and answer(am) == ("UNKNOWN", ["HOSTS_GONE"])
    store(am, control, csv(renamed, one("srv-2", first=str(ago(3)))))          # the next scan does not make it better
    assert answer(am) == ("UNKNOWN", ["HOSTS_GONE"])
    with pytest.raises(ValidationError, match="how you know"):
        am.confirm_scan(SCANNER, " ")
    am.confirm_scan(SCANNER, "srv-1 is now 10.0.0.7")
    assert answer(am) == ("MET", []) and am.scan_sources()[0]["doubts"] is None
    entry = am.audit_log(entity_type="ScanSource")[-1]
    assert entry["reason"] == "srv-1 is now 10.0.0.7" and "srv-1" in entry["changes"]["doubts"][0]["hosts"]
    with pytest.raises(ConflictError):
        am.confirm_scan(SCANNER, "Again")


def test_a_host_that_is_seen_again_and_an_empty_scan(am, control):  # noqa: F811
    rule(am, control.id)
    a, b = one("SRV-1", first=str(ago(3))), one("srv-2", first=str(ago(3)))
    store(am, control, csv(a, b), 3)
    store(am, control, csv(b), 2, complete=False)
    assert answer(am) == ("MET", [])                                           # it says nothing about srv-1
    store(am, control, csv(), 2)
    assert answer(am) == ("UNKNOWN", ["HOSTS_GONE", "SCAN_EMPTY"])
    store(am, control, csv(one("srv-1", code="7", risk="None")), 1)            # there, with nothing but information
    assert answer(am) == ("UNKNOWN", ["HOSTS_GONE"]) and list(am.scan_sources()[0]["doubts"]["hosts"]) == ["srv-2"]
    store(am, control, csv(b))
    assert answer(am) == ("MET", [])


def test_a_large_drop_on_a_host_is_asked_about_and_complete_is_yes_or_no(am, control):  # noqa: F811
    store(am, control, csv(*(one(code=str(n)) for n in range(12)), one("srv-2")), 1)
    said = am.plan_scan(csv(one(code="1"), one("srv-2")), SCANNER, TODAY, complete=True)
    assert [(n["count"], n["examples"]) for n in said["notes"] if n["code"] == "DROP"] == [(1, "srv-1")]
    for wrong in ("false", 1, None):
        with pytest.raises(ValidationError, match="true or false"):
            am.plan_scan(csv(one()), SCANNER, TODAY, complete=wrong)


# -- the API, the command line, size and an earlier database -------------------------------------------------------

def test_over_the_api(am, control):  # noqa: F811
    c = TestClient(create_app(am, open_without_token=True), base_url="http://127.0.0.1")
    body = {"source": SCANNER, "scanned_on": str(TODAY), "complete": True, "control_ids": [control.key],
            "vulnerabilities": [{"host": "a", "title": "Old TLS", "severity": "critical", "code": 101,
                                 "first_found": str(ago(20))}]}
    r = c.post("/api/v1/scans", json=body)
    assert r.status_code == 201 and r.json()["new"] == 1, r.text
    source = c.get("/api/v1/scan-sources").json()[0]
    assert source["open"]["CRITICAL"] == 1
    assert c.get(f"/api/v1/scan-sources/{source['id']}").json()["vulnerabilities"][0]["first_found"] == str(ago(20))
    for change in ({"vulnerabilities": [{"hst": "a"}]}, {"vulnerabilities": "x"}, {"what": 1}, {"scanned_on": "soon"}):
        assert c.post("/api/v1/scans", json={**body, **change}).status_code == 422
    assert c.patch(f"/api/v1/scan-sources/{source['id']}", json={"notes": "Weekly"}).json()["notes"] == "Weekly"


def test_on_the_command_line(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    monkeypatch.setenv("ASSURANCEMESH_DB", url)
    mesh = AssuranceMesh(db.open_database(url), actor="ida")
    mesh.create_control("CTL-1", "Patching", "Monthly.")
    file = tmp_path / "scan.csv"
    file.write_text("Host;Name;Risk\nsrv-1;Old TLS;High\n", encoding="utf-8")
    args = ["scan", "import", str(file), "--source", SCANNER, "--date", str(TODAY), "--complete", "--control", "CTL-1"]
    assert cli.main(args) == 0 and mesh.count(models.Scan) == 0
    out = capsys.readouterr().out
    assert "1 new, 0 came back" in out and "age is not known" in out and "Nothing was written" in out
    assert cli.main([*args, "--apply"]) == 0 and mesh.count(models.Scan) == 1
    capsys.readouterr()
    assert cli.main(["scan", "list"]) == 0 and "1 high open" in capsys.readouterr().out
    assert cli.main(["scan", "status", SCANNER]) == 0 and "Old TLS" in capsys.readouterr().out


def test_a_large_scan(am, control):  # noqa: F811
    rows = [one(f"srv-{i % 200}", str(i), "Low") for i in range(3000)]
    assert store(am, control, csv(*rows), 1)["new"] == 3000
    before = am.verify_audit()["entries"] if "entries" in am.verify_audit() else None
    assert counts(store(am, control, csv(*rows))) == (0, 0, 3000, 0)
    if before is not None:
        assert am.verify_audit()["entries"] - before < 10             # what did not change is not written again


def test_a_database_from_before_gets_the_tables(tmp_path):
    url = f"sqlite:///{(tmp_path / 'a.db').as_posix()}"
    db.open_database(url).kw["bind"].dispose()
    engine = create_engine(url)
    with engine.begin() as c:
        for table in ("vulnerabilities", "scans", "scan_sources"):
            c.execute(text(f"DROP TABLE {table}"))
    engine.dispose()
    mesh = AssuranceMesh(db.open_database(url))
    assert mesh.scan_sources() == [] and scans.NOTES
