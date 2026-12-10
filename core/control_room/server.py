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
import json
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
from .service import ControlRoomService, SAFE_ID_RE


def _assert_safe_id(value: str, label: str = "id") -> str:
    clean = str(value or "").strip()
    if not SAFE_ID_RE.fullmatch(clean) or ".." in clean or "/" in clean or "\\" in clean:
        raise HTTPException(status_code=400, detail=f"Invalid {label}")
    return clean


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
    ids: List[str] = Field(default_factory=list, max_length=200)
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
    text: str = Field(..., min_length=1, max_length=16000)
    confirm_goal_submit: bool = False
    allow_ai: bool = False
    thread_id: Optional[str] = Field(default=None, max_length=64)
    lane: Optional[str] = Field(default=None, pattern="^(personal|dev_synthetic)$")
    reasoning_mode: str = Field(default="auto", pattern="^(auto|instant|deep)$")


class ChatThreadCreateBody(BaseModel):
    title: str = Field(default="New conversation", min_length=1, max_length=80)
    lane: str = Field(default="personal", pattern="^(personal|dev_synthetic)$")
    project_id: Optional[str] = Field(default=None, max_length=64)


class ChatThreadRenameBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=80)


class ChatThreadPinBody(BaseModel):
    pinned: bool = True


class ProjectCreateBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


class ProjectRenameBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


class ThreadProjectAssignBody(BaseModel):
    project_id: Optional[str] = Field(default=None, max_length=64)


class AgentCreateBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    role: str = Field(default="Specialist Agent", max_length=120)
    capabilities: Optional[List[str]] = Field(default=None, max_length=20)


class AgentRunBody(BaseModel):
    task: str = Field(..., min_length=1, max_length=2000)
    allow_ai: bool = False


