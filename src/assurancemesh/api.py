"""
AssuranceMesh's API, /api/v1. Every route says which role it needs; one that does not is refused.

ContractMesh and RiskMesh read what they need with a viewer token:
  GET /api/v1/controls/{id}/status            the latest conclusion per dimension, tests and open findings
  GET /api/v1/controls/status?changed_since=  the same for every control changed since then
"""

import datetime as dt
from typing import Any, Callable, Dict, Optional

from coremesh.caller import Caller
from coremesh.errors import AuthenticationError, ConflictError, NotFoundError, PermissionDenied, ValidationError
from coremesh.export import csv_text
from coremesh.http.body_limit import BodyLimitMiddleware
from coremesh.http.correlation import CorrelationIdMiddleware, current
from coremesh.http.headers import SecurityHeadersMiddleware
from coremesh.http.host_check import HostCheckMiddleware
from coremesh.oidc import STATE_TTL, OidcClient, PendingLogin
from fastapi import APIRouter, Body, Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import inspect as sa_inspect

from . import models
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
    app.add_middleware(BodyLimitMiddleware, larger={})
    app.add_middleware(SecurityHeadersMiddleware, docs=docs)
    app.add_middleware(CorrelationIdMiddleware)
    for error, code in ((ValidationError, 422), (NotFoundError, 404), (ConflictError, 409),
                        (AuthenticationError, 401), (PermissionDenied, 403)):
        app.add_exception_handler(error, _answer(code))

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
                 "address": request.client.host if request.client else "-"}
        try:
            who = am.resolve_bearer(token)
        except AuthenticationError:
            caller.actor = "anonymous"
            am.record_event("REFUSED", "request", None, {"why": "no valid token", **where})
            raise
        caller.actor, caller.actor_id, caller.role = who.actor, who.actor_id, who.role
        decision = ROLES.decide(who.role, role)
        if not decision:
            am.record_event("REFUSED", "request", None, {"why": decision.reason, **where})
            raise PermissionDenied(f"This needs the role {role}; you have {who.role}.")

    v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(authorize)])
    if sso is not None:
        app.include_router(_sso_routes(am, sso, oidc_client or OidcClient(sso.oidc)))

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

    @v1.post("/controls/{control}/tests", status_code=201)
    @needs("editor")
    def record_test(control: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.record_test(control, _pop(b, "method"), _pop(b, "result"), _pop(b, "performed_by"), **b))

    @v1.post("/controls/{control}/assessments", status_code=201)
    @needs("editor")
    def assess(control: str, body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.assess(control, _pop(b, "dimension"), _pop(b, "conclusion"), _pop(b, "rationale"),
                                 _pop(b, "assessed_by"), **b))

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

    @v1.get("/reports")
    @needs("viewer")
    def list_reports() -> Any:
        return as_dict(am.reports())

    @v1.post("/reports", status_code=201)
    @needs("editor")
    def register_report(body: Dict[str, Any] = Body(...)) -> Any:
        b = dict(body)
        return as_dict(am.register_report(_pop(b, "title"), _pop(b, "kind"), _pop(b, "reference"), **b))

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
    def export_csv() -> Response:
        text = csv_text(am.export_rows(), am.EXPORT_COLUMNS)
        am.record_event("EXPORT", "controls", None, {"format": "csv", "rows": text.count("\n") - 1})
        return Response(text, media_type="text/csv; charset=utf-8",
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


PUBLIC = ("/api/v1/auth/oidc/login", "/api/v1/auth/oidc/callback")   # before anyone has signed in


def _sso_routes(am: AssuranceMesh, sso: SsoSettings, client: Any) -> APIRouter:
    """Sign-in with the identity provider. The answer to the callback is the session token, shown once."""
    router = APIRouter(prefix="/api/v1/auth/oidc")
    cookie_path = "/api/v1/auth/oidc"

    @router.get("/login")
    def login() -> Any:
        url, cookie = client.begin()
        response = RedirectResponse(url, status_code=302)
        response.set_cookie(client.cookie, cookie, max_age=STATE_TTL, path=cookie_path, httponly=True,
                            secure=client.secure, samesite="lax")
        return response

    @router.get("/callback")
    def callback(request: Request, code: str = "", state: str = "", error: str = "") -> Any:
        am.begin_request(Caller(actor="anonymous", correlation_id=current()))
        if error or not code:
            raise AuthenticationError("The identity provider did not sign you in.")
        pending = PendingLogin.from_cookie(request.cookies.get(client.cookie), state)
        identity = client.to_identity(client.complete(code, pending))
        role = sso.role_for(identity.claims, ROLES)
        if role is None:
            am.record_event("REFUSED", "request", None, {
                "why": "single sign-on gave no role", "user": identity.username,
                "external_id": identity.external_id, "address": request.client.host if request.client else "-"})
            raise PermissionDenied(f"{identity.username} has no role in AssuranceMesh; ask an administrator.")
        session = am.start_session(identity.external_id, identity.username, role, sso.session_hours)
        response = JSONResponse(session, headers={"Cache-Control": "no-store"})
        response.delete_cookie(client.cookie, path=cookie_path, secure=client.secure, httponly=True)
        return response

    return router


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
