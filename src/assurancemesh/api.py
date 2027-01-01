"""
AssuranceMesh's API, /api/v1. Every route says which role it needs; one that does not is refused.

ContractMesh and RiskMesh read what they need with a viewer token:
  GET /api/v1/controls/{id}/status            the latest conclusion per dimension, tests and open findings
  GET /api/v1/controls/status?changed_since=  the same for every control changed since then
  GET /api/v1/objectives/status               every control objective: its target, last measurement and conclusion
"""

import datetime as dt
from typing import Any, Callable, Dict, Optional

from coremesh import sso as single_sign_on
from coremesh.caller import Caller
from coremesh.errors import AuthenticationError, ConflictError, NotFoundError, PermissionDenied, ValidationError
from coremesh.export import csv_text
from coremesh.http.body_limit import BodyLimitMiddleware
from coremesh.http.correlation import CorrelationIdMiddleware, current
from coremesh.http.headers import SecurityHeadersMiddleware
from coremesh.http.host_check import HostCheckMiddleware
from fastapi import APIRouter, Body, Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import OperationalError

from . import models, read_scan, sampling
from .service import ROLES, AssuranceMesh
from .sso import SESSION_TOKEN, SsoSettings

needs = ROLES.needs


def as_dict(obj: Any) -> Any:
    if isinstance(obj, list):
        return [as_dict(x) for x in obj]
    if isinstance(obj, dict):
        return {k: as_dict(v) for k, v in obj.items()}
    if isinstance(obj, (dt.date, dt.datetime)):
        return obj.isoformat()
    if isinstance(obj, models.Base):
        out = {c.key: as_dict(getattr(obj, c.key)) for c in sa_inspect(type(obj)).column_attrs
               if c.key not in models.SECRET_FIELDS}
        if isinstance(obj, models.Evidence):
            out["state_now"] = AssuranceMesh.evidence_state(obj)
        return out
    return obj


