import asyncio
import hmac
import re
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from .config import Settings, get_settings
from .demo import demo_messages
from .deployment import Deployment
from .dynamic import DynamicService
from .dynamic_api import install_dynamic_routes
from .errors import ConnectorError
from .file_scan import FileScanInput, scan_file
from .google import GoogleClient
from .mail import mail_metadata, parse_gmail_message
from .permissions import admin_operation, is_admin_account, trusted_local_demo
from .scan import cacheable_detection, load_detector, model_key, scan_mail
from .store import Store
from .supabase import Supabase

COOKIE = "prodog_session"
STATIC = Path(__file__).parent / "static"
MESSAGE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


class ManualVerdictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal['safe', 'suspicious', 'danger'] | None


def select_mail_dynamic_job(jobs, message_id, body_hash):
    """Keep confirmed observations, then prefer linked automatic jobs and newer runs."""
    if not body_hash:
        return None
    latest_by_id = {}
    for job in jobs:
        if (job.get("source") not in {"gmail", "gmail_manual"}
                or job.get("mail_id") != message_id or job.get("body_hash") != body_hash):
            continue
        previous = latest_by_id.get(job["id"])
        if previous is None or job["updated_at"] > previous["updated_at"]:
            latest_by_id[job["id"]] = job
    return max(latest_by_id.values(), default=None, key=lambda job: (
        job.get("observation") == "observed",
        job.get("source") == "gmail",
        job["created_at"],
    ))


