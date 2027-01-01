"""
The command line. It works on the database directly, as the person who can open the file; the API is for
ContractMesh, RiskMesh and more than one person.

  ASSURANCEMESH_DB   the database (default: assurancemesh.db here); a SQLAlchemy address for PostgreSQL
  ASSURANCEMESH_OIDC_...  single sign-on for `serve`, see assurancemesh/sso.py
"""

import argparse
import datetime as dt
import getpass
import io
import json
import os
import sys
from typing import Any, List, Optional

from coremesh.errors import DomainError
from coremesh.export import csv_text
from coremesh.files import read_at_most
from coremesh.http.host_check import is_local
from coremesh.urls import without_password

from . import __version__, db, models, read_scan, sampling
from .api import as_dict, create_app
from .service import AssuranceMesh


def sso_settings() -> Any:
    """Single sign-on from the environment, or None. A setting that cannot be used stops the program."""
    from .service import ROLES
    from .sso import from_environment
    return from_environment(os.environ, ROLES)


def database_url() -> str:
    url = os.environ.get("ASSURANCEMESH_DB", "assurancemesh.db")
    return url if "://" in url else f"sqlite:///{url}"


def _login_name() -> str:
    try:
        return getpass.getuser()[:100]
    except Exception:  # no login name (a service account without one)
        return "local"


def _print(value: Any) -> None:
    print(json.dumps(as_dict(value), indent=2, ensure_ascii=False, default=str))