def create_app(am: AssuranceMesh, *, open_without_token: bool = False, allowed_hosts: Any = (),
               docs: bool = False, sso: Optional[SsoSettings] = None, oidc_client: Any = None) -> FastAPI:
    """open_without_token: no sign-in (one person, this computer only; the host check refuses the rest).
    sso: people sign in with the identity provider (oidc_client replaces CoreMesh's client in tests)."""
    if sso is not None and open_without_token:
        raise ValueError("Single sign-on and --no-login exclude each other.")
    from . import __version__
    app = FastAPI(title="AssuranceMesh", version=__version__, docs_url="/docs" if docs else None,
                  redoc_url=None, openapi_url="/openapi.json" if docs else None)
    if open_without_token:
        app.add_middleware(HostCheckMiddleware, allowed=allowed_hosts)
    app.add_middleware(BodyLimitMiddleware, larger={"/api/v1/scans": read_scan.MAX_BYTES})
    app.add_middleware(SecurityHeadersMiddleware, docs=docs)
    app.add_middleware(CorrelationIdMiddleware)
    sign_ins = single_sign_on.SignIns()
    for error, code in ((ValidationError, 422), (NotFoundError, 404), (ConflictError, 409),
                        (AuthenticationError, 401), (PermissionDenied, 403)):
        app.add_exception_handler(error, _answer(code))

    @app.exception_handler(OperationalError)
    async def busy(_request: Request, exc: OperationalError) -> JSONResponse:
        if "locked" not in str(exc.orig) and "busy" not in str(exc.orig):
            raise exc
        return JSONResponse({"detail": "Another change is being stored. Nothing of this one was: try again."},
                            status_code=503, headers={"Retry-After": "10"})

    async def authorize(request: Request, authorization: Optional[str] = Header(None),
                        x_on_behalf_of: Optional[str] = Header(None),
                        x_change_reason: Optional[str] = Header(None)) -> None:
        role = ROLES.required(request.scope.get("endpoint"))
        caller = Caller(actor=am.local_actor, correlation_id=current(),
                        on_behalf_of=(x_on_behalf_of or "")[:200] or None,
                        reason=(x_change_reason or "")[:500] or None)
        am.begin_request(caller)
        if role is None:
            raise PermissionDenied("This route has no role and is refused.")
        if open_without_token:
            return
        token = (authorization or "")[7:].strip() if (authorization or "").lower().startswith("bearer ") else ""
        where = {"method": request.method, "path": request.url.path,
                 "address": single_sign_on.address(request)}
        try:
            who = am.resolve_bearer(token)
        except AuthenticationError:
            caller.actor = "anonymous"
            am.record_event("REFUSED", "request", None, {"why": "no valid token", **where})
            raise
        caller.actor, caller.actor_id, caller.role = who.actor, who.actor_id, who.role
        single_sign_on.record_sign_in(am, sign_ins, who, request,
                                      "session" if token.startswith(SESSION_TOKEN) else "API token")
        decision = ROLES.decide(who.role, role)
        if not decision:
            am.record_event("REFUSED", "request", None, {"why": decision.reason, **where})
            raise PermissionDenied(f"This needs the role {role}; you have {who.role}.")

    v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(authorize)])
    if sso is not None:
        app.include_router(single_sign_on.router(am, sso, ROLES, oidc_client, sign_ins))

    @v1.post("/auth/logout")
    @needs("viewer")
    def logout(authorization: Optional[str] = Header(None)) -> Any:
        """Ends the session the request was made with (a person's; an API token is revoked by an admin)."""
        token = (authorization or "")[7:].strip()
        if not token.startswith(SESSION_TOKEN):
            raise ValidationError("Only a session from single sign-on is ended here.")
        am.end_session(token)
        return {"signed_out": True}

    @app.get("/health")
    def health() -> Dict[str, Any]:
        return {"ok": True, "version": __version__}

    # -- controls ---------------------------------------------------------------------------------------------

    @v1.get("/controls")
    @needs("viewer")
    def list_controls(q: Optional[str] = None, framework: Optional[str] = None) -> Any:
        return as_dict(am.controls(q, framework))

    @v1.post("/controls", status_code=201)
    @needs("editor")
    def create_control(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.create_control(_pop(b, "key"), _pop(b, "title"), _pop(b, "description"), **b))

    @v1.get("/controls/status")
    @needs("viewer")
    def statuses(changed_since: Optional[str] = None) -> Any:
        return as_dict(am.statuses(_time(changed_since)))

    @v1.get("/controls/{control}")
    @needs("viewer")
    def get_control(control: str, within_days: int = Query(30, ge=1, le=366)) -> Any:
        return as_dict(am.control(control, within_days))

    @v1.get("/controls/{control}/status")
    @needs("viewer")
    def status(control: str) -> Any:
        return as_dict(am.status(control))

    @v1.patch("/controls/{control}")
    @needs("editor")
    def update_control(control: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_control(control, am.caller.reason, **body))

    @v1.post("/controls/{control}/versions", status_code=201)
    @needs("editor")
    def revise_control(control: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.revise_control(control, _pop(b, "description"), _pop(b, "reason"), **b))

    @v1.post("/controls/{control}/implementations", status_code=201)
    @needs("editor")
    def add_implementation(control: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.add_implementation(control, _pop(b, "scope"), **b))

    @v1.patch("/implementations/{implementation_id}")
    @needs("editor")
    def update_implementation(implementation_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_implementation(implementation_id, am.caller.reason, **body))

    @v1.get("/implementations/{implementation_id}/changes")
    @needs("viewer")
    def implementation_changes(implementation_id: str) -> Any:
        return as_dict(am.implementation_changes(implementation_id))

    @v1.post("/controls/{control}/tests", status_code=201)
    @needs("editor")
    def record_test(control: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.record_test(control, _pop(b, "method"), _pop(b, "result"), _pop(b, "performed_by"), **b))

    @v1.get("/sample-size")
    @needs("viewer")
    def sample_size(tolerable: float = sampling.TOLERABLE, confidence: float = sampling.CONFIDENCE,
                    population: Optional[int] = Query(None, le=10_000_000), expected: int = 0) -> Any:
        """How many items to test. Shares are between 0 and 1. Keeps nothing."""
        return sampling.sample_size(tolerable, confidence, population, expected)

    @v1.get("/sample-result")
    @needs("viewer")
    def sample_result(sample: int = Query(..., le=10_000_000), exceptions: int = Query(0, le=10_000),
                      population: Optional[int] = Query(None, le=10_000_000),
                      confidence: float = sampling.CONFIDENCE) -> Any:
        """The most that can be wrong among all the items, given what a random sample showed. Keeps nothing."""
        return sampling.what_it_shows(sample, exceptions, population, confidence)

    @v1.post("/controls/{control}/assessments", status_code=201)
    @needs("editor")
    def assess(control: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.assess(control, _pop(b, "dimension"), _pop(b, "conclusion"), _pop(b, "rationale"),
                                 _pop(b, "assessed_by"), **b))

    # -- control objectives ----------------------------------------------------------------------------------

    @v1.get("/objectives")
    @needs("viewer")
    def list_objectives(q: Optional[str] = None, framework: Optional[str] = None) -> Any:
        return as_dict(am.objectives(q, framework))

    @v1.post("/objectives", status_code=201)
    @needs("editor")
    def create_objective(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.create_objective(_pop(b, "key"), _pop(b, "title"), _pop(b, "statement"),
                                           _pop(b, "measure"), _pop(b, "target"), **b))

    @v1.get("/objectives/status")
    @needs("viewer")
    def objective_statuses() -> Any:
        return as_dict(am.objective_statuses())

    @v1.get("/objectives/{objective}")
    @needs("viewer")
    def get_objective(objective: str) -> Any:
        return as_dict(am.objective(objective))

    @v1.get("/objectives/{objective}/status")
    @needs("viewer")
    def objective_status(objective: str) -> Any:
        return as_dict(am.objective_status(objective))

    @v1.patch("/objectives/{objective}")
    @needs("editor")
    def update_objective(objective: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_objective(objective, am.caller.reason, **body))

    @v1.post("/objectives/{objective}/versions", status_code=201)
    @needs("editor")
    def revise_objective(objective: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.revise_objective(objective, _pop(b, "reason"), **b))

    @v1.post("/objectives/{objective}/measurements", status_code=201)
    @needs("editor")
    def record_measurement(objective: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.record_measurement(objective, _pop(b, "value"), _pop(b, "measured_by"), **b))

    @v1.post("/objectives/{objective}/assessments", status_code=201)
    @needs("editor")
    def assess_objective(objective: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.assess_objective(objective, _pop(b, "conclusion"), _pop(b, "rationale"),
                                           _pop(b, "assessed_by"), **b))

    # -- policies and exceptions ---------------------------------------------------------------------------

    @v1.get("/policies")
    @needs("viewer")
    def list_policies(q: Optional[str] = None) -> Any:
        return as_dict(am.policies(q))

    @v1.post("/policies", status_code=201)
    @needs("editor")
    def create_policy(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.create_policy(_pop(b, "key"), _pop(b, "title"), _pop(b, "owner"), _pop(b, "requires"),
                                        _pop(b, "reference"), _pop(b, "written_by"), **b))

    @v1.get("/policies/{policy}")
    @needs("viewer")
    def get_policy(policy: str) -> Any:
        return as_dict(am.policy(policy))

    @v1.patch("/policies/{policy}")
    @needs("editor")
    def update_policy(policy: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_policy(policy, am.caller.reason, **body))

    @v1.post("/policies/{policy}/versions", status_code=201)
    @needs("editor")
    def revise_policy(policy: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.revise_policy(policy, _pop(b, "reason"), _pop(b, "written_by"), **b))

    @v1.post("/policies/{policy}/decisions", status_code=201)
    @needs("editor")
    def decide_policy(policy: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.decide_policy(policy, _pop(b, "version"), _pop(b, "decision"), _pop(b, "decided_by"), **b))

    @v1.post("/policies/{policy}/exceptions", status_code=201)
    @needs("editor")
    def request_exception(policy: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.request_exception(policy, _pop(b, "key"), _pop(b, "what"), _pop(b, "scope"),
                                            _pop(b, "reason"), _pop(b, "until"), _pop(b, "requested_by"), **b))

    @v1.get("/exceptions")
    @needs("viewer")
    def list_exceptions(policy: Optional[str] = None, control: Optional[str] = None) -> Any:
        return as_dict(am.exceptions(policy, control))

    @v1.post("/exceptions/{exception}/decisions", status_code=201)
    @needs("editor")
    def decide_exception(exception: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.decide_exception(exception, _pop(b, "decision"), _pop(b, "decided_by"), **b))

    # -- rules -----------------------------------------------------------------------------------------------

    @v1.get("/rules")
    @needs("viewer")
    def list_rules(q: Optional[str] = None) -> Any:
        return as_dict(am.rules(q))

    @v1.post("/rules", status_code=201)
    @needs("editor")
    def create_rule(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.create_rule(_pop(b, "key"), _pop(b, "title"), _pop(b, "kind"), _pop(b, "owner"),
                                      _pop(b, "days"), **b))

    @v1.get("/rules/{rule}")
    @needs("viewer")
    def get_rule(rule: str) -> Any:
        return as_dict(am.rule(rule))

    @v1.patch("/rules/{rule}")
    @needs("editor")
    def update_rule(rule: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_rule(rule, am.caller.reason, **body))

    @v1.post("/rules/{rule}/versions", status_code=201)
    @needs("editor")
    def revise_rule(rule: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.revise_rule(rule, _pop(b, "reason"), **b))

    @v1.post("/rule-checks")
    @needs("editor")
    def check_rules() -> Any:
        return as_dict(am.check_rules())

    # -- vulnerability scans ---------------------------------------------------------------------------------

    @v1.get("/scan-sources")
    @needs("viewer")
    def list_scan_sources() -> Any:
        return as_dict(am.scan_sources())

    @v1.get("/scan-sources/{source}")
    @needs("viewer")
    def get_scan_source(source: str, worst: int = 200) -> Any:
        return as_dict(am.scan_source(source, worst))

    @v1.patch("/scan-sources/{source}")
    @needs("editor")
    def update_scan_source(source: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_scan_source(source, am.caller.reason, **body))

    @v1.post("/scan-sources/{source}/confirm")
    @needs("editor")
    def confirm_scan(source: str, body: Dict[str, Any] = Body(...)) -> Any:
        """Hosts that a complete scan did not have are gone, or an empty scan was right: {"reason": how you know}."""
        return as_dict(am.confirm_scan(source, _pop(dict(body), "reason")))

    @v1.post("/scans", status_code=201)
    @needs("editor")
    def store_scan(body: Dict[str, Any] = Body(...)) -> Any:
        """A scan from a program: its vulnerabilities as a list, not a file."""
        b = dict(body)
        file = read_scan.from_records(_pop(b, "vulnerabilities"), b.pop("date_order", None))
        unknown = set(b) - {"source", "scanned_on", "complete", "control_ids"}
        if unknown:
            raise ValidationError(f"Unknown fields: {', '.join(sorted(unknown))}.")
        return as_dict(am.store_scan(file, _pop(b, "source"), _pop(b, "scanned_on"), **b))

    # -- findings, reports, evidence ------------------------------------------------------------------------

    @v1.get("/findings")
    @needs("viewer")
    def list_findings(state: Optional[str] = None, control: Optional[str] = None) -> Any:
        return as_dict(am.findings(state, control))

    @v1.post("/findings", status_code=201)
    @needs("editor")
    def create_finding(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.create_finding(_pop(b, "key"), _pop(b, "title"), **b))

    @v1.patch("/findings/{finding_id}")
    @needs("editor")
    def update_finding(finding_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_finding(finding_id, am.caller.reason, **body))

    @v1.get("/findings/{finding_id}/deadlines")
    @needs("viewer")
    def deadline_changes(finding_id: str) -> Any:
        return as_dict(am.deadline_changes(finding_id))

    @v1.post("/findings/{finding_id}/state")
    @needs("editor")
    def set_finding_state(finding_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.set_finding_state(finding_id, _pop(b, "state"), **b))

    @v1.get("/tasks")
    @needs("viewer")
    def list_tasks(finding: Optional[str] = None, owner: Optional[str] = None,
                   within_days: Optional[int] = None) -> Any:
        return as_dict(am.tasks(finding, owner, within_days))

    @v1.post("/findings/{finding_id}/tasks", status_code=201)
    @needs("editor")
    def create_task(finding_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.create_task(finding_id, _pop(b, "what"), **b))

    @v1.patch("/tasks/{task_id}")
    @needs("editor")
    def update_task(task_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        return as_dict(am.update_task(task_id, am.caller.reason, **body))

    @v1.post("/tasks/{task_id}/state")
    @needs("editor")
    def set_task_state(task_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.set_task_state(task_id, _pop(b, "state"), **b))

    @v1.post("/tasks/{task_id}/done")
    @needs("editor")
    def report_task(task_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.report_task(task_id, _pop(b, "done_by"), _pop(b, "outcome"), **b))

    @v1.post("/tasks/{task_id}/decisions")
    @needs("editor")
    def decide_task(task_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.decide_task(task_id, _pop(b, "version"), _pop(b, "decision"), _pop(b, "decided_by"), **b))

    @v1.get("/reports")
    @needs("viewer")
    def list_reports() -> Any:
        return as_dict(am.reports())

    @v1.post("/reports", status_code=201)
    @needs("editor")
    def register_report(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.register_report(_pop(b, "title"), _pop(b, "kind"), _pop(b, "reference"), **b))

    @v1.get("/reports/{report_id}/history")
    @needs("viewer")
    def report_history(report_id: str) -> Any:
        return as_dict(am.report_history(report_id))

    @v1.post("/reports/{report_id}/review")
    @needs("editor")
    def review_report(report_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.review_report(report_id, _pop(b, "conclusion"), _pop(b, "reviewed_by"), **b))

    @v1.get("/evidence")
    @needs("viewer")
    def list_evidence(control: Optional[str] = None) -> Any:
        return as_dict(am.evidence(control))

    @v1.post("/evidence", status_code=201)
    @needs("editor")
    def register_evidence(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.register_evidence(_pop(b, "title"), _pop(b, "reference"), **b))

    @v1.get("/evidence/{evidence_id}")
    @needs("viewer")
    def evidence_history(evidence_id: str) -> Any:
        return as_dict(am.evidence_history(evidence_id))

    @v1.post("/evidence/{evidence_id}/correct")
    @needs("editor")
    def correct_evidence(evidence_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.correct_evidence(evidence_id, _pop(b, "reason"), **b))

    @v1.post("/evidence/{evidence_id}/review")
    @needs("editor")
    def review_evidence(evidence_id: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.review_evidence(evidence_id, _pop(b, "state"), _pop(b, "reviewed_by"), **b))

    # -- overview, export, audit --------------------------------------------------------------------------

    @v1.get("/overview")
    @needs("viewer")
    def overview(within_days: int = Query(30, ge=1, le=366)) -> Any:
        return as_dict(am.overview(within_days))

    @v1.get("/export.csv")
    @needs("viewer")
    def export_csv(danish_excel: bool = False) -> Response:
        """danish_excel: separated with ; and with 1234,5, and with a BOM, so that it opens in columns there."""
        text = csv_text(am.export_rows(), am.EXPORT_COLUMNS, danish_excel)
        am.record_event("EXPORT", "controls", None, {"format": "csv", "rows": text.count("\n") - 1})
        return Response("\ufeff" + text if danish_excel else text,
                        media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="controls.csv"'})

    @v1.get("/audit-log")
    @needs("admin")
    def audit_log(entity_type: Optional[str] = None, entity_id: Optional[str] = None,
                  limit: int = Query(200, ge=1, le=10_000)) -> Any:
        return am.audit_log(entity_type=entity_type, entity_id=entity_id, limit=limit)

    @v1.get("/audit-log/verify")
    @needs("viewer")
    def verify_audit() -> Any:
        return am.verify_audit()

    app.include_router(v1)
    return app


PUBLIC = single_sign_on.PUBLIC   # before anyone has signed in


def _answer(code: int) -> Callable[..., Any]:
    async def handler(_: Request, exc: Exception) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"} if code == 401 else None
        return JSONResponse(status_code=code, content={"detail": str(exc)}, headers=headers)
    return handler


def _pop(body: Dict[str, Any], key: str) -> Any:
    if key not in body:
        raise ValidationError(f"{key} is missing.")
    return body.pop(key)


def _time(value: Optional[str]) -> Optional[dt.datetime]:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError("changed_since must be an ISO time, e.g. 2026-12-21T09:00:00Z.") from None