def create_app(settings: Settings | None = None, transport=None, dynamic_transport=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        config = settings or get_settings()
        application.state.settings = config
        application.state.store = Store(config)
        application.state.rates = defaultdict(deque)
        application.state.owner_locks = defaultdict(asyncio.Lock)
        application.state.static_scan_lock = asyncio.Lock()
        application.state.static_scan_counts = {}
        application.state.static_scan_tasks = set()
        application.state.detector = load_detector(config.detector_model_path)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(20, connect=10),
            follow_redirects=False,
            transport=transport,
        ) as client:
            application.state.google = GoogleClient(config, application.state.store, client)
            application.state.supabase = (
                Supabase(config, client) if config.supabase_configured else None
            )
            async with httpx.AsyncClient(transport=dynamic_transport, trust_env=False,
                                         follow_redirects=False) as dynamic_client:
                application.state.dynamic = DynamicService(
                    application.state.store, dynamic_client, config.dynamic_service_url, get_mail,
                    defaults={"model": config.dynamic_default_model,
                              "base_url": config.dynamic_default_base_url,
                              "limits": {"max_tokens": config.dynamic_default_max_tokens}})
                application.state.deployment = Deployment(application.state.dynamic)
                await application.state.dynamic.start()
                try:
                    yield
                finally:
                    await application.state.dynamic.close()

    application = FastAPI(
        title="ProDog Gmail connector",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def session(request: Request, *, required=False):
        secret = request.cookies.get(COOKIE)
        current = application.state.store.session(secret)
        if required and (
            not current
            or not current["account_id"]
            or current["mode"] != application.state.settings.app_mode
            or (current["mode"] == "google" and not current["user_id"])
            or (current.get("status") == "disconnecting"
                and request.url.path != "/api/disconnect")
        ):
            raise ConnectorError("authentication_required", "먼저 메일 계정을 연결해 주세요.", 401)
        return secret, current

    def csrf(request: Request):
        secret, current = session(request)
        origin = request.headers.get("origin", "")
        supplied = request.headers.get("x-csrf-token", "")
        if (
            origin != application.state.settings.app_base_url
            or not current
            or not supplied
            or len(supplied) != 64
            or not supplied.isascii()
            or not hmac.compare_digest(supplied, application.state.store.csrf(secret))
        ):
            raise ConnectorError(
                "csrf_failed", "요청을 확인하지 못했습니다. 페이지를 새로고침하세요.", 403
            )
        return secret, current

    def set_cookie(response, secret: str):
        response.set_cookie(
            COOKIE,
            secret,
            max_age=application.state.settings.session_ttl_seconds,
            httponly=True,
            secure=application.state.settings.app_base_url.startswith("https://"),
            samesite="lax",
            path="/",
        )

    def session_payload(secret: str):
        current = application.state.store.session(secret)
        config = application.state.settings
        authenticated = bool(
            current
            and current["account_id"]
            and current["mode"] == config.app_mode
            and current["status"] == "active"
            and (current["mode"] == "demo" or current["user_id"])
            and (
                current["mode"] == "demo"
                or application.state.store.has_tokens(current["account_id"])
            )
        )
        bundle = (
            application.state.store.tokens(current["account_id"])
            if authenticated and config.app_mode == "google"
            else None
        )
        return {
            "authenticated": authenticated,
            "is_admin": bool(authenticated and not (bundle or {}).get("needs_reconnect")
                             and is_admin_account(config, current)),
            "cleanup_pending": bool(current and current.get("status") == "disconnecting"),
            "needs_reconnect": bool(bundle and bundle.get("needs_reconnect")),
            "email": current["email"] if authenticated else None,
            "csrf_token": application.state.store.csrf(secret),
            "mode": config.app_mode,
            "configured": config.google_configured if config.app_mode == "google" else True,
        }

    def limit_requests(secret: str, action: str, maximum: int):
        now = time.monotonic()
        rates = application.state.rates
        # Local process only. Expire inactive keys to avoid accumulating stale sessions.
        for key in list(rates):
            if not rates[key] or rates[key][-1] <= now - 60:
                del rates[key]
        bucket = rates[(secret, action)]
        while bucket and bucket[0] <= now - 60:
            bucket.popleft()
        if len(bucket) >= maximum:
            raise ConnectorError("rate_limited", "요청이 많습니다. 잠시 후 다시 시도하세요.", 429)
        bucket.append(now)

    @application.middleware("http")
    async def protect_local_app(request: Request, call_next):
        config = application.state.settings
        allowed_hosts = {
            urlsplit(origin).netloc.lower()
            for origin in (config.app_base_url, config.tunnel_base_url) if origin
        }
        if request.headers.get("host", "").lower() not in allowed_hosts:
            return JSONResponse(
                {"error": {"code": "invalid_host", "message": "설정된 서비스 주소로 접속하세요."}},
                status_code=400,
            )
        _, current = session(request)
        if admin_operation(request.url.path, request.method) and not trusted_local_demo(config):
            if not current or not current["account_id"] or current["status"] != "active":
                return JSONResponse({"error": {"code": "authentication_required",
                                               "message": "먼저 로그인해 주세요."}},
                                    status_code=401,
                                    headers={"Cache-Control": "no-store"})
            if not is_admin_account(config, current):
                return JSONResponse({"error": {"code": "admin_required",
                                               "message": "관리자만 사용할 수 있는 기능이에요."}},
                                    status_code=403, headers={"Cache-Control": "no-store"})
            tokens = application.state.store.tokens(current["account_id"])
            if not tokens or tokens.get("needs_reconnect"):
                return JSONResponse({"error": {"code": "authentication_required",
                                               "message": "Google 계정을 다시 연결해 주세요."}},
                                    status_code=401, headers={"Cache-Control": "no-store"})
        if (request.method not in {"GET", "HEAD", "OPTIONS"}
                and request.url.path.startswith("/api/dynamic/")
                and request.url.path not in {"/api/dynamic/check", "/api/dynamic/deployment"}
                and current and current["account_id"]):
            async with application.state.owner_locks[current["account_id"]]:
                response = await call_next(request)
        else:
            response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Pragma": "no-cache",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self'; "
                    "connect-src 'self'; img-src 'self'; base-uri 'none'; "
                    "form-action 'none'; frame-ancestors 'none'"
                ),
                "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            }
        )
        return response

    @application.exception_handler(ConnectorError)
    async def connector_error(request, exc):
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # FastAPI's default detail can echo attacker-supplied input and OAuth query values.
        return JSONResponse(
            {"error": {"code": "invalid_request", "message": "요청 형식을 확인해 주세요."}},
            status_code=422,
        )

    @application.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @application.get("/health")
    async def health():
        return {"status": "ok", "mode": application.state.settings.app_mode}

    @application.get("/api/session")
    async def get_session(request: Request):
        secret, current = session(request)
        if not current:
            secret = application.state.store.new_session()
        response = JSONResponse(session_payload(secret))
        if not current:
            set_cookie(response, secret)
        return response

    @application.post("/api/demo/connect")
    async def connect_demo(request: Request):
        secret, _ = csrf(request)
        if application.state.settings.app_mode != "demo":
            raise ConnectorError(
                "demo_disabled", "실제 Google 연결 모드에서는 데모를 사용할 수 없습니다.", 404
            )
        account_id = application.state.store.account("demo@prodog.invalid", "demo")
        new = application.state.store.new_session(account_id, old=secret)
        response = JSONResponse(session_payload(new))
        set_cookie(response, new)
        return response

    @application.post("/api/oauth/google/start")
    async def start_google(request: Request):
        secret, _ = csrf(request)
        config = application.state.settings
        if config.app_mode != "google" or not config.google_configured:
            raise ConnectorError(
                "google_not_configured", "Google OAuth 설정 후 서버를 다시 시작하세요.", 503
            )
        limit_requests(secret, "oauth", 10)
        state, verifier = application.state.store.start_flow(secret)
        return {"authorization_url": application.state.google.authorization_url(state, verifier)}

    @application.get("/oauth/google/callback")
    async def google_callback(request: Request):
        config, store = application.state.settings, application.state.store
        try:
            if config.app_mode != "google" or not config.google_configured:
                raise ConnectorError("google_not_configured", "Google 설정이 필요합니다.", 503)
            secret, current = session(request)
            state = request.query_params.get("state", "")
            if not current or not state or len(state) > 128:
                raise ConnectorError("invalid_state", "연결 요청을 확인하지 못했습니다.")
            verifier = store.consume_flow(secret, state)
            if request.query_params.get("error"):
                raise ConnectorError("oauth_denied", "Google 연결이 취소되었습니다.")
            code = request.query_params.get("code", "")
            if not code or len(code) > 8192:
                raise ConnectorError("invalid_callback", "연결 응답이 올바르지 않습니다.")
            oauth_response = await application.state.google.exchange_code(code, verifier)
            access = oauth_response.get("access_token")
            if not isinstance(access, str) or not access or len(access) > 16384:
                raise ConnectorError(
                    "invalid_google_response", "연결 응답이 올바르지 않습니다.", 502
                )
            profile = await application.state.google.profile(access)
            subject = await application.state.google.identity(
                oauth_response, verifier, profile["emailAddress"])
            sink = application.state.supabase
            user_id = await sink.authenticate(
                oauth_response["id_token"], access, verifier, subject
            ) if sink else "google:" + subject
            with store.connection() as conn:
                existing = conn.execute("SELECT id FROM accounts WHERE google_sub=?",
                                        (subject,)).fetchone()
            lock_key = existing["id"] if existing else "google-sub:" + subject
            async with application.state.owner_locks[lock_key]:
                new = store.complete_oauth(
                    secret,
                    profile["emailAddress"],
                    oauth_response,
                    application.state.google.token_bundle,
                    google_sub=subject, user_id=user_id,
                )
            destination = config.dashboard_url + "/#/" if config.dashboard_url else "/?connected=1"
            response = RedirectResponse(destination, status_code=303)
            set_cookie(response, new)
            return response
        except ConnectorError as exc:
            # Fixed codes only; authorization code, state, and upstream errors never enter URLs.
            return RedirectResponse(config.dashboard_url + "/?error=" + exc.code, status_code=303)

    async def get_mail(current: dict, message_id: str, *, save_metadata: bool = True):
        if not MESSAGE_ID.fullmatch(message_id):
            raise ConnectorError("invalid_message_id", "올바른 메일 ID가 아닙니다.")
        if current["mode"] == "demo":
            raw = next((m for m in demo_messages() if m["id"] == message_id), None)
            if raw is None:
                raise ConnectorError("mail_not_found", "메일을 찾을 수 없습니다.", 404)
        else:
            raw = await application.state.google.message(current["account_id"], message_id)
        parsed = await asyncio.to_thread(parse_gmail_message, raw)
        if save_metadata:
            # A detail fetch or worker retry must not change the scope of a saved scan.
            application.state.store.save_metadata(
                current["account_id"], mail_metadata(parsed), preserve_scan=True
            )
        return parsed

    async def run_static_scan(detector, parsed, secret):
        # The worker owns the lock and counters until the thread really finishes,
        # even if the HTTP request awaiting it is cancelled.
        async def work():
            counts = None
            if secret is not None:
                counts = application.state.static_scan_counts.setdefault(
                    secret, {"running": 0, "waiting": 0}
                )
                counts["waiting"] += 1
            acquired = False
            try:
                async with application.state.static_scan_lock:
                    acquired = True
                    if counts is not None:
                        counts["waiting"] -= 1
                        counts["running"] += 1
                    try:
                        return await asyncio.to_thread(scan_mail, detector, parsed)
                    finally:
                        if counts is not None:
                            counts["running"] -= 1
            finally:
                if counts is not None:
                    if not acquired:
                        counts["waiting"] -= 1
                    if not counts["waiting"] and not counts["running"]:
                        application.state.static_scan_counts.pop(secret, None)

        task = asyncio.create_task(work())
        application.state.static_scan_tasks.add(task)

        def finish(completed):
            application.state.static_scan_tasks.discard(completed)
            if not completed.cancelled():
                completed.exception()  # Also consume failures after the request was cancelled.

        task.add_done_callback(finish)
        return await asyncio.shield(task)

    async def load_page(current: dict, limit: int, page_token: str | None, secret=None):
        if current["mode"] == "demo":
            try:
                start = int(page_token or "0")
                if start < 0 or start > len(demo_messages()):
                    raise ValueError("offset")
            except ValueError as exc:
                raise ConnectorError("invalid_page_token", "페이지 정보를 확인하세요.") from exc
            all_messages = demo_messages()
            ids = [m["id"] for m in all_messages[start : start + limit]]
            next_token = str(start + limit) if start + limit < len(all_messages) else None
            estimate = len(all_messages)
        else:
            result = await application.state.google.list_messages(
                current["account_id"], limit, page_token
            )
            ids = [m["id"] for m in result.get("messages", [])][:limit]
            next_token, estimate = result.get("nextPageToken"), result.get("resultSizeEstimate", 0)
        semaphore = asyncio.Semaphore(4)
        store, detector = application.state.store, application.state.detector
        key = model_key(detector)
        # Gmail messages never change under the same ID, so a mail already scanned by this
        # detector skips the body fetch and the model. Only new mails cost a Gmail read.
        saved = store.cached_scans(current["account_id"], ids, key)

        async def fetch(message_id):
            if message_id in saved:
                hit = saved[message_id]
                dynamic = latest_dynamic(current["account_id"], message_id, hit.get("body_hash"))
                return {**hit, "dynamic": dynamic}
            async with semaphore:
                try:
                    parsed = await get_mail(current, message_id, save_metadata=False)
                    metadata = mail_metadata(parsed)
                    detection = (
                        await run_static_scan(detector, parsed, secret)
                        if detector is not None else None
                    )
                    store.save_metadata(current["account_id"], metadata)
                    if cacheable_detection(detection):
                        store.save_scan(current["account_id"], message_id, key, detection)
                    return {
                        **metadata,
                        "detection": detection,
                        "dynamic": latest_dynamic(
                            current["account_id"], message_id, parsed["body_hash"]
                        ),
                    }
                except ConnectorError as exc:
                    # One throttled message should not hide the rest of the inbox.
                    if exc.code not in {"mail_not_found", "message_too_large", "rate_limited"}:
                        raise
                    return {
                        "id": message_id,
                        "thread_id": "",
                        "subject": "가져오지 못한 메일",
                        "sender": "",
                        "received_at": None,
                        "labels": [],
                        "body_hash": None,
                        "trust": "UNTRUSTED",
                        "warnings": [exc.code],
                        "truncated": True,
                        "attachments": [],
                    }

        messages = await asyncio.gather(*(fetch(mid) for mid in ids))
        manual_verdicts = store.manual_verdicts(current["account_id"], ids)
        for message in messages:
            message["manual_verdict"] = manual_verdicts.get(message["id"])
        return {
            "messages": messages,
            "next_page_token": next_token,
            "result_size_estimate": estimate,
        }

    @application.get("/api/mails")
    async def list_mails(
        request: Request,
        limit: int = Query(20, ge=1, le=50),
        page_token: str | None = Query(None, max_length=2048),
    ):
        secret, current = session(request, required=True)
        limit_requests(secret, "list", 30)
        return await load_page(current, limit, page_token, secret)

    @application.get("/api/static-scan/status")
    async def static_scan_status(request: Request):
        secret, _ = session(request, required=True)
        limit_requests(secret, "static_scan_status", 300)
        return dict(application.state.static_scan_counts.get(secret, {"running": 0, "waiting": 0}))

    @application.post("/api/scan/file")
    async def scan_uploaded_file(request: Request, body: FileScanInput):
        secret, _ = csrf(request)
        if application.state.settings.app_mode == "google":
            session(request, required=True)
        limit_requests(secret, "file_scan", 30)
        if application.state.detector is None:
            raise ConnectorError(
                "detector_not_configured", "정적 검사 모델이 연결되지 않았습니다.", 503
            )
        return await asyncio.to_thread(scan_file, body, application.state.detector)

    def latest_dynamic(owner, message_id, body_hash):
        service = application.state.dynamic
        job = select_mail_dynamic_job(service.db.listing(owner), message_id, body_hash)
        return service.db.public(job)

    cancel_dynamic = install_dynamic_routes(application, session, csrf, limit_requests, get_mail)

    @application.post("/api/sync")
    async def sync(request: Request, limit: int = Query(20, ge=1, le=50)):
        """Push the latest mails and their verdicts to Supabase. Explicit, so a GET never writes."""
        secret, _ = csrf(request)
        _, current = session(request, required=True)
        limit_requests(secret, "sync", 10)
        sink = application.state.supabase
        if sink is None:
            raise ConnectorError("supabase_not_configured", "Supabase 설정이 없습니다.", 503)
        async with application.state.owner_locks[current["account_id"]]:
            _, current = session(request, required=True)
            if current["status"] != "active":
                raise ConnectorError("disconnect_pending", "연결 해제를 먼저 완료하세요.", 409)
            page = await load_page(current, limit, None)
            owner = (current["user_id"] if current["mode"] == "google"
                     else application.state.settings.supabase_user_id)
            saved = await sink.save_page(owner, current["email"], page["messages"])
        return {"saved": saved}

    @application.get("/api/mails/{message_id}")
    async def mail_detail(request: Request, message_id: str):
        secret, current = session(request, required=True)
        limit_requests(secret, "detail", 120)
        parsed = await get_mail(current, message_id)
        session(request, required=True)
        parsed.pop("pdf_texts", None)
        return parsed

    @application.put("/api/mails/{message_id}/verdict")
    async def set_mail_verdict(request: Request, message_id: str, body: ManualVerdictInput):
        secret, _ = csrf(request)
        _, current = session(request, required=True)
        limit_requests(secret, "manual_verdict", 90)
        if not MESSAGE_ID.fullmatch(message_id):
            raise ConnectorError("invalid_message_id", "메일 ID를 확인하세요.", 400)
        async with application.state.owner_locks[current["account_id"]]:
            _, current = session(request, required=True)
            saved = application.state.store.set_manual_verdict(
                current["account_id"], message_id, body.verdict
            )
            if not saved:
                raise ConnectorError("mail_not_found", "메일을 찾을 수 없습니다.", 404)
        return {"manual_verdict": body.verdict}

    @application.post("/api/disconnect")
    async def disconnect(request: Request):
        secret, _ = csrf(request)
        _, current = session(request, required=True)
        async with application.state.owner_locks[current["account_id"]]:
            _, current = session(request, required=True)
            if current["mode"] == "google":
                with application.state.store.connection() as conn:
                    conn.execute("UPDATE accounts SET status='disconnecting' "
                                 "WHERE id=? AND user_id=?",
                                 (current["account_id"], current["user_id"]))
                await application.state.google.revoke(current["account_id"])
            if application.state.supabase:
                owner = (current["user_id"] if current["mode"] == "google"
                         else application.state.settings.supabase_user_id)
                await application.state.supabase.delete_connection(
                    owner, current["email"])
            await cancel_dynamic(current["account_id"])
            application.state.store.forget_account(current["account_id"])
        response = JSONResponse({"disconnected": True})
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax")
        return response

    @application.post("/api/logout")
    async def logout(request: Request):
        secret, _ = csrf(request)
        application.state.store.delete_session(secret)
        response = JSONResponse({"logged_out": True})
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax")
        return response

    application.mount("/static", StaticFiles(directory=STATIC), name="static")
    return application


app = create_app()
