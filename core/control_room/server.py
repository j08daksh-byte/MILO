"""
MILO M13 Control Room — Localhost-Only FastAPI Application Server.

Security guarantees:
- Intended solely for 127.0.0.1 loopback binding.
- Validates Host header strictly against 127.0.0.1 / localhost.
- Enforces anti-CSRF Origin / Referer / Sec-Fetch-Site checks (403 on external origins).
- Authenticates browser and API sessions using a per-instance high-entropy session
  token, HttpOnly SameSite=Strict cookie, and X-MILO-Token header on mutations.
- Strict Content-Security-Policy with zero inline scripts or styles.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..self_dev.gate import GateApprovalError
from ..self_dev.goal_intake import GoalValidationError
from ..self_dev.patch_pipeline import PatchPipelineError
from .service import ControlRoomService


STATIC_DIR = (Path(__file__).resolve().parent / "static").resolve()
_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


class ProposalDecisionBody(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    notes: Optional[str] = Field(default=None, max_length=1000)
    confirm: bool = False


class SubtaskDecisionBody(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    notes: Optional[str] = Field(default=None, max_length=1000)
    confirm: bool = False


class NotificationPrefsBody(BaseModel):
    task_completed: Optional[bool] = None
    approval_required: Optional[bool] = None
    critical_errors: Optional[bool] = None
    routine_progress: Optional[bool] = None
    do_not_disturb: Optional[bool] = None
    sound_enabled: Optional[bool] = None


class NotificationsReadBody(BaseModel):
    ids: List[str] = Field(default_factory=list)
    read: bool = True


class NotificationResolveBody(BaseModel):
    state: str = Field(default="RESOLVED", pattern="^(OPEN|ACKNOWLEDGED|RESOLVED)$")
    note: Optional[str] = Field(default=None, max_length=600)


class RunnerControlBody(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=400)
    confirm: bool = False


class GoalSubmitBody(BaseModel):
    template: str = Field(default="dev_goal", max_length=64)
    goal_text: Optional[str] = Field(default=None, max_length=1000)
    goal_key: Optional[str] = Field(default=None, max_length=120)
    title: Optional[str] = Field(default=None, max_length=200)
    approved: bool = False
    with_approval_gate: bool = False
    milestone_id: Optional[str] = Field(default=None, max_length=96)


class SiteGenerateBody(BaseModel):
    brand_name: Optional[str] = Field(default=None, max_length=120)
    tagline: Optional[str] = Field(default=None, max_length=200)
    industry: Optional[str] = Field(default=None, max_length=80)
    description: Optional[str] = Field(default=None, max_length=1000)


class ChatMessageBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    confirm_goal_submit: bool = False
    allow_ai: bool = False


class CampaignDecideBody(BaseModel):
    decision: str = Field(..., pattern=r"^(?i)(APPROVED|REJECTED)$")
    notes: Optional[str] = None


class AuthUnlockBody(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)


class CredentialOnboardBody(BaseModel):
    provider_id: str = Field(..., pattern="^(gemini_api|openrouter|cerebras)$")
    api_key: str = Field(..., min_length=10, max_length=512)


class RouteEvaluateBody(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=2000)
    data_classification: Optional[str] = Field(default=None, pattern="^(PUBLIC_SYNTHETIC|INTERNAL_WORKSPACE|CONFIDENTIAL_PRIVATE)$")
    requires_coding_tools: Optional[bool] = None
    consequential: bool = False
    high_risk: bool = False
    speed_priority: bool = False
    probe_runtime: bool = False


def _derive_csrf_token(session_token: str) -> str:
    return hmac.new(
        session_token.encode("utf-8"),
        b"milo-control-room-csrf-v1",
        hashlib.sha256,
    ).hexdigest()


def _extract_hostname(host_or_url: str, *, is_url: bool = False) -> str:
    val = (host_or_url or "").strip()
    if not val:
        return ""
    if is_url:
        parsed = urlparse(val)
        return (parsed.hostname or "").lower()
    # Host header may be host:port
    if val.startswith("["):
        return val.split("]")[0].lstrip("[").lower()
    return val.split(":")[0].lower()


def _is_loopback_origin_or_referer(request: Request) -> bool:
    origin = request.headers.get("origin")
    if origin is not None:
        if origin == "null":
            return False
        if _extract_hostname(origin, is_url=True) not in _ALLOWED_HOSTS:
            return False
    referer = request.headers.get("referer")
    if referer is not None:
        if _extract_hostname(referer, is_url=True) not in _ALLOWED_HOSTS:
            return False
    sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch and sec_fetch not in ("same-origin", "same-site", "none"):
        return False
    return True


def _apply_security_headers(response: Response, *, is_api_or_html: bool = False) -> Response:
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'; "
        "form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if is_api_or_html:
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


def create_app(
    workspace_root: str | Path,
    *,
    session_token: Optional[str] = None,
) -> FastAPI:
    service = ControlRoomService(workspace_root=workspace_root)
    token = session_token or secrets.token_urlsafe(32)
    csrf_expected = _derive_csrf_token(token)

    app = FastAPI(
        title="MILO Control Room V1",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.service = service
    app.state.session_token = token
    app.state.csrf_token = csrf_expected

    from ..assistant.reminder_manager import ReminderManager
    from ..assistant.scheduler import ScheduledReminderDeliveryWorker

    reminder_worker = ScheduledReminderDeliveryWorker(
        ReminderManager(service.ws),
        interval_seconds=15.0,
    )
    app.state.reminder_worker = reminder_worker

    @app.on_event("startup")
    def _start_reminder_worker() -> None:
        import os

        if os.environ.get("MILO_DISABLE_BACKGROUND_REMINDER_WORKER") == "1":
            return
        try:
            reminder_worker.tick()
        except Exception:
            pass
        reminder_worker.start()

    @app.on_event("shutdown")
    def _stop_reminder_worker() -> None:
        reminder_worker.stop()

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        host_hdr = request.headers.get("host", "")
        if _extract_hostname(host_hdr, is_url=False) not in _ALLOWED_HOSTS:
            resp = JSONResponse({"detail": "Forbidden Host header"}, status_code=403)
            return _apply_security_headers(resp, is_api_or_html=True)

        if not _is_loopback_origin_or_referer(request):
            resp = JSONResponse({"detail": "Forbidden cross-origin request"}, status_code=403)
            return _apply_security_headers(resp, is_api_or_html=True)

        path = request.url.path
        if path.startswith("/api/") and path != "/api/auth/unlock":
            hdr_token = request.headers.get("x-milo-token") or ""
            cookie_token = request.cookies.get("milo_cr_session") or ""
            cookie_valid = bool(cookie_token) and hmac.compare_digest(cookie_token, token)
            header_valid = bool(hdr_token) and (
                hmac.compare_digest(hdr_token, token)
                or hmac.compare_digest(hdr_token, csrf_expected)
            )

            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                if not header_valid or (not cookie_valid and not hmac.compare_digest(hdr_token, token)):
                    resp = JSONResponse(
                        {"detail": "Unauthorized: missing or invalid X-MILO-Token header"},
                        status_code=401,
                    )
                    return _apply_security_headers(resp, is_api_or_html=True)
            else:
                if not (cookie_valid or header_valid):
                    resp = JSONResponse(
                        {"detail": "Unauthorized: Control Room session required"},
                        status_code=401,
                    )
                    return _apply_security_headers(resp, is_api_or_html=True)

        response = await call_next(request)
        is_dynamic = path.startswith("/api/") or path in ("/", "/healthz")
        return _apply_security_headers(response, is_api_or_html=is_dynamic)

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/healthz")
    def healthz() -> Dict[str, str]:
        return {"status": "ok", "service": "milo-control-room"}

    @app.get("/")
    def index(bootstrap: Optional[str] = Query(default=None)):
        if bootstrap is not None:
            if not hmac.compare_digest(bootstrap, token):
                raise HTTPException(status_code=403, detail="Invalid bootstrap session token")
            resp = RedirectResponse(url="/", status_code=303)
            resp.set_cookie(
                key="milo_cr_session",
                value=token,
                httponly=True,
                samesite="strict",
                path="/",
            )
            return resp
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.post("/api/auth/unlock")
    def unlock_session(body: AuthUnlockBody):
        if not hmac.compare_digest(body.token.strip(), token):
            raise HTTPException(status_code=403, detail="Invalid session token")
        resp = JSONResponse({"authenticated": True, "csrf_token": csrf_expected})
        resp.set_cookie(
            key="milo_cr_session",
            value=token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return resp

    @app.get("/api/session")
    def get_session_info():
        return {
            "authenticated": True,
            "csrf_token": csrf_expected,
            "workspace_root": str(service.ws),
        }

    def _map_domain_error(exc: Exception) -> HTTPException:
        if isinstance(exc, HTTPException):
            return exc
        if isinstance(exc, PermissionError):
            return HTTPException(status_code=403, detail=str(exc))
        if isinstance(exc, (KeyError, FileNotFoundError)):
            return HTTPException(status_code=404, detail=str(exc))
        if isinstance(exc, (ValueError, GoalValidationError, GateApprovalError, PatchPipelineError)):
            return HTTPException(status_code=400, detail=str(exc))
        return HTTPException(status_code=500, detail=f"Control Room error: {exc}")

    @app.get("/api/overview")
    def api_overview():
        try:
            return service.get_overview()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/missions")
    def api_missions(
        group: Optional[str] = Query(default=None),
        search: Optional[str] = Query(default=None),
    ):
        try:
            return service.list_missions(group=group, search=search)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/approvals")
    def api_approvals(include_all: bool = Query(default=True)):
        try:
            return service.list_approvals(include_all=include_all)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/approvals/proposals/{proposal_id}/decide")
    def api_decide_proposal(proposal_id: str, body: ProposalDecisionBody):
        try:
            return service.decide_proposal(
                proposal_id=proposal_id,
                decision=body.decision,
                notes=body.notes,
                confirm=body.confirm,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/approvals/subtasks/{milestone_id}/{subtask_id}/decide")
    def api_decide_subtask(milestone_id: str, subtask_id: str, body: SubtaskDecisionBody):
        try:
            return service.decide_subtask(
                milestone_id=milestone_id,
                subtask_id=subtask_id,
                decision=body.decision,
                notes=body.notes,
                confirm=body.confirm,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/notifications")
    def api_notifications(parent_mission_id: Optional[str] = Query(default=None)):
        try:
            return service.list_notifications(parent_mission_id=parent_mission_id)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/notifications/preferences")
    def api_notification_prefs(body: NotificationPrefsBody):
        try:
            updates = {k: v for k, v in body.model_dump().items() if v is not None}
            return {"preferences": service.update_notification_preferences(updates)}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/notifications/read")
    def api_notifications_read(body: NotificationsReadBody):
        try:
            return service.mark_notifications_read(body.ids, read=body.read)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/notifications/{item_id}/resolve")
    def api_notifications_resolve(item_id: str, body: NotificationResolveBody):
        try:
            return service.resolve_notification(item_id=item_id, state=body.state, note=body.note)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/audio/test")
    def api_audio_test():
        try:
            from core.self_dev.audio_notifier import test_sound
            return test_sound(workspace_root=service.workspace_root)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/system")
    def api_system(refresh_scheduler: bool = Query(default=False)):
        try:
            return service.get_system_control_state(refresh_scheduler=refresh_scheduler)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/control/{action}")
    def api_control(action: str, body: RunnerControlBody):
        try:
            return service.control_runner(action=action, reason=body.reason, confirm=body.confirm)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/goals/catalog")
    def api_goals_catalog():
        try:
            return service.get_goal_catalog()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/goals/submit")
    def api_goals_submit(body: GoalSubmitBody):
        try:
            return service.submit_goal(
                goal_text=body.goal_text,
                template=body.template,
                goal_key=body.goal_key,
                title=body.title,
                approved=body.approved,
                with_approval_gate=body.with_approval_gate,
                milestone_id=body.milestone_id,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/chat")
    def api_chat_history(limit: int = Query(default=80, ge=1, le=200)):
        try:
            return {"messages": service.chat_service.list_messages(limit=limit)}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/chat")
    def api_chat_post(body: ChatMessageBody):
        try:
            return service.chat_service.handle_user_message(
                body.text,
                confirm_goal_submit=body.confirm_goal_submit,
                allow_ai=body.allow_ai,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/memory")
    def api_memory():
        try:
            return service.list_memory_and_workspaces()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/briefings/latest")
    def api_briefing_latest():
        try:
            return {"briefing": service.get_latest_briefing()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/briefings")
    def api_briefings_list(limit: int = Query(default=10, ge=1, le=50)):
        try:
            briefings = service.list_briefings(limit=limit)
            return {"briefings": briefings, "count": len(briefings)}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/briefings/generate")
    def api_briefing_generate():
        try:
            briefing = service.generate_briefing(generation_type="ON_DEMAND")
            return {"status": "SUCCESS", "briefing": briefing}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/sites")
    def api_sites_list():
        try:
            sites = service.list_sites()
            return {"sites": sites, "count": len(sites)}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/sites/generate")
    def api_sites_generate(body: Optional[SiteGenerateBody] = None):
        try:
            b_name = body.brand_name if body else None
            t_line = body.tagline if body else None
            ind = body.industry if body else None
            desc = body.description if body else None
            record = service.generate_site(
                brand_name=b_name,
                tagline=t_line,
                industry=ind,
                description=desc,
            )
            return {"status": "SUCCESS", "site": record}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/sites/{site_id}")
    def api_site_get(site_id: str):
        try:
            site = service.get_site(site_id)
            if not site:
                raise HTTPException(status_code=404, detail=f"Site '{site_id}' not found")
            return {"site": site}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/sites/{site_id}/quality")
    def api_site_quality(site_id: str):
        try:
            return {"site_id": site_id, "quality_checklist": service.get_site_quality(site_id)}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/sites/{site_id}/screenshots/{filename}")
    def api_site_screenshot(site_id: str, filename: str):
        try:
            shot_path = service.get_site_screenshot_path(site_id, filename)
            if not shot_path or not shot_path.exists():
                raise HTTPException(status_code=404, detail=f"Screenshot '{filename}' not found for site '{site_id}'")
            return FileResponse(str(shot_path), media_type="image/png")
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/sites/{site_id}/preview")
    def api_site_preview(site_id: str):
        try:
            res = service.start_site_preview(site_id)
            return {"status": "SUCCESS", "preview": res}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/bridge/status")
    def api_bridge_status():
        try:
            return service.get_bridge_status()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/bridge/objectives")
    def api_bridge_objectives(limit: int = Query(default=50, ge=1, le=200)):
        try:
            objs = service.list_bridge_objectives(limit=limit)
            return {"objectives": objs, "count": len(objs)}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/campaign/active")
    def api_campaign_active():
        try:
            return {"campaign": service.get_active_campaign()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/campaign/{campaign_id}/decide")
    def api_campaign_decide(campaign_id: str, body: CampaignDecideBody):
        try:
            return service.decide_campaign(campaign_id, decision=body.decision, notes=body.notes)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/credentials/status")
    def api_credentials_status(probe_runtime: bool = Query(default=True)):
        try:
            return service.get_credentials_and_routing_status(probe_runtime=probe_runtime)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/credentials/onboard")
    def api_credentials_onboard(body: CredentialOnboardBody):
        try:
            return service.onboard_credential(provider_id=body.provider_id, api_key=body.api_key)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/routing/evaluate")
    def api_routing_evaluate(body: RouteEvaluateBody):
        try:
            return service.evaluate_route(
                prompt=body.prompt,
                data_classification=body.data_classification,
                requires_coding_tools=body.requires_coding_tools,
                consequential=body.consequential,
                high_risk=body.high_risk,
                speed_priority=body.speed_priority,
                probe_runtime=body.probe_runtime,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    return app

