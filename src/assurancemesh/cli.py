"""
The command line. It works on the database directly, as the person who can open the file; the API is for
ContractMesh, RiskMesh and more than one person.

  ASSURANCEMESH_DB   the database (default: assurancemesh.db here); a SQLAlchemy address for PostgreSQL
"""

import argparse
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

from . import __version__, db, models
from .api import as_dict, create_app
from .service import AssuranceMesh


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
    gui.add_argument("--language", choices=("da", "en"), help="default: the one chosen last, or the computer's")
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
    ci.add_argument("file", help="an .xlsx file with a row per control")
    ci.add_argument("--sheet", help="default: the one with the most controls")
    ci.add_argument("--column", action="append", default=[], metavar="FIELD=HEADER",
                    help="name a column by hand, e.g. description=Kontrolaktivitet; 'owner=' leaves the owner out")
    ci.add_argument("--framework", metavar="NAME:VERSION",
                    help="what a reference such as A.8.13 is to when it does not say, e.g. 'ISO/IEC 27001:2022'")
    ci.add_argument("--apply", action="store_true", help="write (without: only say what would happen)")
    ci.add_argument("--update", action="store_true", help="also change the controls that are here; needs --reason")
    ci.add_argument("--reason", help="why they change, kept with each new version")
    ci.add_argument("--skip-errors", action="store_true", help="import the rest when some rows cannot be used")
    control.add_parser("list").add_argument("--search")
    control.add_parser("status").add_argument("control")
    sub.add_parser("overview").add_argument("--days", type=int, default=30)
    sub.add_parser("export").add_argument("--out")
    sub.add_parser("verify-audit")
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
    try:
        return _run(args)
    except (DomainError, ValueError, OSError) as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1


def _short(value: Any, longest: int = 70) -> str:
    text = " ".join(str(value if value is not None else "").split())
    return text if len(text) <= longest else text[:longest - 1] + "…"


def _import_controls(am: AssuranceMesh, args: argparse.Namespace) -> int:
    """Shows what a workbook would do to the controls, and does it with --apply."""
    from . import import_controls as imp
    if any("=" not in c for c in args.column):
        raise ValueError("--column is FIELD=HEADER, e.g. --column description=Kontrolaktivitet")
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")       # a character the console cannot show must not stop it
    columns = dict(c.partition("=")[::2] for c in args.column)
    sheet = imp.read(read_at_most(args.file, imp.MAX_BYTES, "The workbook"), args.file, args.sheet,
                     {f.strip(): h.strip() for f, h in columns.items()})
    print(f"Sheet {sheet.name!r}, header in row {sheet.header_row}")
    print("  read:     " + ", ".join(f"{f} from {h!r}" for f, h in sheet.columns.items()))
    if sheet.unused:
        print("  not read: " + ", ".join(repr(h) for h in sheet.unused))
    if args.apply:
        _print(imp.apply(am, sheet, framework=args.framework, update=args.update, reason=args.reason,
                         skip_errors=args.skip_errors))
        return 0
    items = imp.plan(am, sheet, framework=args.framework)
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
          f"a description, {counts['error']} that cannot be used")
    print("Nothing written. Run again with --apply" + (
        ", and --update --reason \"...\" to change those that are here" if counts["change"] else "") + (
        "; correct the rows that cannot be used, or leave them out with --skip-errors" if counts["error"] else "")
        + ".", file=sys.stderr)
    return 0


def _run(args: argparse.Namespace) -> int:
    if args.command == "info":
        print(f"AssuranceMesh {__version__}\ndatabase: {without_password(database_url())}")
        return 0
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
        if not args.no_login and am.count(models.ApiToken) == 0:
            print("There is no API token yet: make one with `assurancemesh token create <name> --role admin`, "
                  "or run with --no-login on this computer.", file=sys.stderr)
            return 1
        import uvicorn
        uvicorn.run(create_app(am, open_without_token=args.no_login, docs=args.docs), host=args.host,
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
            return _import_controls(am, args)
        elif args.control_command == "list":
            for c in am.controls(args.search):
                st = am.status(c.id)["dimensions"]
                print(f"{c.key:<18} {st['DESIGN']['conclusion']:<20} {st['IMPLEMENTATION']['conclusion']:<20} "
                      f"{st['OPERATING_EFFECTIVENESS']['conclusion']:<20} {c.title}")
        else:
            _print(am.status(args.control))
        return 0
    if args.command == "overview":
        _print(am.overview(args.days))
        return 0
    if args.command == "export":
        text = csv_text(am.export_rows(), am.EXPORT_COLUMNS)
        if args.out:
            with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
                f.write(text)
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
    if args.command == "verify-audit":
        result = am.verify_audit()
        print("The audit log is intact." if result["ok"] else "The audit log has been changed:")
        for error in result.get("errors", []):
            print(f"  {error}")
        return 0 if result["ok"] else 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