class AgentChatBody(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    allow_ai: bool = False


class AgentAutoLoopBody(BaseModel):
    enabled: bool = True
    interval_minutes: int = Field(default=15, ge=1, le=120)
    stop_when_client_found: bool = True


class PortalIntakeBody(BaseModel):
    client_name: str = Field(..., min_length=1, max_length=120)
    company_name: str = Field(..., min_length=1, max_length=120)
    contact_email: str = Field(..., min_length=3, max_length=200)
    project_title: str = Field(..., min_length=1, max_length=200)
    notes: Optional[str] = Field(default="", max_length=2000)
    budget_usd: Optional[float] = Field(default=None, gt=0)


class PortalProjectStatusBody(BaseModel):
    status: str = Field(..., min_length=1, max_length=32)


class CompanionTaskCreateBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    deadline_hint: Optional[str] = Field(default=None, max_length=120)


class CompanionTaskPatchBody(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    status: Optional[str] = Field(default=None, max_length=32)
    priority: Optional[str] = Field(default=None, max_length=16)
    target_deadline: Optional[str] = Field(default=None, max_length=64)
    clear_deadline: bool = False


class OutreachDiscoverBody(BaseModel):
    niche: str = Field(..., min_length=1, max_length=120)
    region: str = Field(default="local", max_length=120)
    scope: str = Field(default="local", pattern="^(local|national|international)$")
    limit: int = Field(default=6, ge=1, le=30)


class MailConfigBody(BaseModel):
    email_address: str = Field(..., min_length=5, max_length=200)
    app_password: str = Field(..., min_length=8, max_length=200)
    smtp_host: str = Field(default="smtp.gmail.com", max_length=120)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    imap_host: str = Field(default="imap.gmail.com", max_length=120)


class OutreachDraftActionBody(BaseModel):
    confirm: bool = False


class OutreachTriageBody(BaseModel):
    from_email: str = Field(..., min_length=3, max_length=200)
    incoming_message: str = Field(..., min_length=1, max_length=2000)
    company: str = Field(default="", max_length=120)
    region: str = Field(default="", max_length=120)


class FeatureApproveBody(BaseModel):
    confirm: bool = False


class VoicePrefsBody(BaseModel):
    cloud_stt_opt_in: bool


class VoiceSpeakBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    rate: int = Field(default=1, ge=-4, le=4)
    dry_run: bool = False


class CampaignDecideBody(BaseModel):
    decision: str = Field(..., pattern=r"^(?i)(APPROVED|REJECTED)$")
    notes: Optional[str] = Field(default=None, max_length=1000)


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
        is_dynamic = path.startswith("/api/") or path in ("/", "/healthz", "/favicon.ico") or path.endswith((".js", ".css", ".html", ".ico", ".png"))
        return _apply_security_headers(response, is_api_or_html=is_dynamic)

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/healthz")
    def healthz() -> Dict[str, str]:
        return {"status": "ok", "service": "milo-control-room"}

    @app.get("/favicon.ico")
    def favicon():
        ico_path = STATIC_DIR / "milo_companion_v2.ico"
        if ico_path.exists():
            return FileResponse(str(ico_path), media_type="image/x-icon")
        return FileResponse(str(STATIC_DIR / "favicon.svg"), media_type="image/svg+xml")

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

    _unlock_failures: List[float] = []

    @app.post("/api/auth/unlock")
    def unlock_session(body: AuthUnlockBody):
        import time as _time
        now_t = _time.monotonic()
        _unlock_failures[:] = [t for t in _unlock_failures if (now_t - t) < 60.0]
        if len(_unlock_failures) >= 10:
            raise HTTPException(status_code=429, detail="Too many unlock attempts; retry in 60 seconds")
        if not hmac.compare_digest(body.token.strip(), token):
            _unlock_failures.append(now_t)
            raise HTTPException(status_code=403, detail="Invalid session token")
        _unlock_failures.clear()
        resp = JSONResponse({"authenticated": True, "csrf_token": csrf_expected})
        resp.set_cookie(
            key="milo_cr_session",
            value=token,
            max_age=30 * 86400,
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
    def api_overview(compact: bool = Query(default=False)):
        try:
            return service.get_overview(compact=compact)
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
                proposal_id=_assert_safe_id(proposal_id, "proposal_id"),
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
                milestone_id=_assert_safe_id(milestone_id, "milestone_id"),
                subtask_id=_assert_safe_id(subtask_id, "subtask_id"),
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
            return service.resolve_notification(item_id=_assert_safe_id(item_id, "item_id"), state=body.state, note=body.note)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/audio/test")
    def api_audio_test():
        try:
            from core.self_dev.audio_notifier import test_sound
            return test_sound(workspace_root=service.ws)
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
    def api_chat_history(
        limit: int = Query(default=80, ge=1, le=200),
        thread_id: Optional[str] = Query(default=None, max_length=64),
        lane: Optional[str] = Query(default=None, max_length=24),
    ):
        try:
            threads_info = service.chat_service.list_threads(lane=lane)
            eff_tid = thread_id or threads_info["active_thread_id"]
            return {
                "messages": service.chat_service.list_messages(limit=limit, thread_id=eff_tid, lane=lane),
                "active_thread_id": threads_info["active_thread_id"],
                "thread_id": eff_tid,
                "threads": threads_info["threads"],
                "projects": threads_info.get("projects", []),
                "archive_counts": threads_info["archive_counts"],
            }
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/chat/threads")
    def api_chat_threads(lane: Optional[str] = Query(default=None, max_length=24)):
        try:
            return service.chat_service.list_threads(lane=lane)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/chat/threads")
    def api_chat_threads_create(body: ChatThreadCreateBody):
        try:
            pid = _assert_safe_id(body.project_id, "project_id") if body.project_id else None
            return service.chat_service.create_thread(title=body.title, lane=body.lane, project_id=pid)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.patch("/api/chat/threads/{thread_id}")
    def api_chat_thread_rename(thread_id: str, body: ChatThreadRenameBody):
        try:
            return service.chat_service.rename_thread(
                thread_id=_assert_safe_id(thread_id, "thread_id"),
                title=body.title,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/chat/threads/{thread_id}/pin")
    def api_chat_thread_pin(thread_id: str, body: ChatThreadPinBody):
        try:
            return service.chat_service.pin_thread(thread_id=_assert_safe_id(thread_id, "thread_id"), pinned=body.pinned)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.delete("/api/chat/threads/{thread_id}")
    def api_chat_thread_delete(thread_id: str):
        try:
            return service.chat_service.delete_thread(thread_id=_assert_safe_id(thread_id, "thread_id"), purge_memory=True)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/agents")
    def api_agents_list():
        try:
            from ..business.creator_pipeline import AgentOrchestrator
            return AgentOrchestrator(service.ws).list_agents()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/agents")
    def api_agents_create(body: AgentCreateBody):
        try:
            from ..business.creator_pipeline import AgentOrchestrator
            return AgentOrchestrator(service.ws).spawn_agent(name=body.name.strip(), role=body.role.strip(), capabilities=body.capabilities)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/agents/{name}/run")
    def api_agents_run(name: str, body: AgentRunBody):
        try:
            from ..business.creator_pipeline import AgentOrchestrator
            return AgentOrchestrator(service.ws).run_agent_task(
                _assert_safe_id(name, "agent"),
                task_text=body.task.strip(),
                allow_ai=body.allow_ai,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/agents/{name}/chat")
    def api_agents_chat_get(name: str):
        try:
            from ..business.creator_pipeline import AgentOrchestrator
            return AgentOrchestrator(service.ws).get_agent_chat(_assert_safe_id(name, "agent"))
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/agents/{name}/chat")
    def api_agents_chat_post(name: str, body: AgentChatBody):
        try:
            from ..business.creator_pipeline import AgentOrchestrator
            return AgentOrchestrator(service.ws).chat_with_agent(
                _assert_safe_id(name, "agent"),
                message=body.message.strip(),
                allow_ai=body.allow_ai,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/agents/{name}/auto-loop")
    def api_agents_auto_loop(name: str, body: AgentAutoLoopBody):
        try:
            from ..business.creator_pipeline import AgentOrchestrator
            return AgentOrchestrator(service.ws).set_auto_loop(
                _assert_safe_id(name, "agent"),
                enabled=body.enabled,
                interval_minutes=body.interval_minutes,
                stop_when_client_found=body.stop_when_client_found,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.delete("/api/agents/{name}")
    def api_agents_delete(name: str):
        try:
            from ..business.creator_pipeline import AgentOrchestrator
            return AgentOrchestrator(service.ws).delete_agent(_assert_safe_id(name, "agent"))
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/chat/projects")
    def api_chat_projects_list():
        try:
            return {"projects": service.chat_service.list_projects()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/chat/projects")
    def api_chat_projects_create(body: ProjectCreateBody):
        try:
            return {"project": service.chat_service.create_project(name=body.name.strip())}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.patch("/api/chat/projects/{project_id}")
    def api_chat_projects_rename(project_id: str, body: ProjectRenameBody):
        try:
            return {"project": service.chat_service.rename_project(project_id=_assert_safe_id(project_id, "project_id"), name=body.name.strip())}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.delete("/api/chat/projects/{project_id}")
    def api_chat_projects_delete(project_id: str):
        try:
            return service.chat_service.delete_project(project_id=_assert_safe_id(project_id, "project_id"))
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/chat/threads/{thread_id}/project")
    def api_chat_thread_assign_project(thread_id: str, body: ThreadProjectAssignBody):
        try:
            pid = _assert_safe_id(body.project_id, "project_id") if body.project_id else None
            return service.chat_service.assign_thread_project(
                thread_id=_assert_safe_id(thread_id, "thread_id"),
                project_id=pid,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/chat")
    def api_chat_post(body: ChatMessageBody):
        try:
            return service.chat_service.handle_user_message(
                body.text,
                confirm_goal_submit=body.confirm_goal_submit,
                allow_ai=body.allow_ai,
                thread_id=body.thread_id,
                lane=body.lane,
                reasoning_mode=body.reasoning_mode,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/chat/stream")
    def api_chat_stream(body: ChatMessageBody):
        from fastapi.encoders import jsonable_encoder
        from fastapi.responses import StreamingResponse

        def _event_gen():
            phase_label = "Thinking deeply..." if body.reasoning_mode == "deep" else "Understanding your request..."
            yield f"event: status\ndata: {json.dumps({'phase': 'thinking', 'label': phase_label})}\n\n"
            try:
                res = jsonable_encoder(
                    service.chat_service.handle_user_message(
                        body.text,
                        confirm_goal_submit=body.confirm_goal_submit,
                        allow_ai=body.allow_ai,
                        thread_id=body.thread_id,
                        lane=body.lane,
                        reasoning_mode=body.reasoning_mode,
                    )
                )
            except Exception as exc:
                yield f"event: error\ndata: {json.dumps({'detail': str(exc)})}\n\n"
                return
            content = str((res.get("assistant_message") or {}).get("content") or "")
            words = content.split(" ")
            for idx in range(0, len(words), 6):
                chunk = " ".join(words[idx : idx + 6])
                if idx + 6 < len(words):
                    chunk += " "
                yield f"event: token\ndata: {json.dumps({'delta': chunk})}\n\n"
            yield f"event: done\ndata: {json.dumps(res)}\n\n"

        return StreamingResponse(_event_gen(), media_type="text/event-stream")

    @app.get("/api/companion/day")
    def api_companion_day():
        try:
            return service.chat_service.get_my_day_overview()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/companion/tasks")
    def api_companion_add_task(body: CompanionTaskCreateBody):
        try:
            raw = f"add task {body.title} {body.deadline_hint or ''}".strip()
            msg = service.chat_service.handle_user_message(raw, allow_ai=False)
            return {"created": msg["assistant_message"], "day": service.chat_service.get_my_day_overview()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/companion/tasks/{objective_id}/complete")
    def api_companion_complete_task(objective_id: str):
        try:
            from ..assistant import PersonalObjectivesManager
            from ..assistant.models import ObjectiveStatus

            oid = _assert_safe_id(objective_id, "objective_id")
            updated = None
            for store_path in (
                service.ws / "data" / "assistant" / "objectives.json",
                service.ws / "data" / "personal_assistant" / "objectives.json",
            ):
                pm = PersonalObjectivesManager(service.ws, store_path)
                if pm.get_objective(oid) is not None:
                    updated = pm.update_status(oid, ObjectiveStatus.COMPLETED)
            if updated is None:
                raise KeyError(f"Task '{oid}' not found.")
            return {"objective": updated.to_dict(), "day": service.chat_service.get_my_day_overview()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.patch("/api/companion/tasks/{objective_id}")
    def api_companion_patch_task(objective_id: str, body: CompanionTaskPatchBody):
        try:
            from ..assistant import PersonalObjectivesManager
            from ..assistant.models import ObjectivePriority, ObjectiveStatus

            oid = _assert_safe_id(objective_id, "objective_id")
            st_enum = ObjectiveStatus(body.status.strip().upper()) if body.status else None
            pr_enum = ObjectivePriority(body.priority.strip().upper()) if body.priority else None
            updated = None
            for store_path in (
                service.ws / "data" / "assistant" / "objectives.json",
                service.ws / "data" / "personal_assistant" / "objectives.json",
            ):
                pm = PersonalObjectivesManager(service.ws, store_path)
                if pm.get_objective(oid) is not None:
                    updated = pm.update_objective(
                        oid,
                        title=body.title,
                        priority=pr_enum,
                        status=st_enum,
                        target_deadline=body.target_deadline,
                        clear_deadline=body.clear_deadline,
                    )
            if updated is None:
                raise KeyError(f"Task '{oid}' not found.")
            return {"objective": updated.to_dict(), "day": service.chat_service.get_my_day_overview()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.delete("/api/companion/tasks/{objective_id}")
    def api_companion_delete_task(objective_id: str):
        try:
            from ..assistant import PersonalObjectivesManager

            oid = _assert_safe_id(objective_id, "objective_id")
            deleted = None
            for store_path in (
                service.ws / "data" / "assistant" / "objectives.json",
                service.ws / "data" / "personal_assistant" / "objectives.json",
            ):
                pm = PersonalObjectivesManager(service.ws, store_path)
                if pm.get_objective(oid) is not None:
                    deleted = pm.delete_objective(oid)
            if deleted is None:
                raise KeyError(f"Task '{oid}' not found.")
            return {"deleted": deleted, "day": service.chat_service.get_my_day_overview()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/companion/reminders")
    def api_companion_add_reminder(body: CompanionTaskCreateBody):
        try:
            raw = f"remind me {body.deadline_hint or ''} to {body.title}".strip()
            msg = service.chat_service.handle_user_message(raw, allow_ai=False)
            return {"created": msg["assistant_message"], "day": service.chat_service.get_my_day_overview()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/companion/reminders/{reminder_id}/complete")
    def api_companion_complete_reminder(reminder_id: str):
        try:
            from ..assistant import ReminderManager

            rid = _assert_safe_id(reminder_id, "reminder_id")
            rm = ReminderManager(service.ws, service.ws / "data" / "assistant" / "reminders.json")
            res = rm.complete_reminder(rid)
            return {"completed": res, "day": service.chat_service.get_my_day_overview()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.delete("/api/companion/reminders/{reminder_id}")
    def api_companion_delete_reminder(reminder_id: str):
        try:
            from ..assistant import ReminderManager

            rid = _assert_safe_id(reminder_id, "reminder_id")
            rm = ReminderManager(service.ws, service.ws / "data" / "assistant" / "reminders.json")
            res = rm.delete_reminder(rid)
            return {"deleted": res, "day": service.chat_service.get_my_day_overview()}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/companion/business")
    def api_companion_business():
        try:
            from ..business.executive_snapshot import build_executive_snapshot, format_executive_snapshot
            from ..business.marketing_engine import ClientOutreachEngine
            from ..self_dev.feature_builder import FeatureBuilderEngine

            snap = build_executive_snapshot(service.ws)
            return {
                "snapshot": snap,
                "narrative": format_executive_snapshot(snap),
                "sites": service.list_sites(),
                "briefings": service.list_briefings(limit=4),
                "outreach": ClientOutreachEngine(service.ws).get_status(),
                "features": FeatureBuilderEngine(service.ws).list_features(),
            }
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/outreach/status")
    def api_outreach_status():
        try:
            from ..business.marketing_engine import ClientOutreachEngine

            eng = ClientOutreachEngine(service.ws)
            status = eng.get_status()
            prospects = list(eng._load_json_dict(eng.prospects_file).values())
            drafts = list(eng._load_json_dict(eng.queue_file).values())
            status["recent_prospects"] = prospects[-12:]
            status["all_drafts"] = drafts[-12:]
            status["mail_config"] = service.credential_store.get_mail_config(include_secret=False)
            return status
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/outreach/discover")
    def api_outreach_discover(body: OutreachDiscoverBody):
        try:
            from ..business.marketing_engine import ClientOutreachEngine

            return ClientOutreachEngine(service.ws).discover_website_prospects(
                niche=body.niche.strip(),
                region=body.region.strip(),
                scope=body.scope,
                limit=body.limit,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/outreach/drafts/{draft_id}/approve-send")
    def api_outreach_approve_send(draft_id: str, body: OutreachDraftActionBody):
        try:
            from ..business.marketing_engine import ClientOutreachEngine

            return ClientOutreachEngine(service.ws).approve_and_send_draft(
                _assert_safe_id(draft_id, "draft_id"),
                founder_approved=bool(body.confirm),
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.delete("/api/outreach/drafts/{draft_id}")
    def api_outreach_dismiss_draft(draft_id: str):
        try:
            from ..business.marketing_engine import ClientOutreachEngine

            return ClientOutreachEngine(service.ws).dismiss_draft(_assert_safe_id(draft_id, "draft_id"))
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/outreach/triage")
    def api_outreach_triage(body: OutreachTriageBody):
        try:
            from ..business.marketing_engine import ClientOutreachEngine

            return ClientOutreachEngine(service.ws).triage_prospect_reply(
                from_email=body.from_email.strip(),
                incoming_message=body.incoming_message.strip(),
                company=body.company.strip(),
                region=body.region.strip(),
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/outreach/poll-inbox")
    def api_outreach_poll_inbox():
        try:
            from ..connectors.remote_and_mail_bridge import ImapInboxWatcher

            return ImapInboxWatcher(service.ws).poll_live_imap(limit=10)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/outreach/mail-config")
    def api_outreach_mail_config_get():
        try:
            return service.credential_store.get_mail_config(include_secret=False)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/outreach/mail-config")
    def api_outreach_mail_config_save(body: MailConfigBody):
        try:
            return service.credential_store.save_mail_config(
                email_address=body.email_address,
                app_password=body.app_password,
                smtp_host=body.smtp_host,
                smtp_port=body.smtp_port,
                imap_host=body.imap_host,
            )
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/features")
    def api_features_list():
        try:
            from ..self_dev.feature_builder import FeatureBuilderEngine

            return FeatureBuilderEngine(service.ws).list_features()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/features/{feature_id}/approve")
    def api_features_approve(feature_id: str, body: FeatureApproveBody):
        try:
            from ..self_dev.feature_builder import FeatureBuilderEngine

            if not body.confirm:
                raise PermissionError("Explicit confirm=True is required to approve a feature proposal.")
            return FeatureBuilderEngine(service.ws).approve_feature(_assert_safe_id(feature_id, "feature_id"))
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/memory")
    def api_memory():
        try:
            return service.list_memory_and_workspaces()
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/memory/search")
    def api_memory_search(q: str = Query(..., min_length=1, max_length=200), limit: int = Query(default=8, ge=1, le=20)):
        try:
            from ..context.semantic_graph_memory import SemanticGraphMemory

            return SemanticGraphMemory(service.ws).semantic_search(q.strip(), top_k=limit)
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
            sid = _assert_safe_id(site_id, "site_id")
            site = service.get_site(sid)
            if not site:
                raise HTTPException(status_code=404, detail=f"Site '{sid}' not found")
            return {"site": site}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/sites/{site_id}/quality")
    def api_site_quality(site_id: str):
        try:
            sid = _assert_safe_id(site_id, "site_id")
            return {"site_id": sid, "quality_checklist": service.get_site_quality(sid)}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.get("/api/sites/{site_id}/screenshots/{filename}")
    def api_site_screenshot(site_id: str, filename: str):
        try:
            sid = _assert_safe_id(site_id, "site_id")
            shot_path = service.get_site_screenshot_path(sid, filename)
            if not shot_path or not shot_path.exists():
                raise HTTPException(status_code=404, detail=f"Screenshot '{filename}' not found for site '{sid}'")
            return FileResponse(str(shot_path), media_type="image/png")
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/sites/{site_id}/preview")
    def api_site_preview(site_id: str):
        try:
            res = service.start_site_preview(_assert_safe_id(site_id, "site_id"))
            return {"status": "SUCCESS", "preview": res}
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/sites/{site_id}/preview/stop")
    def api_site_preview_stop(site_id: str):
        try:
            return {"status": "SUCCESS", **service.stop_site_preview(_assert_safe_id(site_id, "site_id"))}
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
            return service.decide_campaign(_assert_safe_id(campaign_id, "campaign_id"), decision=body.decision, notes=body.notes)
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

    @app.get("/api/portal/state")
    def api_portal_state():
        from ..business.client_project_manager import ClientProjectManager

        cm = ClientProjectManager(service.ws)
        clients = [c.to_dict() for c in cm._clients.values()]
        projects = [p.to_dict() for p in cm._projects.values()]
        return {
            "metrics": {
                "total_clients": len(clients),
                "total_projects": len(projects),
                "scoped_projects": sum(1 for p in projects if p.get("status") == "SCOPED"),
                "in_progress_projects": sum(1 for p in projects if p.get("status") == "IN_PROGRESS"),
                "completed_projects": sum(1 for p in projects if p.get("status") == "COMPLETED"),
            },
            "clients": clients,
            "projects": projects,
        }

    @app.post("/api/portal/intake")
    def api_portal_intake(payload: PortalIntakeBody):
        import uuid
        from ..business.client_project_manager import ClientProjectManager

        client_name = payload.client_name.strip()
        company_name = payload.company_name.strip()
        contact_email = payload.contact_email.strip()
        project_title = payload.project_title.strip()
        notes = (payload.notes or "").strip()
        budget_usd = payload.budget_usd

        if not client_name or not company_name or not project_title:
            raise HTTPException(status_code=422, detail="client_name, company_name, and project_title are required")
        if "@" not in contact_email or "." not in contact_email.split("@")[-1]:
            raise HTTPException(status_code=422, detail="Valid contact_email is required")

        cm = ClientProjectManager(service.ws)
        cid = f"CLI-{uuid.uuid4().hex[:8].upper()}"
        pid = f"PROJ-{uuid.uuid4().hex[:8].upper()}"
        client = cm.register_client(
            client_id=cid,
            name=client_name,
            company_name=company_name,
            industry="general",
            contact_email=contact_email,
        )
        proj = cm.extract_requirements_and_plan_project(
            project_id=pid,
            client_id=cid,
            project_title=project_title,
            raw_founder_notes=notes or project_title,
            budget_usd=budget_usd,
        )
        return {"client": client.to_dict(), "project": proj.to_dict()}

    @app.post("/api/portal/projects/{project_id}/status")
    def api_portal_project_status(project_id: str, payload: PortalProjectStatusBody):
        from ..business.client_project_manager import ClientProjectManager

        pid = _assert_safe_id(project_id, "project_id")
        new_status = payload.status.strip().upper()
        if new_status not in ("SCOPED", "IN_PROGRESS", "COMPLETED"):
            raise HTTPException(status_code=422, detail="Invalid status; use SCOPED, IN_PROGRESS, or COMPLETED")
        cm = ClientProjectManager(service.ws)
        proj = cm._projects.get(pid)
        if proj is None:
            raise HTTPException(status_code=404, detail="Project not found")
        if new_status == "COMPLETED":
            from ..business.coo_executor import COOProjectExecutor

            tasks = COOProjectExecutor(service.ws)._load_tasks().get(pid, [])
            verified_done = [t for t in tasks if t.get("status") == "COMPLETED" and t.get("acceptance_evidence") and t.get("evidence_sha256")]
            if not verified_done or any(t.get("status") in ("FAILED", "BLOCKED") for t in tasks):
                raise HTTPException(status_code=409, detail="Cannot mark project COMPLETED without verified milestone evidence")
        proj.status = new_status
        cm.save()
        return {"project_id": pid, "status": proj.status}

    @app.get("/api/portal/workflows/{project_id}")
    def api_portal_workflow_status(project_id: str):
        from ..business.autonomous_orchestrator import get_autonomous_workflow_status

        try:
            return get_autonomous_workflow_status(service.ws, _assert_safe_id(project_id, "project_id"))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.post("/api/portal/workflows/{project_id}/cancel")
    def api_portal_workflow_cancel(project_id: str):
        from ..business.autonomous_orchestrator import cancel_autonomous_business_workflow

        try:
            return cancel_autonomous_business_workflow(service.ws, _assert_safe_id(project_id, "project_id"))
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    from fastapi.responses import HTMLResponse

    @app.get("/portal.js")
    def portal_js():
        js = """const csrfMeta = document.querySelector('meta[name="milo-csrf"]');
const csrfTok = csrfMeta ? csrfMeta.getAttribute('content') : '';
const hdrs = {'Content-Type': 'application/json', 'X-MILO-Token': csrfTok};
async function loadState() {
  const r = await fetch('/api/portal/state', {headers: hdrs});
  const d = await r.json();
  document.getElementById('m-clients').textContent = String(d.metrics.total_clients);
  document.getElementById('m-projects').textContent = String(d.metrics.total_projects);
  document.getElementById('m-progress').textContent = String(d.metrics.in_progress_projects);
  document.getElementById('m-completed').textContent = String(d.metrics.completed_projects);
  const list = document.getElementById('projects-list');
  list.textContent = '';
  for (const p of d.projects) {
    const div = document.createElement('div');
    div.className = 'proj';
    const title = document.createElement('strong');
    title.textContent = p.title + ' (' + p.project_id + ') — ';
    const st = document.createElement('span');
    st.textContent = p.status;
    st.className = 'proj-status';
    const btn = document.createElement('button');
    btn.textContent = 'Mark IN_PROGRESS';
    btn.onclick = async () => {
      await fetch('/api/portal/projects/' + encodeURIComponent(p.project_id) + '/status', {
        method: 'POST', headers: hdrs, body: JSON.stringify({status: 'IN_PROGRESS'})
      });
      await loadState();
    };
    div.appendChild(title);
    div.appendChild(st);
    div.appendChild(btn);
    list.appendChild(div);
  }
}
document.getElementById('intake-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  document.getElementById('form-error').textContent = '';
  const body = {
    client_name: document.getElementById('client_name').value,
    company_name: document.getElementById('company_name').value,
    contact_email: document.getElementById('contact_email').value,
    project_title: document.getElementById('project_title').value,
    notes: document.getElementById('notes').value,
  };
  const r = await fetch('/api/portal/intake', {method: 'POST', headers: hdrs, body: JSON.stringify(body)});
  if (!r.ok) {
    const err = await r.json();
    document.getElementById('form-error').textContent = err.detail || 'Validation error';
    return;
  }
  e.target.reset();
  await loadState();
});
loadState();"""
        return Response(content=js, media_type="application/javascript")

    @app.get("/portal", response_class=HTMLResponse)
    def portal_page(request: Request):
        cookie_tok = request.cookies.get("milo_cr_session") or ""
        if not (cookie_tok and hmac.compare_digest(cookie_tok, token)):
            return HTMLResponse(
                "<!DOCTYPE html><html><head><meta charset='utf-8'><title>MILO Portal Locked</title></head>"
                "<body><h1>MILO Session Locked</h1><p>Launch MILO via Desktop shortcut or unlock at <a href='/'>Control Room</a> first.</p></body></html>",
                status_code=401,
            )
        csrf_val = csrf_expected
        return HTMLResponse(
            f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="milo-csrf" content="{csrf_val}">
<title>MILO Client Intake & Project Tracking Portal</title>
</head>
<body>
<h1>MILO Client Intake &amp; Project Tracking Portal</h1>
<div>
  <div>Total Clients: <strong id="m-clients">0</strong></div>
  <div>Total Projects: <strong id="m-projects">0</strong></div>
  <div>In Progress: <strong id="m-progress">0</strong></div>
  <div>Completed: <strong id="m-completed">0</strong></div>
</div>
<div>
  <h2>New Client Intake</h2>
  <form id="intake-form">
    <label>Client Name <input id="client_name" required></label>
    <label>Company <input id="company_name" required></label>
    <label>Email <input id="contact_email" type="email" required></label>
    <label>Project Title <input id="project_title" required></label>
    <label>Notes <textarea id="notes"></textarea></label>
    <button type="submit" id="submit-btn">Submit Intake</button>
    <div id="form-error"></div>
  </form>
</div>
<h2>Tracked Projects</h2>
<div id="projects-list"></div>
<script src="/portal.js"></script>
</body>
</html>"""
        )

    from .voice import LocalVoiceController

    voice_ctrl = LocalVoiceController(workspace_root=service.ws)

    @app.get("/api/voice/capabilities")
    def api_voice_capabilities():
        return voice_ctrl.get_capabilities()

    @app.get("/api/voice/preferences")
    def api_voice_preferences_get():
        return voice_ctrl.get_preferences()

    @app.post("/api/voice/preferences")
    def api_voice_preferences_set(body: VoicePrefsBody):
        try:
            return voice_ctrl.update_preferences(cloud_stt_opt_in=body.cloud_stt_opt_in)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/voice/speak")
    def api_voice_speak(body: VoiceSpeakBody):
        try:
            return voice_ctrl.speak(body.text, rate=body.rate, dry_run=body.dry_run)
        except Exception as exc:
            raise _map_domain_error(exc)

    @app.post("/api/voice/stop")
    def api_voice_stop():
        return voice_ctrl.stop()

    return app