def _workbook_arguments(p: argparse.ArgumentParser, what: str, example: str, kept: str) -> None:
    p.add_argument("file", help=f"an .xlsx file with a row per {what}")
    p.add_argument("--sheet", help=f"default: the one with the most {what}s")
    p.add_argument("--column", action="append", default=[], metavar="FIELD=HEADER",
                   help=f"name a column by hand, e.g. {example}; 'owner=' leaves the owner out")
    p.add_argument("--apply", action="store_true", help="write (without: only say what would happen)")
    p.add_argument("--update", action="store_true", help=f"also change the {what}s that are here; needs --reason")
    p.add_argument("--reason", help=f"why they change, {kept}")
    p.add_argument("--skip-errors", action="store_true", help="import the rest when some rows cannot be used")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="assurancemesh", description=__doc__.split("\n\n")[0].strip())
    p.add_argument("--version", action="version", version=f"AssuranceMesh {__version__}")
    p.add_argument("--user", help="who makes the changes, for the audit log (default: your login name)")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("info")
    serve = sub.add_parser("serve", help="run the API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8200)
    serve.add_argument("--no-login", action="store_true", help="no tokens: one person on this computer")
    serve.add_argument("--docs", action="store_true")
    gui = sub.add_parser("gui", help="the desktop program (needs the gui extra)")
    gui.add_argument("--language", choices=("da", "en"), help="default: the one chosen last, or English")
    tokens = sub.add_parser("token").add_subparsers(dest="token_command", required=True)
    t = tokens.add_parser("create")
    t.add_argument("name")
    t.add_argument("--role", choices=("viewer", "editor", "admin"), default="viewer")
    t.add_argument("--days", type=int, default=90)
    tokens.add_parser("revoke").add_argument("name")
    control = sub.add_parser("control").add_subparsers(dest="control_command", required=True)
    ca = control.add_parser("add")
    ca.add_argument("key")
    ca.add_argument("title")
    ca.add_argument("--description", required=True)
    ca.add_argument("--owner")
    ca.add_argument("--ref", action="append", default=[], metavar="FRAMEWORK:VERSION:REF",
                    help="e.g. 'ISO/IEC 27001:2022:A.8.13' (repeatable)")
    ci = control.add_parser("import", help="controls from an Excel workbook: first only what would happen")
    _workbook_arguments(ci, "control", "description=Kontrolaktivitet", "kept with each new version")
    ci.add_argument("--framework", metavar="NAME:VERSION",
                    help="what a reference such as A.8.13 is to when it does not say, e.g. 'ISO/IEC 27001:2022'")
    control.add_parser("list").add_argument("--search")
    control.add_parser("status").add_argument("control")
    objective = sub.add_parser("objective", help="the control objectives, which are made in the desktop program or "
                                                 "over the API").add_subparsers(dest="objective_command", required=True)
    objective.add_parser("list").add_argument("--search")
    objective.add_parser("status").add_argument("objective")
    policy = sub.add_parser("policy", help="the policies and their exceptions, which are made in the desktop program "
                                           "or over the API").add_subparsers(dest="policy_command", required=True)
    policy.add_parser("list").add_argument("--search")
    policy.add_parser("status").add_argument("policy")
    policy.add_parser("exceptions", help="every exception, with its state and last day").add_argument("--policy")
    rule = sub.add_parser("rule", help="the rules that are checked automatically, which are made in the desktop "
                                       "program or over the API").add_subparsers(dest="rule_command", required=True)
    rule.add_parser("list", help="every rule with its answer now; keeps nothing").add_argument("--search")
    rule.add_parser("status", help="a rule, why it answers as it does, and its history").add_argument("rule")
    rule.add_parser("check", help="work out every rule and keep the answers; can be run each day")
    sample = sub.add_parser("sample", help="how many items to test in a control, or what a sample shows")
    sample.add_argument("--population", type=int, help="how many there are (without: many)")
    sample.add_argument("--tolerable", type=float, default=100 * sampling.TOLERABLE, metavar="PERCENT",
                        help="the share of all the items that may not be wrong (default 5)")
    sample.add_argument("--confidence", type=float, default=100 * sampling.CONFIDENCE, metavar="PERCENT",
                        help="how sure to be (default 95)")
    sample.add_argument("--expected", type=int, default=0, help="exceptions the sample must have room for (default 0)")
    sample.add_argument("--tested", type=int, help="a test that was made: how many were tested")
    sample.add_argument("--exceptions", type=int, default=0, help="and how many were not as they should be")
    scan = sub.add_parser("scan", help="vulnerability scans").add_subparsers(dest="scan_command", required=True)
    si = scan.add_parser("import", help="an export from Qualys, Nessus, OpenVAS, Defender or another scanner: first "
                                        "only what would happen")
    si.add_argument("file", help="CSV or .xlsx with a host, a vulnerability and a severity in each row")
    si.add_argument("--source", required=True, help="which scan it is, the same each time, e.g. 'Nessus, operation'")
    si.add_argument("--date", required=True, help="the day the scan was made")
    si.add_argument("--control", action="append", metavar="KEY", help="a control it is about; needed the first time")
    si.add_argument("--complete", action="store_true",
                    help="it covered all that this source covers: what it no longer has is fixed")
    si.add_argument("--date-order", choices=read_scan.DATE_ORDERS, help="how 03/04/2026 in the file is read")
    si.add_argument("--apply", action="store_true", help="write (without: only say what would happen)")
    scan.add_parser("list", help="the scan sources with what is open")
    sc = scan.add_parser("confirm", help="hosts that a complete scan did not have are gone, or an empty scan was right")
    sc.add_argument("source")
    sc.add_argument("--reason", required=True, help="how you know, e.g. that the servers were taken down")
    ss = scan.add_parser("status", help="a source, its scans and its worst open vulnerabilities")
    ss.add_argument("source")
    ss.add_argument("--worst", type=int, default=20)
    finding = sub.add_parser("finding").add_subparsers(dest="finding_command", required=True)
    fi = finding.add_parser("import", help="findings from an Excel workbook: first only what would happen")
    _workbook_arguments(fi, "finding", "title=Observation", "kept in the audit log")
    fi.add_argument("--prefix", help="put before each number, to say which list it is: AUD-2026 gives AUD-2026-1")
    fi.add_argument("--found-on", metavar="DATE", help="for the rows that do not say: the date of the list")
    fi.add_argument("--source", choices=models.FINDING_SOURCES, default="EXTERNAL_AUDIT",
                    help="for the rows that do not say (default: EXTERNAL_AUDIT)")
    fi.add_argument("--report", metavar="ID", help="the assurance report they are from")
    fi.add_argument("--ignore-colour", action="store_true", help="a grey row does not mean that it is closed")
    finding.add_parser("list").add_argument("--state", choices=models.FINDING_STATES)
    task = sub.add_parser("task", help="the tasks of the findings").add_subparsers(dest="task_command", required=True)
    tl = task.add_parser("list")
    tl.add_argument("--finding", metavar="KEY")
    tl.add_argument("--owner", help="only the tasks of this person")
    tl.add_argument("--days", type=int, help="only what to be reminded of: late, due within this many days, or done "
                                             "and waiting for approval")
    report = sub.add_parser("report").add_subparsers(dest="report_command", required=True)
    rr = report.add_parser("read", help="a draft from an assurance report's PDF, to review and correct")
    rr.add_argument("file", help="an ISAE 3402, ISAE 3000 or SOC report as PDF; it is read on this computer")
    rr.add_argument("--out", required=True, metavar="DRAFT.json", help="a new file; it holds text from the report")
    ri = report.add_parser("import", help="store a reviewed draft: first only what would happen")
    ri.add_argument("draft")
    ri.add_argument("--apply", action="store_true", help="write (without: only say what would happen)")
    report.add_parser("list")
    sub.add_parser("overview").add_argument("--days", type=int, default=30)
    export = sub.add_parser("export", help="the controls as CSV")
    export.add_argument("--out", help="file (default: standard output)")
    export.add_argument("--danish-excel", action="store_true",
                        help="opens in columns in a Danish Excel: separated with ; and with 1234,5")
    sub.add_parser("verify-audit")
    al = sub.add_parser("audit-log", help="who recorded what, when and why, newest last")
    al.add_argument("--type", metavar="TYPE", help="only one kind of record, e.g. Assessment, ControlTest or Finding")
    al.add_argument("--id", help="only one record")
    al.add_argument("--actor", help="only what this person or token did")
    al.add_argument("--since", metavar="DATE")
    al.add_argument("--until", metavar="DATE", help="up to, but not on, this day")
    al.add_argument("--json", action="store_true", help="with every change")
    sub.add_parser("backup", help="a checked copy of the database (SQLite)").add_argument("file")
    rs = sub.add_parser("restore", help="put a backup in place of the database; revokes the API tokens")
    rs.add_argument("file")
    rs.add_argument("--replace", action="store_true", help="also when there is data (which is kept beside it)")
    imp = sub.add_parser("import-riskmesh", help="move controls, tests, findings and reports from a RiskMesh export")
    imp.add_argument("file", help="from `riskmesh export` or GET /api/export")
    imp.add_argument("--apply", action="store_true", help="write (without: only say what would happen)")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")       # a character the console cannot show must not stop it
    try:
        return _run(args)
    except (DomainError, ValueError, OSError) as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1


def _short(value: Any, longest: int = 70) -> str:
    text = " ".join(str(value if value is not None else "").split())
    return text if len(text) <= longest else text[:longest - 1] + "…"


def _scan(am: AssuranceMesh, args: argparse.Namespace) -> int:
    if args.scan_command == "status":
        _print(as_dict(am.scan_source(args.source, args.worst)))
        return 0
    if args.scan_command == "confirm":
        am.confirm_scan(args.source, args.reason)
        print("Confirmed.")
        return 0
    if args.scan_command == "list":
        for x in am.scan_sources():
            count = ", ".join(f"{n} {severity.lower()}" for severity, n in x["open"].items() if n)
            print(f"{x['newest'] or ''!s:<11} {x['name']}: {count or 'nothing'} open"
                  f"{' (retired)' if x['state'] != 'ACTIVE' else ''}"
                  f"{' (waits for a confirmation)' if x['doubts'] else ''}")
        return 0
    file = read_scan.read(read_at_most(args.file, read_scan.MAX_BYTES), args.file, args.date_order)
    do = am.store_scan if args.apply else am.plan_scan
    x = do(file, args.source, args.date, complete=args.complete, control_ids=args.control)
    print("read: " + ", ".join(f"{f} from {h!r}" for f, h in x["columns"].items()))
    print(f"{x['new']} new, {x['reopened']} came back, {x['still_open']} still open, {x['fixed']} fixed; "
          f"{x['informational']} are only information")
    print("open after it: " + ", ".join(f"{n} {severity.lower()}" for severity, n in x["open"].items()))
    for note in x["notes"]:
        print(f"  ! {note['text']}")
    print("Stored." if args.apply else "Nothing was written. Add --apply to store it.")
    return 0


def _import_workbook(am: AssuranceMesh, args: argparse.Namespace, imp: Any, without: str, **options: Any) -> int:
    """Shows what a workbook would do, and does it with --apply. imp: import_controls or import_findings."""
    if any("=" not in c for c in args.column):
        raise ValueError("--column is FIELD=HEADER, e.g. --column description=Beskrivelse")
    columns = dict(c.partition("=")[::2] for c in args.column)
    sheet = imp.read(read_at_most(args.file, imp.MAX_BYTES, "The workbook"), args.file, args.sheet,
                     {f.strip(): h.strip() for f, h in columns.items()})
    print(f"Sheet {sheet.name!r}, header in row {sheet.header_row}")
    print("  read:     " + ", ".join(f"{f} from {h!r}" for f, h in sheet.columns.items()))
    if sheet.unused:
        print("  not read: " + ", ".join(repr(h) for h in sheet.unused))
    if args.apply:
        _print(imp.apply(am, sheet, update=args.update, reason=args.reason, skip_errors=args.skip_errors, **options))
        return 0
    items = imp.plan(am, sheet, **options)
    for i in items:
        if i.action != "same" or i.warnings:
            print(f"{i.action:<7} row {i.row:<5} {i.key:<14} {_short(i.title)}")
        for f, (old, new) in i.changes.items():
            print(f"          {f}: {_short(old)}  ->  {_short(new)}")
        for p in i.problems:
            print(f"          {p}")
        for w in i.warnings:
            print(f"          note: {w}")
    counts = {a: sum(1 for i in items if i.action == a) for a in ("create", "change", "same", "skip", "error")}
    print(f"{counts['create']} new, {counts['change']} changed, {counts['same']} the same, {counts['skip']} without "
          f"{without}, {counts['error']} that cannot be used")
    print("Nothing written. Run again with --apply" + (
        ", and --update --reason \"...\" to change those that are here" if counts["change"] else "") + (
        "; correct the rows that cannot be used, or leave them out with --skip-errors" if counts["error"] else "")
        + ".", file=sys.stderr)
    return 0


def _read_report(args: argparse.Namespace) -> int:
    from . import report_pdf
    draft = report_pdf.extract(read_at_most(args.file, report_pdf.MAX_BYTES, "The PDF"), args.file)
    # only the owner can read it (on Windows: as the folder it is in), and nothing is written over
    with open(os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as out:
        json.dump(draft, out, indent=2, ensure_ascii=False)
        out.write("\n")
    for name in ("title", "kind", "report_type", "opinion", "issuer", "period_start", "period_end"):
        found = draft["found"].get("period" if name.startswith("period") else name, {})
        where = f"page {found['page']}{'' if found['sure'] else ', check it'}" if found else ""
        print(f"  {name:<13} {_short(draft[name] or 'not found'):<72} {where}".rstrip())
    tested = draft["tested_controls"]
    print(f"{len(tested)} tested controls, {sum(1 for c in tested if c['deviation'])} with an exception; "
          f"{len(draft['user_entity_controls'])} things you must do yourself")
    for note in draft["notes"]:
        print(f"note: {note}")
    print(f"Nothing stored. Review {args.out}: write where the approved copy is kept (reference) and the supplier, "
          "and correct the rest. Then: assurancemesh report import", file=sys.stderr)
    return 0


def _import_report(am: AssuranceMesh, args: argparse.Namespace) -> int:
    from . import import_report as imp
    draft = imp.read_draft(read_at_most(args.draft, imp.MAX_BYTES, "The draft"))
    if args.apply:
        _print(imp.apply(am, draft))
        return 0
    p = imp.plan(am, draft)
    print(f"{p.kind} {p.title}\n{len(p.fields['exceptions'])} exceptions, {len(p.findings)} findings")
    for f in p.findings:
        print(f"  {f['key']:<20} {_short(f['title'])}")
    for w in p.warnings:
        print(f"note: {w}")
    for x in p.problems:
        print(f"cannot be stored: {x}")
    print("Nothing written. " + ("Correct the draft first." if p.problems else "Run again with --apply."),
          file=sys.stderr)
    return 1 if p.problems else 0


def _run(args: argparse.Namespace) -> int:
    if args.command == "info":
        print(f"AssuranceMesh {__version__}\ndatabase: {without_password(database_url())}")
        return 0
    if args.command == "report" and args.report_command == "read":
        return _read_report(args)
    am = AssuranceMesh(db.open_database(database_url()), actor=args.user or _login_name())
    if args.command == "gui":
        try:
            import PySide6.QtWidgets  # noqa: F401
        except ImportError as e:
            print(f"The desktop program needs PySide6: pip install PySide6-Essentials ({e})", file=sys.stderr)
            return 1
        from .gui import run
        return run(am, without_password(database_url()) or "", args.language)
    if args.command == "serve":
        if args.no_login and not is_local(args.host):
            print("--no-login only on this computer (127.0.0.1 or localhost).", file=sys.stderr)
            return 1
        sso = None if args.no_login else sso_settings()
        if not args.no_login and sso is None and am.count(models.ApiToken) == 0:
            print("There is no API token yet: make one with `assurancemesh token create <name> --role admin`, "
                  "set up single sign-on (ASSURANCEMESH_OIDC_ISSUER), or run with --no-login on this computer.",
                  file=sys.stderr)
            return 1
        import uvicorn
        uvicorn.run(create_app(am, open_without_token=args.no_login, docs=args.docs, sso=sso), host=args.host,
                    port=args.port, server_header=False)
        return 0
    if args.command == "token":
        if args.token_command == "create":
            print(am.create_token(args.name, args.role, args.days))
            print("Shown once: keep it in the other application's secret store.", file=sys.stderr)
        else:
            am.revoke_token(args.name)
        return 0
    if args.command == "control":
        if args.control_command == "add":
            refs = []
            for r in args.ref:
                framework, _, rest = r.rpartition(":")
                framework, _, version = framework.rpartition(":")
                refs.append({"framework": framework, "version": version, "ref": rest})
            _print(am.create_control(args.key, args.title, args.description, owner=args.owner, framework_refs=refs))
        elif args.control_command == "import":
            from . import import_controls
            return _import_workbook(am, args, import_controls, "a description", framework=args.framework)
        elif args.control_command == "list":
            for c in am.controls(args.search):
                st = am.status(c.id)["dimensions"]
                print(f"{c.key:<18} {st['DESIGN']['conclusion']:<20} {st['IMPLEMENTATION']['conclusion']:<20} "
                      f"{st['OPERATING_EFFECTIVENESS']['conclusion']:<20} {c.title}")
        else:
            _print(am.status(args.control))
        return 0
    if args.command == "objective":
        if args.objective_command == "status":
            _print(am.objective_status(args.objective))
            return 0
        wanted = {o.id for o in am.objectives(args.search)}
        for o in am.objective_statuses():
            if o["objective"]["id"] in wanted:
                last = o["last_measurement"]
                target = f"{'>=' if o['comparison'] == 'AT_LEAST' else '<='} {o['target']:.10g}"
                print(f"{o['key']:<18} {o['conclusion']:<22} {target:<12} "
                      f"{format(last['value'], '.10g') if last else '-':<10} {o['objective']['label']}")
        return 0
    if args.command == "policy":
        if args.policy_command == "status":
            _print(am.policy_status(args.policy))
        elif args.policy_command == "exceptions":
            for row in am.exceptions(args.policy):
                print(f"{row['key']:<18} {row['state']:<10} {row['exception'].until!s:<11} {row['policy']['key']:<18} "
                      f"{' '.join(row['exception'].what.split())}")
        else:
            for row in am.policies(args.search):
                version = f"version {row['in_force']}" if row["in_force"] else "not in force"
                print(f"{row['key']:<18} {version:<13} "
                      f"{row['newest_state']:<10} {row['review_by'] or ''!s:<11} {row['title']}")
        return 0
    if args.command == "rule":
        if args.rule_command == "status":
            _print(as_dict(am.rule(args.rule)))
            return 0
        for row in am.check_rules() if args.rule_command == "check" else am.rules(args.search):
            print(f"{row['key']:<18} {row['outcome'] or 'RETIRED':<8} {row['statement']}")
            for reason in row["reasons"]:
                print(f"{'':<27} {reason['text']}")
        return 0
    if args.command == "sample":
        confidence = args.confidence / 100
        if args.tested is not None:
            r = sampling.what_it_shows(args.tested, args.exceptions, args.population, confidence)
            print(f"{r['exceptions']} exceptions in {r['sample']} tested: with {confidence:.0%} confidence at most "
                  f"{r['at_most']:.1%} of them all are wrong" + (f" ({r['items']} of {r['population']})."
                                                                 if r["items"] is not None else "."))
        else:
            r = sampling.sample_size(args.tolerable / 100, confidence, args.population, args.expected)
            print(f"Test {'all ' if r['all'] else ''}{r['sample']}. With at most {r['expected']} exceptions it shows, "
                  f"with {confidence:.0%} confidence, that fewer than {r['tolerable']:.1%} of them all are wrong.")
        print("This holds when the items are picked at random.")
        return 0
    if args.command == "scan":
        return _scan(am, args)
    if args.command == "finding":
        if args.finding_command == "import":
            from . import import_findings
            return _import_workbook(am, args, import_findings, "a title", prefix=args.prefix, found_on=args.found_on,
                                    source=args.source, report=args.report, grey_is_closed=not args.ignore_colour)
        for f in am.findings(args.state):
            print(f"{f.key:<18} {f.severity:<9} {f.state:<15} {f.due or ''!s:<11} {f.title}")
        return 0
    if args.command == "task":
        for row in am.tasks(args.finding, args.owner, args.days):
            t = row["task"]
            print(f"{row['key']:<18} {t.state:<12} {t.due or ''!s:<11} {'LATE' if row['overdue'] else '':<5} "
                  f"{t.owner or '':<20} {' '.join(t.what.split())}")
        return 0
    if args.command == "report":
        if args.report_command == "import":
            return _import_report(am, args)
        for x in am.reports():
            print(f"{x.id}  {x.kind:<12} {x.period_end or ''!s:<11} "
                  f"{(x.subject or {}).get('label') or '':<24} {x.title}")
        return 0
    if args.command == "overview":
        _print(am.overview(args.days))
        return 0
    if args.command == "export":
        text = csv_text(am.export_rows(), am.EXPORT_COLUMNS, args.danish_excel)
        if args.out:
            with open(args.out, "w", encoding="utf-8-sig", newline="") as out:
                out.write(text)
        else:
            sys.stdout.write(text)
        am.record_event("EXPORT", "controls", None, {"format": "csv"})
        return 0
    if args.command == "import-riskmesh":
        from . import import_riskmesh
        data = import_riskmesh.read_export(args.file)
        if not args.apply:
            print("\n".join(import_riskmesh.summary(import_riskmesh.plan(am, data))))
            print("Nothing written. Try it on a copy of the database, then run again with --apply.", file=sys.stderr)
            return 0
        _print(import_riskmesh.apply(am, data))
        return 0
    if args.command == "backup":
        _print(am.backup(args.file))
        return 0
    if args.command == "restore":
        _print(am.restore(args.file, args.replace))
        return 0
    if args.command == "audit-log":
        for day in (args.since, args.until):
            if day:
                dt.date.fromisoformat(day)
        found = am.audit_log(entity_type=args.type, entity_id=args.id, actor=args.actor, since=args.since,
                             until=args.until)
        if args.json:
            _print(found)
            return 0
        for entry in found:
            print(f"{str(entry['timestamp'])[:16]}  {entry['actor'] or '-'}  {entry['action']} {entry['entity_type']} "
                  f"{entry['entity_id'] or ''}  {', '.join(entry['changes'])}"
                  f"{'  why: ' + entry['reason'] if entry.get('reason') else ''}")
        return 0
    if args.command == "verify-audit":
        result = am.verify_audit()
        print("The audit log is intact, and the records are as it says." if result["ok"]
              else "The audit log or the records have been changed:")
        for error in result.get("errors", []):
            print(f"  {error}")
        return 0 if result["ok"] else 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
