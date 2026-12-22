from __future__ import annotations

import asyncio
import base64
import contextvars
import json
import queue
import threading
import time
from collections import deque
from contextlib import AsyncExitStack, asynccontextmanager, closing
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryFile
from typing import Annotated, Literal
from urllib.parse import quote, unquote
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationInfo, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import ClientDisconnect

from superagent.core.contract_team import ContractTeam, ContractTeamSelection
from superagent.core.agent_loop import ActiveRunError
from superagent.core.artifact_formats import ArtifactKind
from superagent.core.cancellation import RunCancelled
from superagent.core.chat_connections import CONNECTIONS
from superagent.core import chat_jobs
from superagent.web import background
from superagent.gateway.chat_guides import instruction_info, starter_catalog
from superagent.gateway.models import Agent, StrictModel
from superagent.web import routing as model_routing
from superagent.gateway.versions import VersionConflict, check_version
from superagent.shared_agents import AudienceDraft, PublicationDraft
from superagent.gateway.config import EmbeddingConfig
from superagent.gateway.registry import parse_skill
from superagent.integrations.image_files import IMAGE_MIME, image_preview
from superagent.integrations.model_media import image_path
from superagent.integrations.legal_practice import PracticeRequest, uses_legal_practice
from superagent.integrations.garant import BrowserResult
from superagent.integrations.office_files import MAX_FILE, MAX_FILE_MIB, MIME, OfficeFileError, OfficeFiles
from superagent.service import Platform
from superagent.schedules import Schedule, Store, Scheduler, validate_target
from superagent.web.privacy import PrivacyBlock, RestoreBlock, detect_entities, privacy_target, restore_block
from superagent.web.word_addin import WORD_CSP, WORD_FILES_PATH, WORD_PAIR_PATH, WORD_PANEL, WordSelection, register_word_addin, require_word
from superagent.web.outlook_addin import OUTLOOK_PANEL, OUTLOOK_CSP, register_outlook_addin

OFFICE_BODY_TYPE = 'application/octet-stream'
LEGACY_OFFICE_BODY_LIMIT = 11_000_000
OFFICE_BODY_ERROR = f'Документ превышает лимит загрузки. Загружайте файлы до {MAX_FILE_MIB} МиБ.'
LEGACY_OFFICE_BODY_ERROR = 'JSON-загрузка файла превышает лимит. Прикрепите файл через интерфейс aiagent.'
CHAT_PREVIEWS_MAX_BYTES = 3_600_000


class SelectionEdit(StrictModel):
    path: str = Field(pattern=r'^(paragraph/[1-9][0-9]*|table/[1-9][0-9]*/[1-9][0-9]*/[1-9][0-9]*)$', max_length=80)
    old: str = Field(min_length=1, max_length=5000)
    new: str = Field(max_length=5000)


class SkillDraft(StrictModel):
    name: str
    metadata: str = Field(max_length=100_000)
    code: str = Field(max_length=1_000_000)


class SkillTest(SkillDraft):
    input: dict = Field(default_factory=dict)
    confirmed: bool = False


class WebSetting(StrictModel):
    web_enabled: bool | None = None
    knowledge_collections: list[str] | None = Field(default=None,max_length=20)
    smart_folders: list[str] | None = Field(default=None, max_length=10)
    memory_enabled: bool | None = None


ChatGuideName = Annotated[str, Field(pattern=r'^(?:starter:)?[a-z][a-z0-9_-]{0,63}$')]
InstructionHash = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


class ChatRequest(StrictModel):
    routing: model_routing.RoutingPolicy | None = None
    editor_rewrite: bool = False
    artifact_kind: ArtifactKind | None = None
    developer_template: bool = False
    selected_guides: list[ChatGuideName] = Field(default_factory=list, max_length=3)
    selected_guide_hashes: dict[ChatGuideName, InstructionHash] = Field(default_factory=dict, max_length=3)
    excluded_rules: list[Annotated[str, Field(pattern=r'^[a-f0-9]{32}$')]] = Field(default_factory=list, max_length=100)
    reasoning: model_routing.ReasoningChoice | None = None
    project_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    project_revision: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    agent: str | None = None
    conversation: bool = False
    connections: list[str] | None = Field(default=None, max_length=len(CONNECTIONS))
    model: str = Field(default="demo:office", pattern=r"^[a-z][a-z0-9_-]*:.+$")
    message: str = Field(min_length=1, max_length=100_000)
    transport: Literal["stream", "poll"] = "stream"
    web_enabled: bool | None = None
    knowledge_collections: list[str] | None = Field(default=None,max_length=20)
    images: list[str] = Field(default_factory=list)
    photo_ids: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    word_report: bool = False
    smart_folders: list[str] | None = Field(default=None, max_length=10)
    memory_enabled: bool | None = None
    quick_action: Literal['inbox'] | None = None
    contract_team: ContractTeamSelection | None = None
    legal_practice: PracticeRequest | None = None
    garant_browser: bool = False

    @field_validator('files', 'photo_ids')
    @classmethod
    def distinct_file_references(cls, values):
        # A library item should appear once in the prompt and resumed jobs.
        # Distinct documents may share a name.
        return list(dict.fromkeys(values))

    @field_validator('selected_guides')
    @classmethod
    def unique_guides(cls, names):
        if len(set(names)) != len(names):
            raise ValueError('Выберите разные навыки.')
        return names

    @field_validator('selected_guide_hashes')
    @classmethod
    def selected_hashes(cls, hashes, info: ValidationInfo):
        if hashes.keys() - set(info.data.get('selected_guides', ())):
            raise ValueError('Укажите версии только для выбранных навыков.')
        return hashes

    @field_validator("images")
    @classmethod
    def validate_images(cls, values):
        from superagent.core.images import validate_images
        return validate_images(values)

    session_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,80}$")


class MaskedDocumentRequest(StrictModel):
    local_only: bool = Field(default=False, strict=True)
    project_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    routing: model_routing.RoutingPolicy | None = None
    reasoning: model_routing.ReasoningChoice | None = None
    model: str = Field(pattern=r"^[a-z][a-z0-9_-]*:.+$", max_length=256)
    message: str = Field(min_length=1, max_length=100_000)


class ImportConversation(StrictModel):
    agent: str
    session_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,80}$')


class Decision(StrictModel):
    approved: bool
    repair: bool = False
    exchange_tools: list[str] | None = None


class Clarification(StrictModel):
    text: str = Field(min_length=1, max_length=100_000)


class Feedback(StrictModel):
    rating: Literal['good', 'bad'] | None


@dataclass
class Pending:
    details: dict
    deadline: float
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool = False
    repair: bool = False
    cancelled: threading.Event | None = None
    owner: str | None = None
    word_run: str | None = None
    browser_result: dict | None = None
    exchange_tools: frozenset[str] | None = None


class BrowserRunEvents:
    """Bounded event replay for the web chat. Older clients can still drain the queue."""

    def __init__(self, *, clarify=False, job=None):
        self.job = job
        self.can_clarify = clarify
        self.pending_text = None
        self.events = deque(maxlen=512)
        self.lock = threading.Lock()
        self.position = 0
        self.phase = 'thinking'
        self.phase_detail = None
        self.team = None
        self.partial = []
        self.length = 0
        self.terminal = None
        self.routing = None
        # Never contend with the disk write in clarify() on the asyncio loop.
        self._wait_lock = threading.Lock()
        self._waiters = set()

    async def wait_for_event(self, after, finished, timeout):
        signal = asyncio.Event()
        waiter = (asyncio.get_running_loop(), signal)
        with self._wait_lock:
            # Recheck the cursor while subscribing so a concurrent put cannot
            # leave a tab asleep when its next event is already available.
            if self.position != after or finished.is_set():
                return
            self._waiters.add(waiter)
        try:
            await asyncio.wait_for(signal.wait(), timeout)
        except TimeoutError:
            pass
        finally:
            with self._wait_lock:
                self._waiters.discard(waiter)

    def wake_readers(self):
        with self._wait_lock:
            if not self._waiters:
                return
            readers, self._waiters = self._waiters, set()
        for loop, signal in readers:
            try:
                loop.call_soon_threadsafe(signal.set)
            except RuntimeError:
                # The requesting client loop shut down before the worker.
                pass

    def clarify(self, text):
        with self.lock:
            if not self.can_clarify or self.terminal:
                raise HTTPException(409, 'Шаг уже завершён. Отправьте уточнение отдельным сообщением.')
            if self.pending_text:
                raise HTTPException(409, 'Предыдущее уточнение ещё ожидает обработки.')
            if self.job:
                self.job.update("request=json_set(request,'$.pending_note',?)", text)
            self.pending_text = text

    def take_clarification(self, *, last=False, finishing=False):
        # Decide whether to finish and close admission under the same lock as POST.
        with self.lock:
            text, self.pending_text = self.pending_text, None
            if last or (finishing and not text):
                self.can_clarify = False
            return text

    def put(self, event, timeout=None):
        with self.lock:
            self.position += 1
            self.events.append(event)
            if event.get('routing'):
                self.routing = event['routing']
            kind = event['type']
            if kind == 'delta':
                self.phase = 'writing'
                if self.length < 200000:
                    text = event['text'][:200000-self.length]
                    self.partial.append(text)
                    self.length += len(text)
            elif kind == 'phase':
                self.phase = event['phase']
                self.phase_detail = event.get('detail') if self.phase in ('mail_batch', 'mail_summary') else None
            elif kind == 'team_progress':
                self.team = event['members']
            elif kind == 'confirmation':
                self.phase = 'waiting'
            elif kind == 'skill_start':
                self.phase = event['skill']
            elif kind in ('skill_result', 'confirmation_result', 'clarification'):
                self.phase = 'analysis'
                self.partial.clear()
                self.length = 0
            elif kind in ('done', 'cancelled', 'error'):
                self.pending_text = None
                self.terminal = event
                self.partial.clear()
                self.length = 0
        self.wake_readers()

    def read(self, after, finished):
        with self.lock:
            start = self.position - len(self.events)
            if after > self.position:
                raise HTTPException(400, 'Неизвестная позиция ответа')
            if after < start:
                # A new reader or a tab that fell behind the ring buffer.
                batch = [self.terminal] if self.terminal else [
                    {'type': 'snapshot', **self.activity(), 'text': ''.join(self.partial), 'team': self.team,
                     **({'routing': self.routing} if self.routing else {})}]
            else:
                batch = list(self.events)[after-start:] if after != self.position else []
            return {'events': batch, 'cursor': self.position, 'done': finished.is_set(),
                    'gap': 0 <= after < start}

    def activity(self):
        phase = self.phase
        if phase in ('mail_batch', 'mail_summary') and self.phase_detail:
            return {'phase': phase, 'detail': self.phase_detail}
        return {'phase': phase}

    def compact(self):
        # Once the result is seen only the terminal event is needed for lagging tabs.
        with self.lock:
            self.events.clear()
            self.team = None
            self.partial.clear()

    def get_nowait(self):
        with self.lock:
            try:
                return self.events.popleft()
            except IndexError:
                raise queue.Empty from None

    def empty(self):
        with self.lock:
            return not self.events


def create_app(platform: Platform | None = None, root: Path | None = None, *, authentication: bool = True):
    from superagent.auth import Auth, ServiceProxy, current_service
    from superagent.notifications import Mailer
    owner = platform or Platform(root or Path.cwd())
    auth = Auth(owner.root) if authentication else None
    service = ServiceProxy() if auth else owner
    mailer = Mailer(owner.root)
    pending: dict[str, Pending] = {}
    pending_lock = threading.Lock()
    registry_lock = threading.RLock()
    model_discoveries = {}
    model_generations = {}
    tests_lock = threading.Semaphore(2)
    office_upload_slots = asyncio.Semaphore(4)
    streams_lock = threading.Lock()
    active_streams: set[threading.Event] = set()
    active_chat_sessions = set()
    stream_users = {}
    poll_runs = {}
    waiting_runs = deque()
    shutting_down = threading.Event()

    def revoke_streams(uid):
        with streams_lock:
            for cancel, owner_id in list(stream_users.items()):
                if owner_id == uid: cancel.set()
    static = Path(__file__).parent / "static"

    @asynccontextmanager
    async def lifespan(app):
        from superagent.audit.retention import AuditMaintenance
        mailer.start()
        scheduler = Scheduler(owner, auth, mailer.enqueue)
        scheduler.start()
        from superagent.core.folder_reviews import FolderReviewWorker
        folder_reviews = FolderReviewWorker(owner, auth)
        folder_reviews.start()
        from superagent.core.folder_context import FolderIndexWorker
        folder_index = FolderIndexWorker(owner, auth)
        folder_index.start()
        from superagent.channel_runtime import ChannelSupervisor
        channel_manager=ChannelSupervisor(owner,auth)
        app.state.channel_manager=channel_manager
        channel_manager.start()
        audit_maintenance = AuditMaintenance(owner)
        audit_maintenance.start()
        try:
            async with AsyncExitStack() as stack:
                state = {}
                if auth:
                    stack.enter_context(chat_drafts.lifetime())
                    mcp, transport = build_mcp()
                    await stack.enter_async_context(mcp.session_manager.run())
                    state['mcp_transport'] = transport
                shutting_down.clear()
                await background.recover(owner, auth, ChatRequest, chat)
                yield state
        finally:
            shutting_down.set()
            audio_uploads.clear()
            with streams_lock:
                jobs = [r for r in poll_runs.values() if r.get('job') and not r['done'].is_set()]
                for r in jobs:
                    if not r['cancel'].is_set():
                        r['suspend'] = True
                        r['cancel'].set()
                for r in poll_runs.values():
                    r['expiry'].cancel()
            # Let cancelled requests release model sockets and finish DB writes.
            limit = time.monotonic() + 3
            for r in jobs:
                await asyncio.to_thread(r['done'].wait, max(0, limit - time.monotonic()))
            audit_maintenance.close()
            channel_manager.close()
            scheduler.close()
            folder_reviews.close()
            folder_index.close()
            mailer.close()
            with streams_lock:
                for cancellation in active_streams:
                    cancellation.set()
            with pending_lock:
                for item in pending.values():
                    item.event.set()
            if platform is None:
                owner.close()
            if auth:
                for tenant in auth.services.values(): tenant.close()

    app = FastAPI(title="aiagent", lifespan=lifespan)
    app.state.platform = owner
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=owner.config.web_hosts)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        path = request.url.path
        client_api = path in ('/mcp', '/mcp/', '/api/v1') or path.startswith('/api/v1/')
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.headers.get('host', '')}"
        if origin and origin != expected:
            return JSONResponse({"detail": "Cross-origin requests are forbidden"}, status_code=403)
        binary_upload = request.method == 'POST' and path in (
            '/api/files', WORD_FILES_PATH, '/api/transcription', '/api/transcription/chunk')
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and not binary_upload:
            media_type = request.headers.get('content-type', '').split(';', 1)[0].strip().lower()
            if not media_type.startswith('application/json'):
                return JSONResponse({"detail": "application/json required"}, status_code=415)
            length = request.headers.get("content-length")
            if length and int(length) > 2_000_000:
                return JSONResponse({'detail': 'Request too large'}, status_code=413)
        context_token = None
        if client_api:
            if request.url.scheme != 'https' and request.url.hostname not in ('localhost', '127.0.0.1', '::1'):
                return JSONResponse({'detail': 'Для токенов требуется HTTPS'}, status_code=403)
            if not (path == WORD_PAIR_PATH and request.method == 'POST'):
                scheme, _, token = request.headers.get('authorization', '').partition(' ')
                from superagent.client_tokens import token_user, word_device_user
                user = None
                if auth and scheme.lower() == 'bearer':
                    lookup = word_device_user if path.startswith('/api/v1/word/') and token.startswith('wds_') else token_user
                    user = await run_in_threadpool(lookup, auth, token)
                if not user:
                    detail = 'Требуется действующее подключение Word' if path.startswith('/api/v1/word/') else 'Требуется личный токен API'
                    return JSONResponse({'detail': detail}, status_code=401,
                                        headers={'WWW-Authenticate': 'Bearer', 'Cache-Control': 'no-store'})
                if (bool(user.get('vscode')) != path.startswith('/api/v1/vscode/')
                        or bool(user.get('outlook')) != path.startswith('/api/v1/outlook/')):
                    return JSONResponse({'detail': 'Для этого подключения нужен токен соответствующего типа'},
                                        status_code=403, headers={'Cache-Control': 'no-store'})
                request.state.user, request.state.client_token = user, token
                context_token = current_service.set(auth.service(user))
        elif auth and path.startswith('/api/') and not path.startswith('/api/auth/'):
            user = await run_in_threadpool(auth.user, request.cookies.get('session'))
            if not user:
                return JSONResponse({'detail':'Требуется вход'},status_code=401)
            request.state.user = user
            context_token = current_service.set(auth.service(user))
        try:
            response = await call_next(request)
        finally:
            if context_token is not None: current_service.reset(context_token)
        if client_api or path=='/' or path.startswith(('/api/auth/', '/api/passkeys', '/api/access-tokens', '/api/privacy/', '/api/users/', '/api/admin/')):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if path.startswith('/static/speech-v1/') and response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        if path == '/static/private-v1/powerpoint.mjs':
            response.headers["Content-Security-Policy"] = "default-src 'none'; connect-src 'none'"
        elif path in ('/static/transcribe.worker.mjs', '/static/private-v1/ocr.js', '/static/private-v1/pdf.worker.mjs'):
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'")
        elif path == WORD_PANEL:
            response.headers["Content-Security-Policy"] = WORD_CSP
        elif path == OUTLOOK_PANEL:
            response.headers["Content-Security-Policy"] = OUTLOOK_CSP
        else:
            response.headers["X-Frame-Options"] = "DENY"
            connect = "'self' http://127.0.0.1:* http://[::1]:*" if path == '/' else "'self'"
            media = "; media-src 'self' blob:" if path == '/' else ""
            response.headers["Content-Security-Policy"] = f"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src {connect}; img-src 'self' data:{media}; frame-ancestors 'none'"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # FastAPI's default errors include the offending input, sometimes the whole document.
        if request.url.path.startswith('/api/privacy/'):
            return JSONResponse({'detail': 'Некорректные данные приватного запроса.'}, status_code=422)
        if request.url.path.startswith('/api/users/reset-password/'):
            return JSONResponse({'detail': 'Проверьте логин и новый пароль пользователя (12–256 символов).'}, status_code=422)
        if request.url.path.startswith(('/api/admin/', '/api/users/manage/passkey/', '/api/model-center/ner')):
            return JSONResponse({'detail': 'Проверьте параметры подтверждения.'}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(VersionConflict)
    async def version_conflict(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.exception_handler(ValueError)
    async def value_error(request, exc):
        return JSONResponse({"detail": str(exc) if auth else service.audit.redact(str(exc))}, status_code=400)

    @app.exception_handler(PermissionError)
    async def permission_error(request,exc):
        return JSONResponse({'detail':str(exc)},status_code=403)

    from superagent.core.providers.base import ProviderError
    @app.exception_handler(ProviderError)
    async def provider_error(request,exc):
        return JSONResponse({'detail':service.audit.redact(str(exc))},status_code=400)

    from superagent.web.admin_confirmation import register_admin_confirmation
    require_admin_role, require_admin = register_admin_confirmation(app, auth, owner.config.web_hosts)


    if auth:
        from superagent.web.identity import register_identity
        register_identity(app, auth, require_admin, owner.config.web_hosts)

    from superagent.web.notifications import register_notifications
    register_notifications(app, service, mailer, require_admin, registry_lock)

    @app.get('/api/auth/state')
    def auth_state(request: Request):
        if not auth: return {'authenticated':True}
        with auth.connect() as db: setup = db.execute('SELECT count(*) FROM users').fetchone()[0] == 0
        user=auth.user(request.cookies.get('session'))
        from superagent.passkeys import relying_party
        try:
            relying_party(request, owner.config.web_hosts)
            passkeys_available = True
        except ValueError:
            passkeys_available = False
        return {'setup':setup,'authenticated':bool(user),'user':user,'passkeys_available':passkeys_available,
                'directory_enabled':auth.directory is not None and not setup,
                'keycloak_enabled':auth.identity.keycloak is not None and not setup}

    @app.post('/api/auth/setup')
    def setup(draft: dict):
        return auth.create(draft.get('username',''),draft.get('password',''),bootstrap=True)

    @app.post('/api/auth/login')
    def login(draft: dict):
        return auth.login(draft.get('username',''),draft.get('password',''))

    @app.post('/api/auth/verify')
    def verify(draft: dict, request: Request):
        if draft.get('mobile') is True:
            from superagent import passkeys
            rp_id, origin = passkeys.relying_party(request, owner.config.web_hosts)
        token,codes=auth.verify(draft.get('challenge',''),draft.get('code',''))
        payload = {'ok':True, 'recovery_codes':codes}
        registration = None
        if draft.get('mobile') is True:
            # Only the just-completed password/SSO + second-factor flow can bootstrap a first key.
            user = auth.user(token)
            with auth.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if user and not db.execute('SELECT 1 FROM passkeys WHERE user=? AND rp_id=?',
                                           (user['id'],rp_id)).fetchone():
                    registration, payload['registration'] = passkeys.registration_options(
                        auth,db,user,token,'aiagent · мобильный ключ',rp_id,origin,'',mobile=True)
        response=JSONResponse(payload)
        if registration:
            response.set_cookie(passkeys.COOKIE,registration,max_age=passkeys.CEREMONY_TTL,
                                path='/api',httponly=True,samesite='strict',secure=request.url.scheme=='https')
        response.set_cookie('session',token,httponly=True,samesite='strict',secure=request.url.scheme=='https',max_age=43200)
        return response

    @app.post('/api/auth/logout')
    def logout(request: Request):
        with auth.connect() as db:
            db.execute('DELETE FROM sessions WHERE token=?',(auth.digest(request.cookies.get('session','')),))
        response=JSONResponse({'ok':True}); response.delete_cookie('session'); return response

    @app.post('/api/auth/recovery')
    def recovery(request: Request, draft: dict):
        user = auth.user(request.cookies.get('session'))
        if not user: raise HTTPException(401, 'Требуется вход')
        return {'recovery_codes': auth.rotate_recovery(user['id'], draft.get('password',''), draft.get('code',''))}

    @app.post('/api/auth/password')
    def change_password(request: Request, draft: dict):
        user = auth.user(request.cookies.get('session'))
        if not user: raise HTTPException(401, 'Требуется вход')
        auth.change_password(user['id'], draft.get('password',''), draft.get('code',''), draft.get('new_password',''))
        revoke_streams(user['id'])
        response=JSONResponse({'ok':True}); response.delete_cookie('session'); return response

    @app.post('/api/users/reset-2fa')
    def reset_two_factor(request: Request, draft: dict):
        require_admin_role(request)  # Password + 2FA alternative to /users/manage/passkey.
        uid = auth.reset_two_factor(request.state.user['id'],draft.get('username',''),draft.get('password',''),draft.get('code',''),
                                    session=request.cookies.get('session',''))
        revoke_streams(uid)
        return {'ok':True}

    @app.post('/api/users')
    def create_user(request: Request, draft: dict):
        require_admin(request)
        result=auth.create(draft.get('username',''),draft.get('password',''))
        with auth.connect() as db:
            target=db.execute('SELECT id FROM users WHERE username=?',(result['username'],)).fetchone()[0]
            auth.security_event(db,request.state.user['id'],target,'admin_user_created')
        return result

    @app.get('/api/users')
    def list_users(request: Request):
        require_admin(request)
        return auth.list_users(request.state.user['id'])

    @app.get('/api/user-groups')
    def list_user_groups(request: Request):
        require_admin(request)
        return auth.groups.list(request.state.user['id'], with_access=True)

    @app.delete('/api/user-groups/{group_id}')
    def delete_user_group(group_id: str, request: Request):
        require_admin(request)
        auth.groups.delete(request.state.user['id'], group_id)
        return {'ok': True}

    @app.post('/api/users/manage')
    def manage_user(request: Request,draft: dict):
        require_admin_role(request)  # These actions always verify the admin in the write transaction.
        uid=auth.manage_user(request.state.user['id'],draft.get('username',''),draft.get('action',''),
                             draft.get('password',''),draft.get('code',''),new_password=draft.get('new_password'),
                             session=request.cookies.get('session',''))
        revoke_streams(uid)
        return {'ok':True}

    @app.get('/api/schedules')
    def schedules():
        return Store(service.root).list()

    @app.post('/api/schedules')
    def add_schedule(draft: Schedule):
        validate_target(service.registry, draft)
        return {'id': Store(service.root).save(draft)}

    @app.put('/api/schedules/{id_}')
    def edit_schedule(id_: str, draft: Schedule):
        validate_target(service.registry, draft)
        return {'id': Store(service.root).save(draft, id_)}

    @app.post('/api/schedules/{id_}/toggle')
    def toggle_schedule(id_: str, draft: Decision):
        Store(service.root).toggle(id_, draft.approved)
        return {'ok': True}

    @app.delete('/api/schedules/{id_}')
    def delete_schedule(id_: str):
        Store(service.root).delete(id_)
        return {'ok': True}

    @app.get('/api/channels/status')
    def channel_status():
        manager=getattr(app.state,'channel_manager',None)
        return manager.status(service) if manager else []

    @app.get('/api/files')
    def list_files():
        return OfficeFiles(service.root).list()

    from superagent.web.file_library import register_file_library
    register_file_library(app, service)
    from superagent.web.private_word import register_private_word
    register_private_word(app, service)
    from superagent.web.transcription import register_transcription
    audio_uploads = register_transcription(app, auth, service)
    from superagent.web.file_versions import register_file_versions
    register_file_versions(app, service, SelectionEdit)
    from superagent.web.file_comparison import register_file_comparison
    register_file_comparison(app, service)
    from superagent.web.smart_folders import register_smart_folders
    register_smart_folders(app, service, auth, streams_lock, active_streams, stream_users)
    from superagent.web.agent_catalog import register_agent_catalog
    register_agent_catalog(app, owner.root, service, registry_lock)
    from superagent.web.quick_actions import register_quick_actions
    register_quick_actions(app, service, registry_lock)
    from superagent.web.projects import register_projects, current_project, bind_project
    from superagent.web.prompts import register_prompts
    register_projects(app, service, streams_lock, active_chat_sessions)
    from superagent.core import model_policy
    from superagent.web.model_center import register_center, workspace_policy
    from superagent.web.privacy import verify_masked
    register_center(app, service, auth, require_admin, tests_lock)
    from superagent.web.ner import register_ner
    register_ner(app, service, auth, require_admin, require_admin_role)

    @app.exception_handler(model_policy.PolicyDenied)
    async def policy_denied(request, exc):
        return JSONResponse({'detail':str(exc)},status_code=403)

    from superagent.web.budgets import register_budgets
    register_budgets(app, service, auth, require_admin)
    register_prompts(app, service, auth)
    from .team import register_team
    register_team(app, service, auth, registry_lock)
    from .temporary import register_temporary
    register_temporary(app, service, auth, streams_lock, active_streams, stream_users)
    from .studio import register_studio
    register_studio(app, service, auth, registry_lock, streams_lock, active_streams, stream_users)
    from superagent.web.reuse import register_reuse
    register_reuse(app, service, registry_lock)
    from superagent.web.dialog_history import register_dialog_history
    register_dialog_history(app, service)
    from superagent.web.branches import register_branches, relationships
    register_branches(app, service, streams_lock, active_chat_sessions)
    from superagent.web.chat_artifacts import register_chat_artifacts
    register_chat_artifacts(app, service)
    from superagent.web.mcp_connections import register_mcp_connections
    register_mcp_connections(app, service, registry_lock)
    from superagent.web.google_cloud import register_google_cloud
    register_google_cloud(app, service, registry_lock)
    from superagent.web.exchange import register_exchange
    register_exchange(app, service, registry_lock, tests_lock)

    async def upload_office_binary(request, name, *, reuse):
        async with office_upload_slots:
            with TemporaryFile() as upload:
                received = 0
                async for chunk in request.stream():
                    received += len(chunk)
                    if received > MAX_FILE:
                        raise HTTPException(413, OFFICE_BODY_ERROR)
                    if chunk:
                        await run_in_threadpool(upload.write, chunk)
                store = await run_in_threadpool(OfficeFiles, service.root)
                return await run_in_threadpool(store.save_stream, name, upload, reuse=reuse)

    async def upload_office_json(request):
        body = bytearray()
        async for chunk in request.stream():
            if len(chunk) > LEGACY_OFFICE_BODY_LIMIT - len(body):
                raise HTTPException(413, LEGACY_OFFICE_BODY_ERROR)
            body.extend(chunk)
        try:
            draft = json.loads(body)
            data = base64.b64decode(draft['data'], validate=True)
            name = draft['name']
        except (ValueError, KeyError, TypeError):
            raise OfficeFileError('Нужны имя файла и содержимое base64') from None
        # ZIP/XML parsing runs outside the event loop.
        return await asyncio.to_thread(OfficeFiles(service.root).save, name, data, reuse=True)

    async def receive_office_upload(request, *, word=False):
        started = time.monotonic()
        try:
            if word:
                require_word(request)
            media_type = request.headers.get('content-type', '').split(';', 1)[0].strip().lower()
            binary = media_type == OFFICE_BODY_TYPE
            if word and not binary:
                raise HTTPException(415, 'Требуется файл DOCX')
            if not binary and not media_type.startswith('application/json'):
                raise HTTPException(415, 'Нужен файл Office или JSON с содержимым файла в base64')
            try:
                length = int(request.headers.get('content-length', '0'))
            except ValueError:
                raise OfficeFileError('Указан неверный размер запроса') from None
            if length < 0:
                raise OfficeFileError('Указан неверный размер запроса')
            if length > (MAX_FILE if binary else LEGACY_OFFICE_BODY_LIMIT):
                raise HTTPException(413, OFFICE_BODY_ERROR if binary else LEGACY_OFFICE_BODY_ERROR)
            if binary:
                try:
                    name = unquote(request.headers.get('x-office-filename', ''), errors='strict')
                except UnicodeDecodeError:
                    raise OfficeFileError('Имя файла передано в неверной кодировке') from None
                if word and not name.lower().endswith('.docx'):
                    raise OfficeFileError('Требуется файл DOCX')
                return await upload_office_binary(request, name, reuse=not word)
            return await upload_office_json(request)
        except OfficeFileError as exc:
            status, reason = 400, str(exc)
        except HTTPException as exc:
            status, reason = exc.status_code, exc.detail
        except ClientDisconnect:
            status, reason = 400, 'Передача файла прервана до завершения загрузки'
        await run_in_threadpool(
            service.audit.record, agent='', kind='office_upload', status='error',
            output={'error': reason, 'http_status': status, 'channel': 'word' if word else 'web'},
            duration_ms=(time.monotonic() - started) * 1000,
        )
        raise HTTPException(status, reason)

    @app.post('/api/files')
    async def upload_file(request: Request):
        return await receive_office_upload(request)

    def office_download(file_id, *, word=False):
        from superagent.integrations.office_files import MIME
        store=OfficeFiles(service.root)
        info=store.info(file_id)
        if word and info['extension'] != 'docx':
            raise HTTPException(404, 'Файл Word не найден')
        return FileResponse(store.path(file_id),filename=info['name'],media_type=MIME[info['extension']],headers={'Cache-Control':'private, no-store'})

    @app.get('/api/files/{file_id}/download')
    def download_file(file_id: str):
        return office_download(file_id)

    @app.get('/api/files/{file_id}/pdf')
    def download_office_pdf(file_id: str):
        from superagent.integrations.document_import import export_pdf

        with OfficeFiles(service.root).open(file_id) as (info, stream):
            data = export_pdf(info['extension'], stream)
        name = quote(Path(info['name']).stem + '.pdf')
        return Response(data, media_type=MIME['pdf'], headers={
            'Content-Disposition': f"attachment; filename*=UTF-8''{name}", 'Cache-Control': 'private, no-store',
        })

    def photo_preview(store, file_id):
        with store.open(file_id) as (info, stream):
            if info['extension'] not in IMAGE_MIME:
                raise HTTPException(404, 'Превью доступно для изображений')
            return image_preview(stream, info['extension'])

    def chat_photo_sources(root, ids):
        store = OfficeFiles(root)
        generated = set()
        try:
            uploads = store.info_many(ids)
        except ValueError:
            # Generated images live outside the upload catalogue. Resolve mixed
            # selections against the same user's two stores, including trash checks.
            uploads = []
            for key in ids:
                try:
                    uploads.append(store.info(key))
                except ValueError:
                    image_path(root, key)
                    generated.add(key)
        if any(photo['extension'] not in IMAGE_MIME for photo in uploads):
            raise ValueError('К сообщению можно прикрепить только фотографии из своего пространства.')
        return store, generated

    @app.get('/api/files/{file_id}/preview')
    def preview_photo(file_id: str):
        preview = photo_preview(OfficeFiles(service.root), file_id)
        return Response(preview, media_type='image/jpeg', headers={'Cache-Control': 'private, no-store'})

    @app.get('/api/files/{file_id}/result')
    def preview_result(file_id: str, page: int = Query(1, ge=1)):
        from superagent.integrations.result_preview import preview

        return JSONResponse(preview(OfficeFiles(service.root), file_id, page),
                            headers={'Cache-Control': 'private, no-store'})

    @app.post('/api/files/{file_id}/revision')
    def download_revision(file_id: str, edit: SelectionEdit):
        from superagent.integrations.result_preview import revise_copy

        data = revise_copy(OfficeFiles(service.root), file_id, edit.path, edit.old, edit.new)
        return Response(data, media_type=MIME['docx'], headers={
            'Content-Disposition': 'attachment; filename="revision.docx"', 'Cache-Control': 'private, no-store',
        })

    @app.get('/api/files/{file_id}/fragments/{index}')
    def file_fragment(file_id: str, index: int, end: int | None = None):
        from superagent.integrations.document_sources import location_label

        end = index if end is None else end
        if not 1 <= index <= end <= 20_000:
            raise HTTPException(404, 'Фрагмент исходника не найден')
        store = OfficeFiles(service.root)
        try:
            with store.open(file_id) as (file, stream):
                fragments = store.extract(file, stream)
                first, last = fragments[index - 1], fragments[end - 1]
        except (ValueError, IndexError):
            raise HTTPException(404, 'Фрагмент исходника недоступен в вашем пространстве') from None
        location = location_label(file['extension'], first)
        if index != end:
            location += ' — ' + location_label(file['extension'], last)
        text = '\n'.join('' if row['value'] is None else str(row['value']) for row in fragments[index - 1:end])
        return JSONResponse({'name': file['name'], 'download': file['url'], 'location': location, 'text': text},
                            headers={'Cache-Control': 'private, no-store'})

    @app.post(WORD_FILES_PATH, status_code=201)
    async def upload_word_file(request: Request):
        return await receive_office_upload(request, word=True)

    @app.post(WORD_FILES_PATH + '/selection', status_code=201)
    def upload_word_selection(draft: WordSelection, request: Request):
        from superagent.integrations.office import create_bytes
        require_word(request)
        content = draft.text.replace('\r\n', '\n').replace('\r', '\n').replace('\x07', '')
        if not content.strip():
            raise HTTPException(400, 'В Word выделите текст для рецензирования')
        blocks = [{'type': 'paragraph', 'text': line} for line in content.split('\n')]
        return OfficeFiles(service.root).save('Выделение Word.docx', create_bytes('docx', {'blocks': blocks}, body_tabs=False))

    @app.get(WORD_FILES_PATH + '/{file_id}/download')
    def download_word_file(file_id: str, request: Request):
        require_word(request)
        return office_download(file_id, word=True)

    @app.get('/api/images/{file_id}')
    def download_image(file_id: str):
        return FileResponse(image_path(service.root,file_id),media_type='image/png',headers={'Cache-Control':'private, no-store'})

    @app.get('/api/knowledge')
    def knowledge_status():
        from superagent.integrations.knowledge import Knowledge
        return Knowledge(service.root).list()

    @app.get('/api/knowledge/collections')
    def knowledge_collections():
        from superagent.integrations.knowledge import Knowledge
        return Knowledge(service.root).collections()

    @app.get('/api/knowledge/graph')
    def knowledge_graph(collection: str = Query('', max_length=32), offset: int = Query(0, ge=0, le=5000)):
        from superagent.integrations.knowledge import Knowledge
        from superagent.integrations.knowledge_graph import graph
        with service.audit.track('__knowledge__', 'skill', 'knowledge_graph'):
            return JSONResponse(graph(Knowledge(service.root), collection or None, offset=offset),
                                headers={'Cache-Control': 'no-store'})

    @app.post('/api/knowledge/collections')
    def create_knowledge_collection(draft: dict):
        from superagent.integrations.knowledge import Knowledge
        return Knowledge(service.root).create_collection(draft.get('name'),draft.get('description',''))

    @app.get('/api/knowledge/collections/{collection_id}')
    def knowledge_collection(collection_id: str):
        from superagent.integrations.knowledge import Knowledge
        return Knowledge(service.root).list([collection_id])

    @app.delete('/api/knowledge/collections/{collection_id}')
    def delete_knowledge_collection(collection_id: str,draft: Decision):
        if not draft.approved:raise ValueError('Удаление требует подтверждения')
        from superagent.integrations.knowledge import Knowledge
        Knowledge(service.root).delete_collection(collection_id)
        return {'ok':True}

    @app.put('/api/knowledge/config')
    def knowledge_config(draft: EmbeddingConfig):
        from superagent.core.providers.pool import resolve_provider
        from superagent.settings import update
        provider=resolve_provider(service.config,draft.provider)
        if provider is None or provider.type!='openai':raise ValueError('Выберите OpenAI-совместимый провайдер embeddings')
        with registry_lock:update(service,{'embeddings':draft.model_dump()})
        return draft.model_dump()

    @app.post('/api/knowledge/collections/{collection_id}/index')
    def index_knowledge_file(collection_id: str,draft: dict):
        if draft.get('approved') is not True:raise ValueError('Нужно подтвердить передачу текста embedding-провайдеру')
        from superagent.integrations.knowledge import Knowledge
        with service.audit.track('__knowledge__', 'skill', 'knowledge_index'):
            result = Knowledge(service.root).index(service.config.model_copy(deep=True), draft.get('file_id'), collection_id)
        service.audit.record(agent='__knowledge__',kind='skill',skill='knowledge_index',input={'collection_id':collection_id,'file_id':draft.get('file_id')},output=result)
        return result

    @app.delete('/api/knowledge/collections/{collection_id}/documents/{file_id}')
    def forget_knowledge_file(collection_id: str,file_id: str,draft: Decision):
        if not draft.approved:raise ValueError('Удаление требует подтверждения')
        from superagent.integrations.knowledge import Knowledge
        return Knowledge(service.root).forget(file_id,collection_id)

    @app.post('/api/knowledge/collections/{collection_id}/note')
    def add_knowledge_note(collection_id: str,draft: dict):
        if draft.get('approved') is not True:raise ValueError('Нужно подтвердить передачу текста embedding-провайдеру')
        from superagent.integrations.knowledge import Knowledge
        from superagent.integrations.office_files import OfficeFiles
        from superagent.integrations.office import create_bytes
        title,text=draft.get('title',''),draft.get('text','')
        if not isinstance(title,str) or not 1<=len(title.strip())<=100 or not isinstance(text,str) or not 1<=len(text.strip())<=50000:raise ValueError('Заголовок: до 100 символов; текст: до 50000')
        store=Knowledge(service.root);store.validate_collections([collection_id])
        if not service.config.embeddings.enabled:raise ValueError('Сначала включите embedding-модель')
        filename=''.join('-' if c in '/\\\r\n\x00' else c for c in title.strip())+'.docx'
        # Index the note verbatim, including URLs and Markdown syntax.
        blocks = [{'type': 'paragraph', 'text': text[i:i+2000]} for i in range(0, len(text), 2000)]
        file = OfficeFiles(service.root).save(filename, create_bytes('docx', {'title': title, 'blocks': blocks}, body_tabs=False))
        with service.audit.track('__knowledge__', 'skill', 'knowledge_index'):
            result = store.index(service.config.model_copy(deep=True), file['id'], collection_id)
        service.audit.record(agent='__knowledge__',kind='skill',skill='knowledge_index',input={'collection_id':collection_id,'file_id':file['id']},output=result)
        return result

    def shared_store():
        from superagent.shared_agents import SharedAgents
        return SharedAgents(owner.root)

    @app.get('/api/shared-agents')
    def list_shared_agents(request: Request):
        user=getattr(request.state,'user',{})
        uid = user.get('id')
        memberships = auth.groups.memberships(uid) if auth and uid else set()
        admin = bool(user.get('admin'))
        return shared_store().list(memberships, actor=uid if admin else None, admin=admin)

    def validate_audience(request, groups):
        require_admin(request)
        if groups is not None:
            known = {group['id'] for group in auth.groups.list(request.state.user['id'])}
            if set(groups) - known:
                raise ValueError('Выберите существующие группы')

    @app.post('/api/shared-agents')
    def publish_agent(request: Request, draft: PublicationDraft):
        validate_audience(request, draft.group_ids)
        has_audience = 'group_ids' in draft.model_fields_set
        if draft.name.startswith('shared_'):
            raise ValueError('Выберите личного агента для публикации')
        with registry_lock:
            service.registry.scan()
            agent, _, revisions = service.registry.snapshot(draft.name)
            check_version(revisions['agent'], draft.expected)
            id_ = shared_store().publish(request.state.user['id'], agent, draft.group_ids,
                                         keep_audience=not has_audience, version=revisions['agent'])
            service.registry.scan()
        return {'id':id_}

    @app.put('/api/shared-agents/{id_}/audience')
    def shared_agent_audience(id_: str, request: Request, draft: AudienceDraft):
        if 'group_ids' not in draft.model_fields_set:
            raise ValueError('Укажите аудиторию агента')
        validate_audience(request, draft.group_ids)
        shared_store().set_audience(request.state.user['id'], id_, draft.group_ids, admin=True)
        service.registry.scan()
        return {'ok': True}

    @app.delete('/api/shared-agents/{id_}')
    def unpublish_agent(id_: str,request: Request):
        require_admin(request)
        shared_store().unpublish(request.state.user['id'],id_,admin=True)
        service.registry.scan()
        return {'ok':True}

    @app.post('/api/channels/{name}/test')
    def channel_test(name: str):
        from superagent.channels import test_channel
        if name not in service.config.channels:raise ValueError('Канал не найден')
        try:return test_channel(service,service.config.channels[name])
        except ValueError:raise
        except Exception:raise ValueError('Не удалось подключиться к каналу. Проверьте адрес, токен и доступ бота.') from None

    @app.get("/api/settings")
    def settings():
        from superagent.settings import public
        return public(service.config)

    @app.get('/api/provider-presets')
    def provider_presets():
        from superagent.gateway.provider_presets import PRESETS
        return PRESETS

    @app.get('/api/providers/capabilities')
    def provider_capabilities():
        from superagent.core.providers.pool import effective_providers
        from superagent.core.providers.capabilities import image_models
        return {name:{'type':p.type,'image_models':image_models(p),'embedding_models':[m for m in p.models if 'embed' in m.lower()]} for name,p in effective_providers(service.config).items()}

    @app.put("/api/settings")
    def save_settings(draft: dict, request: Request):
        from superagent.settings import update
        providers = draft.get('providers')
        # Administrator providers also populate the shared model catalogue.
        if auth and isinstance(providers, dict) and (request.state.user.get('admin') or any(
            isinstance(p, dict) and (p.get('privacy_model') is not None or p.get('routing')) for p in providers.values()
        )):
            require_admin(request)
        with registry_lock:
            return update(service, draft)

    @app.get('/api/connections/settings')
    def source_settings():
        from superagent.settings import public
        settings = public(service.config)
        return {key: settings[key] for key in ('connections', 'channels')}

    @app.put('/api/connections/settings')
    def save_source_settings(draft: dict):
        if draft.keys() - {'connections', 'channels'}:
            raise ValueError('Здесь можно изменить только источники и мессенджеры')
        from superagent.settings import update
        with registry_lock:
            settings = update(service, draft)
        return {key: settings[key] for key in ('connections', 'channels')}

    @app.put('/api/connections/settings/{name}')
    def save_single_source(name: str, draft: dict):
        from pydantic import ValidationError
        from superagent.settings import public, update
        with registry_lock:
            sources = public(service.config)['connections']
            if name not in sources:
                raise HTTPException(404, 'Источник не найден')
            sources[name].update(draft)
            try:
                return update(service, {'connections': sources})['connections'][name]
            except ValidationError as exc:
                errors = exc.errors(include_input=False, include_context=False, include_url=False)
                messages = [error['msg'].removeprefix('Value error, ') for error in errors]
                raise ValueError('\n'.join(messages)) from None

    @app.post('/api/connections/settings/{name}/folders')
    def imap_folders(name: str):
        from superagent.integrations.cloud_sources import mail_config
        from superagent.integrations.pim import list_folders
        try:
            config = mail_config(service.config.connections, name)
        except KeyError:
            raise HTTPException(404, 'Источник IMAP не найден') from None
        folders = list_folders(config)
        return JSONResponse({'folders': folders}, headers={'Cache-Control': 'no-store'})

    @app.post('/api/connections/settings/{name}/check')
    def check_single_source(name: str):
        from superagent.integrations.hub import Hub
        from superagent.web.source_checks import source_probe

        config = service.config
        if name not in type(config.connections).model_fields:
            raise HTTPException(404, 'Источник не найден')
        source = getattr(config.connections, name)
        if not source.enabled:
            raise ValueError('Включите источник и сохраните настройки')
        skill, payload, output_key = source_probe(name, source)
        started = time.monotonic()
        with service.audit.track('__test__', 'skill', skill):
            try:
                result = Hub(config, root=service.root, registry=service.registry).run(skill, payload)
            except ValueError as exc:
                reason = service.audit.redact(str(exc))
                service.audit.record(agent='__test__', kind='skill', skill=skill, status='error',
                                     output={'source': name, 'error': reason}, duration_ms=(time.monotonic()-started)*1000)
                raise ValueError(reason) from None
        summary = {'ok': True, 'sample_count': len(result[output_key])}
        service.audit.record(agent='__test__', kind='skill', skill=skill,
                             output={'source': name, **summary}, duration_ms=(time.monotonic()-started)*1000)
        return summary

    @app.post('/api/connections/setup/{name}/discover')
    def discover_pim_server(name: str, draft: dict):
        from superagent.web.pim_setup import discover_server
        if name not in ('imap', 'caldav'):
            raise HTTPException(404, 'Мастер подключения недоступен для этого источника')
        if not tests_lock.acquire(blocking=False):
            raise HTTPException(429, 'Сейчас выполняются другие проверки. Повторите через несколько секунд.')
        try:
            return discover_server(name, draft.get('domain'))
        finally:
            tests_lock.release()

    @app.post('/api/connections/setup/{name}')
    def setup_pim_source(name: str, draft: dict):
        from superagent.web.pim_setup import setup_candidate, verify_connection
        if name not in ('imap', 'caldav'):
            raise HTTPException(404, 'Мастер подключения недоступен для этого источника')
        previous = getattr(service.config.connections, name)
        candidate = setup_candidate(name, draft, previous)
        if not tests_lock.acquire(blocking=False):
            raise HTTPException(429, 'Сейчас выполняются другие проверки. Повторите через несколько секунд.')
        skill = name + '_read'
        started = time.monotonic()
        try:
            with service.audit.track('__test__', 'skill', skill):
                result = verify_connection(name, candidate)
            with registry_lock:
                if getattr(service.config.connections, name) != previous:
                    raise HTTPException(409, 'Настройки изменились в другой вкладке. Откройте мастер заново.')
                saved = save_single_source(name, candidate.model_dump())
        except ValueError as exc:
            reason = service.audit.redact(str(exc))
            service.audit.record(agent='__test__', kind='skill', skill=skill, status='error',
                                 output={'source': name, 'error': reason}, duration_ms=(time.monotonic()-started)*1000)
            raise ValueError(reason) from None
        finally:
            tests_lock.release()
        service.audit.record(agent='__test__', kind='skill', skill=skill,
                             output={'source': name, 'connected': True, **result}, duration_ms=(time.monotonic()-started)*1000)
        return {'settings': saved, **result}

    @app.post("/api/providers/test")
    def test_provider(draft: dict):
        from superagent.core.providers.factory import make_provider
        selected=draft.get('model','demo:office')
        from superagent.core.providers.pool import resolve_provider
        cfg=resolve_provider(service.config,selected.split(':',1)[0])
        if cfg and cfg.type=='openai' and cfg.base_url.startswith('https://api.openai.com') and not cfg.key():raise ValueError('API-ключ OpenAI не сохранён. Введите его в карточке модели и дождитесь сообщения о сохранении ключа.')
        model = make_provider(selected, service.config)
        try:
            with service.audit.track('__test__', 'model'):
                result = model.chat([{"role": "user", "content": "Reply OK"}], [])
            return {"ok": True, "response": result.get("content")}
        except Exception as exc:
            import re
            status=re.search(r'HTTP (\d{3})',str(exc))
            if isinstance(exc, ProviderError) and exc.status is not None and exc.status >= 500:
                raise ValueError(str(exc)) from None
            errors={'401':'API отклонил ключ: проверьте, что он действителен и сохранён.','403':'API запретил запрос: проверьте права ключа и доступность сервиса из региона сервера.','429':'API ограничил запросы: проверьте лимиты, квоту и баланс.','400':'API отклонил параметры: проверьте поддержку чата выбранной моделью.'}
            raise ValueError(errors.get(status[1],'Не удалось подключиться к модели. Проверьте адрес, ключ и имя модели') if status else 'Нет ответа модели: проверьте сеть, адрес API и время ожидания.') from None

    @app.post('/api/providers/models')
    def discover_models(draft: dict):
        from superagent.core.providers.discovery import list_models
        name, base = draft.get('name'), draft.get('base_url')
        from superagent.gateway.models import NAME
        import re
        if not isinstance(name,str) or not re.fullmatch(NAME,name):
            raise ValueError('Некорректное имя провайдера')
        from superagent.gateway.model_lists import snapshot
        with registry_lock:
            expected = snapshot(service.config,name)
            scope = (str(service.root),name)
            generation = uuid4().hex
            if len(model_generations) >= 128: model_generations.pop(next(iter(model_generations)))
            model_generations[scope] = generation
        key = draft.get('api_key') or ''
        if not isinstance(base, str) or not isinstance(key, str) or len(key) > 10000:
            raise ValueError('Некорректные настройки провайдера')
        if not key:
            stored = service.config.providers.get(name) if isinstance(name, str) else None
            if stored is not None and stored.base_url.rstrip('/') == base.rstrip('/'):
                key = stored.key()
        key_to_save=key
        if not key:
            from superagent.core.providers.pool import resolve_provider
            shared=resolve_provider(service.config,name)
            if shared and shared.base_url.rstrip('/')==base.rstrip('/'):key=shared.key()
        configured = service.config.providers.get(name)
        if configured and configured.base_url.rstrip('/') == base.rstrip('/') and not configured.verify_tls:
            models = list_models(base, key, verify_tls=False)
        else:
            models = list_models(base, key)
        ticket = uuid4().hex
        with registry_lock:
            now = time.monotonic()
            for old, value in list(model_discoveries.items()):
                if value['expires'] < now: model_discoveries.pop(old,None)
            if len(model_discoveries) >= 128:
                model_discoveries.pop(next(iter(model_discoveries)))
            model_discoveries[ticket] = {'root':str(service.root),'name':name,'base':base,'models':models,'key':key_to_save,'expected':expected,'generation':generation,'expires':now+120}
        return JSONResponse({'models': models, 'save_ticket':ticket}, headers={'Cache-Control': 'no-store'})

    @app.post('/api/providers/models/save')
    def persist_discovered_models(draft: dict, request: Request):
        from superagent.gateway.model_lists import save_models
        if auth and request.state.user.get('admin'):
            require_admin(request)
        ticket = draft.get('ticket')
        if not isinstance(ticket,str): raise ValueError('Некорректный запрос сохранения')
        with registry_lock:
            result = model_discoveries.get(ticket)
            if result is None or result['root'] != str(service.root) or result['expires'] < time.monotonic():
                raise ValueError('Запрос сохранения истёк. Обновите список моделей.')
            model_discoveries.pop(ticket)
            if model_generations.get((str(service.root),result['name'])) != result['generation']:
                raise ValueError('Начата более новая загрузка. Старый список не сохранён.')
            save_models(service,result['name'],result['base'],result['models'],result['expected'],key=result['key'])
        return JSONResponse({'saved':True,'models':result['models']}, headers={'Cache-Control':'no-store'})

    @app.get('/api/connection-examples')
    def connection_examples():
        from superagent.integrations.catalog import EXAMPLES
        examples = {**EXAMPLES, 'web_read': {'url': 'https://example.com'}}
        examples['imap_read'] = {'folder': next(iter(service.config.connections.imap.folders), 'INBOX'), 'query': 'ALL', 'limit': 5}
        return examples

    @app.post("/api/connections/{name}/test")
    def connection_test(name: str, draft: dict):
        from superagent.integrations.catalog import BUILTINS
        if name not in BUILTINS:
            raise ValueError("Неизвестное подключение")
        from superagent.integrations.task_writes import WRITE_TOOLS
        if name in WRITE_TOOLS or BUILTINS[name].irreversible:
            raise ValueError("Запись требует подтверждения в чате или CLI")
        if name == "ssh_run": raise ValueError("Выполняйте SSH через агента с подтверждением команды")
        with service.audit.track('__test__', 'skill', name):
            result = service.runner.builtins.run(name, draft)
        service.audit.record(agent="__test__", kind="skill", skill=name, input=draft, output=result)
        return result

    @app.get('/api/agent-templates/work_manager')
    def work_manager_template():
        from superagent.gateway.agent_templates import work_manager
        models=[f'{name}:{model}' for name,cfg in service.config.providers.items() if cfg.type!='demo' and (cfg.key() or cfg.type=='ollama') for model in cfg.models]
        return work_manager(models[0] if models else 'openai:gpt-4o-mini').model_dump()

    @app.get('/api/agent-templates/security_auditor')
    def security_auditor_template():
        from superagent.gateway.agent_templates import security_auditor
        return security_auditor().model_dump()

    @app.get('/api/agent-templates/software_developer')
    def developer_template():
        from superagent.gateway.agent_templates import software_developer
        return software_developer().model_dump()

    @app.get('/api/agent-templates/lawyer_rf')
    def lawyer_template():
        import yaml
        return Agent.model_validate(yaml.safe_load((owner.root/'agents/lawyer_rf.yaml').read_text())).model_dump()

    @app.get('/api/agent-templates/accountant_1c')
    def accountant_template():
        import yaml
        return Agent.model_validate(yaml.safe_load((owner.root/'agents/accountant_1c.yaml').read_text())).model_dump()

    @app.get("/api/workspace")
    def workspace(request: Request):
        with registry_lock:
            service.registry.scan()
            from superagent.core.chat_connections import available, exchange_access
            from superagent.core.providers.capabilities import fixed_reasoning, reasoning_options, supports_chat
            from superagent.core.providers.pool import effective_providers
            providers=effective_providers(service.config)
            shared = service.registry.shared_store
            privacy = workspace_policy(service,auth,providers)
            models = {f"{name}:{m}": reasoning_options(p, m)
                      for name, p in providers.items() for m in p.models if supports_chat(p, m)
                      and (privacy['models'] is None or f'{name}:{m}' in privacy['models'])}
            fixed = {}
            for ref in models:
                provider, _, model = ref.partition(':')
                if level := fixed_reasoning(providers[provider], model):
                    fixed[ref] = level
            return {"model_policy":privacy, "current_user":getattr(request.state,'user',None),"chat_connections": available(service.config), "shared_agents":shared.list() if shared else [],"agents": [a.model_dump() for a in service.registry.agents.values()],
                    "auto_models": model_routing.catalog(service.config, not auth or bool(request.state.user.get('admin')), service.root),
                    "legal_agents": [a.name for a in service.registry.agents.values() if uses_legal_practice(a)],
                    "starter_guides": starter_catalog(),
                    "exchange_access": exchange_access(service.registry.agents.values(), service.config),
                    "guides": [dict(g.model_dump(by_alias=True, exclude={'instructions'}),
                                    **instruction_info(g.instructions))
                               for g in service.registry.guides.values()] + [
                        dict(name=key, title=row['name'], author=row['author'], description=row['description'],
                             **instruction_info(row['instructions']),
                             **{'always-apply':row['always-apply']}) for key,row in service.registry.team_guides().items()
                        if key not in service.registry.guides],
                    "skills": [s.model_dump() for s in service.registry.skills.values()],
                    "errors": service.registry.errors,
                    "builtin_skills": list(__import__("superagent.integrations.catalog", fromlist=["BUILTINS"]).BUILTINS),
                    "reasoning_models": [ref for ref, options in models.items() if 'none' in options],
                    "reasoning_options": {ref: options for ref, options in models.items() if options},
                    "reasoning_fixed": fixed,
                    "models": list(models),
                    "providers": [{"name": name, "type": p.type, "configured": bool(p.key()) or p.type in ("demo", "ollama"),'shared':name in service.config._model_pool and p is service.config._model_pool[name]} for name, p in providers.items()]}

    @app.put("/api/agents/{name}")
    def save_agent(name: str, agent: Agent, markdown: bool = False, create_only: bool = False, expected: int | None = None):
        if name.startswith('shared_'):raise ValueError('Общего агента изменяет автор через публикацию личной версии. Для своей версии выберите другое имя.')
        if name != agent.name:
            raise ValueError("Agent name must match URL")
        with registry_lock:
            service.registry.scan()
            service.registry.save_agent(agent, markdown=markdown, create_only=create_only, expected=expected)
        return agent.model_dump()

    @app.post("/api/agents/{name}/build")
    def build_agent(name: str):
        with registry_lock:
            service.registry.scan()
            agent = service.registry.build(name)
        return {"ok": True, "agent": agent.model_dump()}

    @app.get("/api/skills/{name}")
    def get_skill(name: str):
        _, metadata, code = service.registry.read_skill(name)
        return {"name": name, "metadata": metadata, "code": code}

    @app.put("/api/skills/{name}")
    def save_skill(name: str, draft: SkillDraft):
        if name != draft.name:
            raise ValueError("Skill name must match URL")
        with registry_lock:
            service.registry.save_skill(name, draft.metadata, draft.code)
        return {"ok": True}

    @app.post("/api/skills/test")
    def test_skill(draft: SkillTest):
        from superagent.integrations.task_writes import WRITE_TOOLS
        if draft.name in WRITE_TOOLS: raise ValueError("Запись нельзя тестировать без предпросмотра и подтверждения в чате или CLI")
        skill = parse_skill(draft.metadata)
        if draft.name != skill.name:
            raise ValueError("Skill name must match metadata")
        protected = skill.irreversible or skill.permissions.subprocess or skill.permissions.filesystem or skill.permissions.network
        if protected and not draft.confirmed:
            raise HTTPException(409, {"confirmation_required": True, "permissions": skill.permissions.model_dump()})
        if not tests_lock.acquire(blocking=False):
            raise HTTPException(429, "Too many concurrent tests")
        started = time.monotonic()
        try:
            with service.audit.track('__test__', 'skill', skill.name):
                result = service.runner.executor.run(skill, draft.input, draft.code)
            status = "ok"
        except Exception as exc:
            result, status = {"error": service.audit.redact(str(exc))}, "error"
        finally:
            tests_lock.release()
        service.audit.record(agent="__test__", kind="skill", skill=skill.name, input=draft.input, output=result, status=status, duration_ms=(time.monotonic()-started)*1000)
        return {"status": status, "output": result}

    @app.get("/api/audit")
    def audit(agent: str | None = None, skill: str | None = None, status: str | None = None, date: str | None = None,
              limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
        return service.audit.query(agent, skill, status, date, limit, offset)

    def operation_sources(request, scope):
        from superagent.core.operations import workspace_sources
        if scope == 'all':
            if not auth:
                raise PermissionError('Только администратор')
            return workspace_sources(auth, request.state.user)
        name = request.state.user['username'] if auth else ''
        return [(name, name, service.operations.path, True)]

    @app.get('/api/operations/tokens')
    def operation_tokens(request: Request, scope: Literal['mine', 'all'] = 'mine',
                         period: Literal['7d', '30d', '90d', '365d', 'all'] = '30d',
                         account: str = Query('', max_length=41), model: str = Query('', max_length=250)):
        from superagent.core.operations import usage_summary
        data = usage_summary(operation_sources(request, scope), period, account, model)
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})

    @app.get('/api/operations/runs')
    def operation_runs(request: Request, scope: Literal['mine', 'all'] = 'mine',
                       account: str = Query('', max_length=41)):
        from superagent.core.operations import run_history
        data = run_history(operation_sources(request, scope), account)
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})

    @app.get('/api/audit/overview')
    def audit_overview(request: Request, scope: Literal['mine', 'all'] = 'mine', account: str = Query('', max_length=41),
                       agent: str = Query('', max_length=120), skill: str = Query('', max_length=120),
                       status: str = Query('', max_length=32), date: str = Query('', pattern=r'^(\d{4}-\d{2}-\d{2})?$'),
                       limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0, le=10000)):
        if scope == 'all':
            if not auth:
                raise PermissionError('Только администратор')
            from superagent.audit.overview import overview
            result = overview(auth, request.state.user['id'], account=account, agent=agent, skill=skill,
                              status=status, date=date, limit=limit, offset=offset)
        else:
            result = {'events': service.audit.query(agent, skill, status, date, limit, offset),
                      'active': service.audit.active(), 'accounts': []}
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    @app.get('/api/audit/request')
    def audit_request(request: Request, account: str = Query(pattern=r'^[a-z][a-z0-9_]{2,40}$'),
                      event_id: int = Query(ge=1), guest: str = Query('', pattern=r'^([a-f0-9]{64})?$')):
        if not auth:
            raise PermissionError('Только администратор')
        from superagent.audit.overview import request_text
        text = request_text(auth, request.state.user['id'], account, event_id, guest)
        if text is None:
            raise HTTPException(404, 'Запрос не найден')
        return JSONResponse({'text': text}, headers={'Cache-Control': 'no-store'})

    @app.get('/api/conversations')
    def conversations(archived: bool = False):
        memory = service.runner.conversation_memory()
        items = [{**row, 'scope': 'conversation'} for row in memory.sessions('__conversation__', archived=archived)]
        from superagent.core.memory import Memory
        databases = {}
        for agent in service.registry.history_agents():
            path = service.runner.memory_path(agent)
            databases.setdefault(path, []).append(agent.name)
        for path, names in databases.items():
            if path.is_file():
                items.extend({**row, 'scope': 'agent'} for row in Memory(path).sessions_for(names, archived=archived))
        items.sort(key=lambda row: row.get('archived_at', row['created']), reverse=True)
        return items if archived else items[:100]

    @app.post('/api/conversations/import')
    def import_conversation(draft: ImportConversation):
        from superagent.core.conversations import import_agent_history
        return {'session_id': import_agent_history(service, draft.agent, draft.session_id)}

    @app.get('/api/conversations/{session_id}/settings')
    def conversation_settings(session_id: str):
        from superagent.integrations.knowledge import Knowledge
        from superagent.integrations.smart_folders import SmartFolders
        memory=service.runner.conversation_memory()
        available={c['id'] for c in Knowledge(service.root).collections()}
        project = current_project(service, session_id)
        folders = memory.folders(session_id)
        if project:
            folders = [key for key in folders if key in project['folders']]
        return {**relationships(service, session_id), **({'project': project} if project else {}), 'web_enabled': memory.web(session_id), 'memory_enabled': memory.memory_enabled(session_id),
                'knowledge_collections':[id_ for id_ in memory.knowledge(session_id) if id_ in available],
                'smart_folders': [row['id'] for row in SmartFolders(service.root).select(folders, strict=False)] if folders else [],
                'context': memory.attached_context(session_id)}

    @app.put('/api/conversations/{session_id}/settings')
    def update_conversation_settings(session_id: str, draft: WebSetting):
        memory=service.runner.conversation_memory()
        with memory.connect() as db:
            if not db.execute('SELECT 1 FROM sessions WHERE id=?', (session_id,)).fetchone():
                raise HTTPException(404, 'Dialog not found')
        if draft.knowledge_collections is not None:
            from superagent.integrations.knowledge import Knowledge
            memory.knowledge(session_id,Knowledge(service.root).validate_collections(draft.knowledge_collections))
        if draft.smart_folders is not None:
            from superagent.integrations.smart_folders import SmartFolders
            project = current_project(service, session_id)
            if project and set(draft.smart_folders) - set(project['folders']):
                raise ValueError('Сначала добавьте папку в проект.')
            memory.folders(session_id, [row['id'] for row in SmartFolders(service.root).select(draft.smart_folders)])
        return {'web_enabled': memory.web(session_id, draft.web_enabled), 'memory_enabled': memory.memory_enabled(session_id, draft.memory_enabled),
                'knowledge_collections':memory.knowledge(session_id),
                'smart_folders': memory.folders(session_id), 'context': memory.attached_context(session_id)}

    @app.get('/api/conversations/{session_id}')
    def conversation_history(session_id: str):
        return service.runner.conversation_memory().load(session_id, include_message_ids=True)

    def save_response_feedback(memory, agent, session_id, message_id, draft):
        if not 1 <= message_id <= 2**63 - 1 or not memory.save_feedback(session_id, agent, message_id, draft.rating):
            raise HTTPException(404, 'Ответ в этом диалоге не найден')
        return {'rating': draft.rating}

    @app.put('/api/conversations/{session_id}/messages/{message_id}/feedback')
    def conversation_feedback(session_id: str, message_id: int, draft: Feedback):
        return save_response_feedback(service.runner.conversation_memory(), '__conversation__', session_id, message_id, draft)

    def download_answer(memory, agent, session_id, message_id, request, extension='docx'):
        from superagent.integrations.word_report import report_bytes
        answer = memory.answer_for_export(session_id, agent, message_id) if 1 <= message_id <= 2**63 - 1 else None
        if not answer or not answer[0].strip():
            raise HTTPException(404, 'Ответ в этом диалоге не найден')
        content, layout = answer
        origin = str(request.base_url).rstrip('/')
        if extension == 'pdf':
            from superagent.integrations.pdf_report import report_pdf
            data = report_pdf(service.root, content, source_origin=origin)
        else:
            data = report_bytes(content, source_origin=origin, layout=layout)
        label = 'Отчёт'
        if extension == 'docx':
            label = {'resume': 'Резюме', 'standard': 'Документ'}.get(layout, label)
        filename = quote(f'{label} aiagent — {message_id}.{extension}')
        return Response(data, media_type=MIME[extension], headers={
            'Content-Disposition': f"attachment; filename*=UTF-8''{filename}", 'Cache-Control': 'no-store',
        })

    @app.get('/api/conversations/{session_id}/messages/{message_id}/word')
    def conversation_report(session_id: str, message_id: int, request: Request):
        return download_answer(service.runner.conversation_memory(), '__conversation__', session_id, message_id, request)

    @app.get('/api/conversations/{session_id}/messages/{message_id}/pdf')
    def conversation_pdf(session_id: str, message_id: int, request: Request):
        return download_answer(service.runner.conversation_memory(), '__conversation__', session_id, message_id, request, 'pdf')

    @app.get("/api/sessions/{agent}")
    def sessions(agent: str):
        entity = service.registry.build(agent)
        return service.runner.memory(entity).sessions(agent)

    @app.get("/api/sessions/{agent}/{session_id}")
    def history(agent: str, session_id: str):
        entity = service.registry.build(agent)
        memory = service.runner.memory(entity)
        memory.ensure(session_id, agent, "Диалог")
        return memory.load(session_id, include_message_ids=True)

    def agent_memory_settings(agent, session_id, enabled=None):
        memory = service.runner.memory(service.registry.build(agent))
        with memory.connect() as db:
            if not db.execute('SELECT 1 FROM sessions WHERE id=? AND agent=?', (session_id, agent)).fetchone():
                raise HTTPException(404, 'Диалог не найден')
        return {'memory_enabled': memory.memory_enabled(session_id, enabled)}

    @app.get('/api/sessions/{agent}/{session_id}/memory')
    def get_agent_memory_settings(agent: str, session_id: str):
        return {**agent_memory_settings(agent, session_id), **relationships(service, session_id, agent)}

    @app.put('/api/sessions/{agent}/{session_id}/memory')
    def update_agent_memory_settings(agent: str, session_id: str, draft: WebSetting):
        return agent_memory_settings(agent, session_id, draft.memory_enabled)

    @app.put('/api/sessions/{agent}/{session_id}/messages/{message_id}/feedback')
    def agent_feedback(agent: str, session_id: str, message_id: int, draft: Feedback):
        entity = service.registry.build(agent)
        return save_response_feedback(service.runner.memory(entity), agent, session_id, message_id, draft)

    @app.get('/api/sessions/{agent}/{session_id}/messages/{message_id}/word')
    def agent_report(agent: str, session_id: str, message_id: int, request: Request):
        entity = service.registry.build(agent)
        return download_answer(service.runner.memory(entity), agent, session_id, message_id, request)

    @app.get('/api/sessions/{agent}/{session_id}/messages/{message_id}/pdf')
    def agent_pdf(agent: str, session_id: str, message_id: int, request: Request):
        entity = service.registry.build(agent)
        return download_answer(service.runner.memory(entity), agent, session_id, message_id, request, 'pdf')

    def approval_open(item):
        return not item.event.is_set() and time.monotonic() < item.deadline and not item.cancelled.is_set()

    @app.get('/api/confirmations')
    def open_confirmations(request: Request):
        requester = request.state.user['id'] if auth else None
        with pending_lock:
            approvals = [item.details for item in pending.values() if item.owner == requester and approval_open(item)]
        return JSONResponse(approvals, headers={'Cache-Control': 'no-store'})

    def decide_confirmation(approval_id, decision, request, *, word_run=None):
        with pending_lock:
            item = pending.get(approval_id)
            if item is not None and auth and item.owner != request.state.user["id"]:
                raise HTTPException(404,"Confirmation not found")
            if item is None or not approval_open(item):
                raise HTTPException(404, "Confirmation expired or already resolved")
            if decision.approved and 'garant_browser' in item.details:
                raise HTTPException(409, 'Для этого действия ожидается результат из вкладки ГАРАНТа.')
            if word_run is not None and (item.word_run != word_run or item.details['skill'] not in {'office_read', 'office_redline'}):
                raise HTTPException(404, 'Подтверждение не относится к этому запросу Word')
            if decision.repair and (decision.approved or not any(
                check['status'] == 'invalid' for check in item.details.get('word_review', {}).get('checks', [])
            )):
                raise HTTPException(400, 'Запрос на исправление доступен для пакета с проблемными правками')
            # Only omission means "use the offered defaults" for older clients.
            if 'exchange_tools' in decision.model_fields_set:
                scope = item.details.get('exchange_scope')
                if not decision.approved or item.details['skill'] != 'exchange_access' or not scope:
                    raise HTTPException(400, 'Выбор действий доступен только при разрешении доступа к Exchange.')
                offered = {action['name'] for account in scope['accounts'] for action in account['actions']}
                tools = decision.exchange_tools or []
                selected = frozenset(tools)
                if not selected or len(selected) != len(tools) or not selected <= offered:
                    raise HTTPException(400, 'Выберите одно или несколько предложенных действий Exchange без повторов.')
                item.exchange_tools = selected
            item.approved = decision.approved
            item.repair = decision.repair
            item.event.set()
        return {"ok": True}

    @app.post("/api/confirmations/{approval_id}")
    def decide(approval_id: str, decision: Decision, request: Request):
        return decide_confirmation(approval_id, decision, request)

    @app.post('/api/confirmations/{approval_id}/garant')
    def receive_garant(approval_id: str, result: BrowserResult, request: Request):
        requester = request.state.user['id'] if auth else None
        with pending_lock:
            item = pending.get(approval_id)
            if item is None or item.owner != requester or 'garant_browser' not in item.details or not approval_open(item):
                raise HTTPException(404, 'Запрос к ГАРАНТу истёк или уже завершён.')
            config = service.config.connections.garant
            if not config.enabled or config.auth_mode != 'browser':
                raise HTTPException(409, 'Обновились настройки ГАРАНТа. Повторите запрос в диалоге.')
            item.browser_result = result.for_request(item.details['garant_browser'])
            item.approved = True
            item.event.set()
        return {'ok': True}

    @app.get('/api/connections/garant/browser-login')
    def garant_browser_login():
        config = service.config.connections.garant
        if not config.enabled or config.auth_mode != 'browser':
            raise HTTPException(409, 'Включите вход в ГАРАНТ через Chrome в настройках подключения.')
        login = config.browser_login
        return JSONResponse({'login': login.model_dump() if login else None}, headers={'Cache-Control': 'no-store'})

    def find_poll_run(run_id, request, *, word=False):
        with streams_lock:
            item = poll_runs.get(run_id)
        user = request.state.user if auth else {}
        if (item is None or item['owner'] != user.get('id') or item.get('token_id') != user.get('token_id')
                or item.get('word_device') != user.get('word_device') or (word and not item['word_run'])):
            raise HTTPException(404, 'Запуск не найден или истёк')
        return item

    @app.post('/api/v1/word/runs/{run_id}/confirmations/{approval_id}')
    def confirm_word_run(run_id: str, approval_id: str, decision: Decision, request: Request):
        require_word(request)
        find_poll_run(run_id, request, word=True)
        return decide_confirmation(approval_id, decision, request, word_run=run_id)

    @app.get('/api/chat/continuations')
    def continuations(request: Request):
        user = request.state.user if auth else {}
        with streams_lock:
            rows = [{**item['resume'], 'run_id': key, 'done': item['done'].is_set(),
                     **item['events'].activity(), 'can_clarify': item['events'].can_clarify and not item['done'].is_set(),
                     'outcome': (item['events'].terminal or {}).get('type')}
                    for key, item in reversed(poll_runs.items())
                    if item.get('resume') and not item.get('seen') and item['owner'] == user.get('id')
                    and not user.get('token_id') and not user.get('word_device')]
        if not user.get('token_id') and not user.get('word_device'):
            saved = chat_jobs.receipts(service.operations.path)
            handled = {item['run_id'] for item in saved}
            rows = saved + [item for item in rows if item['run_id'] not in handled]
            rows.sort(key=lambda r:r['started'], reverse=True)
        return JSONResponse(rows, headers={'Cache-Control': 'no-store'})

    @app.post('/api/chat/runs/{run_id}/seen')
    def mark_seen(run_id: str, request: Request):
        durable = chat_jobs.seen(service.operations.path, run_id)
        with streams_lock:
            if durable and run_id not in poll_runs:
                return {'ok': True}
        item = find_poll_run(run_id, request)
        if not item.get('resume') or not (durable or item['done'].is_set()):
            raise HTTPException(409, 'Запуск ещё не завершён или недоступен')
        with streams_lock:
            item['seen'] = True
            item['events'].compact()
        return {'ok': True}

    # Also called synchronously by the client API and registered by VS Code.
    def poll_chat(run_id: str, request: Request, after: int | None = None):
        if after is not None:
            try:
                item = find_poll_run(run_id, request)
            except HTTPException:
                user = request.state.user if auth else {}
                if after < -1 or user.get('word_device') or user.get('token_id'):
                    raise
                event = background.terminal(service, run_id)
                if event is None:
                    raise
                return JSONResponse({'events':[event], 'cursor':max(after, 0)+1, 'done':True, 'gap':True},
                                    headers={'Cache-Control':'no-store'})
            if not item.get('resume') or after < -1:
                raise HTTPException(404, 'Восстановление этого запуска недоступно')
            # A post-restart stream has a fresh event window, even if an old
            # cursor coincides numerically. A new generation starts at 2**40.
            return JSONResponse(item['events'].read(after, item['done']), headers={'Cache-Control':'no-store'})
        return poll_response(run_id, request)

    @app.get('/api/chat/runs/{run_id}')
    async def browser_poll_chat(run_id: str, request: Request, after: int | None = None,
                                wait_ms: Annotated[int, Query(ge=0, le=4000)] = 0):
        if wait_ms and after is not None and after >= 0:
            try:
                item = await run_in_threadpool(find_poll_run, run_id, request)
            except HTTPException:
                # poll_chat handles expired runs and the user's saved receipts.
                item = None
            if item and item.get('resume'):
                await item['events'].wait_for_event(after, item['done'], wait_ms / 1000)
        # Recheck ownership and replay state, including expiry during the wait.
        return await run_in_threadpool(poll_chat, run_id, request, after)

    def poll_response(run_id, request, *, word=False):
        item = find_poll_run(run_id, request, word=word)
        out = []
        for _ in range(256):
            try: event = item['events'].get_nowait()
            except queue.Empty: break
            if event is not None: out.append(event)
        done = item['done'].is_set() and item['events'].empty()
        if done:
            with streams_lock: poll_runs.pop(run_id, None)
            if item.get('job'):
                chat_jobs.seen(service.operations.path, run_id)
            if item.get('expiry'): item['expiry'].cancel()
        return JSONResponse({'events': out, 'done': done}, headers={'Cache-Control': 'no-store'})

    @app.post('/api/chat/runs/{run_id}/clarify')
    def clarify_chat(run_id: str, draft: Clarification, request: Request):
        item = find_poll_run(run_id, request)
        if not item.get('resume') or item['done'].is_set() or item['cancel'].is_set():
            raise HTTPException(409, 'Уточнение для этого запуска недоступно.')
        if not draft.text.strip():
            raise HTTPException(400, 'Введите уточнение.')
        item['events'].clarify(draft.text.strip())
        return {'ok': True}

    @app.post('/api/chat/runs/{run_id}/helpers/{name}/cancel')
    def cancel_helper(run_id: str, name: str, request: Request):
        item = find_poll_run(run_id, request)
        team = item.get('delegation')
        if not item.get('resume') or not team or not team.cancel(name):
            raise HTTPException(409, 'Помощник уже завершил работу или не запущен.')
        return {'ok': True}

    @app.post('/api/chat/runs/{run_id}/cancel')
    def cancel_poll_chat(run_id: str, request: Request):
        item = find_poll_run(run_id, request)
        if not item['done'].is_set():
            item['cancel'].set()
            if item.get('job'):
                item['job'].finish('cancelled')
        return {'ok': True}

    @app.get('/api/v1/word/runs/{run_id}')
    def poll_word_run(run_id: str, request: Request):
        require_word(request)
        return poll_response(run_id, request, word=True)

    @app.post('/api/v1/word/runs/{run_id}/cancel')
    def cancel_word_run(run_id: str, request: Request):
        require_word(request)
        find_poll_run(run_id, request, word=True)['cancel'].set()
        return {'ok': True}

    @app.post("/api/chat")
    async def chat(draft: ChatRequest, request: Request):
        masked = getattr(request.state, 'masked_document', False)
        mode = ('local' if getattr(request.state,'local_only',False) else 'masked') if masked else 'normal'
        project_id = getattr(request.state,'policy_project',None) if masked else draft.project_id
        with model_policy.model_scope(project_id, mode):
            model_policy.request_policy(service.config)
            return await start_chat(draft, request)

    async def start_chat(draft: ChatRequest, request: Request):
        recovery = getattr(request.state, 'recovery', None)
        original_message = draft.message
        if draft.selected_guides:
            if (draft.quick_action or draft.legal_practice or getattr(request.state, 'client_token', None)
                    or getattr(request.state, 'masked_document', False) or getattr(request.state, 'code_mode', None)
                    or getattr(request.state, 'word_file', None) or getattr(request.state, 'user', {}).get('word')):
                raise ValueError('Разовый выбор навыков доступен только в обычном веб-чате.')
            # Fail before allocating a session, starting a run or consuming the user’s budget.
            await run_in_threadpool(service.registry.chat_guides, draft.selected_guides, draft.selected_guide_hashes)
        has_photos = bool(draft.images or draft.photo_ids)
        if draft.images and draft.photo_ids:
            raise ValueError('Передайте фотографии одним способом.')
        if draft.legal_practice and (not draft.conversation or not draft.agent or draft.quick_action
                                     or draft.contract_team or draft.files or has_photos or draft.word_report
                                     or getattr(request.state, 'client_token', None)):
            raise ValueError('Подбор судебной практики доступен в веб-диалоге с агентом-юристом')
        if draft.quick_action and (not draft.conversation or draft.agent or getattr(request.state, 'client_token', None)):
            raise ValueError('Быстрый разбор входящих доступен в обычном веб-чате')
        if draft.smart_folders and not draft.conversation:
            raise ValueError('Подключите умные папки в настройках диалога')
        if draft.smart_folders:
            from superagent.integrations.smart_folders import SmartFolders
            SmartFolders(service.root).select(draft.smart_folders)
        if draft.knowledge_collections is not None:
            from superagent.integrations.knowledge import Knowledge
            Knowledge(service.root).validate_collections(draft.knowledge_collections)
        photo_store = None
        generated_photos = set()
        if draft.photo_ids:
            photo_store, generated_photos = await run_in_threadpool(chat_photo_sources, service.root, draft.photo_ids)
        attached = []
        if draft.files:
            store = OfficeFiles(service.root)
            attached = await run_in_threadpool(store.info_many, draft.files)
            if not recovery or not recovery.restored:
                draft.message+='\n\nПрикреплённые файлы (для чтения используй office_read):\n'+json.dumps([{'file_id':f['id'],'name':f['name']} for f in attached],ensure_ascii=False)
        if draft.developer_template:
            # The bundled developer is available in VS Code even in a fresh
            # workspace. Use it for this chat without creating a personal agent.
            if (not auth or getattr(request.state, 'client_token', None) or not draft.conversation
                    or draft.agent != 'software_developer' or draft.quick_action or draft.contract_team):
                raise HTTPException(400, 'Встроенный разработчик доступен в обычном веб-диалоге')
            with registry_lock:
                entry = vscode_agents().get(draft.agent)
                if not entry or draft.agent in service.registry.agents or entry[0].model != draft.model:
                    raise HTTPException(409, 'Агент или модель изменились. Откройте задание из VS Code заново.')
                request.state.code_agent = selected_agent = entry[0]
        else:
            selected_agent = service.registry.build(draft.agent) if draft.agent else None
        if draft.legal_practice:
            if not uses_legal_practice(selected_agent):
                raise ValueError('Подключите агента-юриста')
            if draft.legal_practice.uploaded_copy:
                from superagent.integrations.legal_sources import MAX_RESPONSE
                copy = OfficeFiles(service.root).info(draft.legal_practice.uploaded_copy.file_id)
                if copy['extension'] != 'pdf' or copy['size'] > MAX_RESPONSE:
                    raise ValueError('Для сверки по копии нужен PDF до 12 МиБ')
        if not selected_agent and not draft.conversation: raise ValueError('Выберите агента или обычный чат')
        from superagent.auth import RevocableSessionEvent
        client_token = getattr(request.state, 'client_token', None)
        word_file = getattr(request.state, 'word_file', None)
        code_agent = getattr(request.state, 'code_agent', None)
        code_mode = getattr(request.state, 'code_mode', None)
        is_word = word_file or getattr(request.state, 'user', {}).get('word')
        source = 'word' if is_word else 'vscode' if code_mode else 'api' if client_token else 'chat'
        # Only attachments resolved in this user's file store count, never IDs in the prompt or history.
        chat_attachments = ({f['id']: f['extension'] for f in attached}
                            if source == 'chat' and not draft.quick_action else {})
        masked_document = source in ('api', 'chat') and getattr(request.state, 'masked_document', False)
        route = None
        admin = not auth or bool(request.state.user.get('admin'))
        if draft.routing:
            if source != 'chat' or not draft.conversation or code_agent or draft.legal_practice:
                raise ValueError('Автовыбор модели доступен только в веб-чате.')
            if recovery:
                route = request.state.auto_route
                if not route or route['receipt']['model'] != draft.model:
                    raise ValueError('Не удалось восстановить выбор модели.')
            else:
                route = await run_in_threadpool(model_routing.select_route, service, draft, selected_agent,
                                                admin, masked_document, original_message)
                draft.model = route['receipt']['model']
            if selected_agent:
                selected_agent = selected_agent.model_copy(update={'model': draft.model})
        elif draft.conversation and not draft.agent:
            from superagent.core.providers.factory import make_provider
            make_provider(draft.model, service.config)
        if not route:
            ref = (selected_agent.model if selected_agent and not selected_agent.name.startswith('shared_')
                   else draft.model)
            from superagent.core.providers.pool import resolve_provider
            endpoint = resolve_provider(service.config, ref.partition(':')[0])
            if endpoint:
                model_policy.guard_provider(service.config, ref, endpoint)
        trusted_only = bool(route and (masked_document or draft.routing.trusted_only))
        garant_browser = source == 'chat' and draft.garant_browser
        contract_team = None
        if draft.contract_team:
            if not draft.conversation or draft.quick_action or client_token or word_file or code_agent or code_mode or has_photos:
                raise ValueError('Командная проверка доступна в веб-диалоге с офисными файлами')
            team_model = selected_agent.model if selected_agent and not selected_agent.name.startswith('shared_') else draft.model
            contract_team = ContractTeam(draft.contract_team, attached, service.registry, service.audit,
                                         draft.agent or 'plain_chat', team_model, draft.model)
        word_device = request.state.user.get('word_device') if auth else None
        cancellation = RevocableSessionEvent(auth, client_token or request.cookies.get('session'),
                                              external=bool(client_token), word_device=bool(word_device)) if auth else threading.Event()
        if recovery and auth:
            cancellation = background.RecoveredSession(auth, recovery, request.state.user['id'])
        if draft.project_id and (not draft.conversation or masked_document or source != 'chat'):
            raise ValueError('Проект доступен только в обычном веб-диалоге.')
        override = None
        initial_receipt = route['receipt'] if route else None
        if route:
            cancellation.model_route = initial_receipt
        if draft.reasoning is not None:
            if source != 'chat' or not draft.conversation or draft.legal_practice:
                raise ValueError('Выбор уровня рассуждения доступен в веб-чате.')
            if not route:
                from superagent.core.budgets import estimate_tokens
                from superagent.core.providers.factory import make_provider
                if not endpoint:
                    raise ValueError('Выберите доступную модель чата.')
                setting, initial_receipt = model_routing.selected_model_reasoning(
                    endpoint, ref, draft.reasoning, task=original_message,
                    tokens=estimate_tokens(original_message) if draft.reasoning == 'auto' else 0,
                    files=len(draft.files), photos=len(draft.photo_ids or draft.images),
                    intent=model_routing.task_intent(draft),
                    pinned=bool(selected_agent and not selected_agent.name.startswith('shared_')))
                cancellation.reasoning_receipt = initial_receipt
                override = make_provider(ref, service.config)
                override.reasoning = setting
        check_project = draft.conversation and (draft.project_id or draft.session_id)
        draft.session_id = draft.session_id or uuid4().hex
        session_key = (service.root, '__conversation__' if draft.conversation else draft.agent, draft.session_id)
        browser_poll = (source == 'chat' or masked_document) and draft.transport == 'poll'
        durable = browser_poll and not masked_document and not word_device and not client_token
        run_id = recovery.id if recovery else uuid4().hex
        job = (recovery or chat_jobs.ChatJob(service.operations.path, run_id)) if durable else None
        resume = None
        if draft.artifact_kind and (not job or not draft.conversation or draft.legal_practice
                                    or draft.quick_action or contract_team or draft.word_report):
            raise ValueError('Выберите один формат ответа в обычном чате.')
        if draft.editor_rewrite and (not job or draft.legal_practice or draft.quick_action or contract_team
                                     or draft.word_report or draft.files or has_photos):
            raise ValueError('Предложить замену можно только для текста в обычном чате.')
        if job:
            job.editor = draft.editor_rewrite
            job.artifact_kind = draft.artifact_kind
            resume = {'id': draft.session_id, 'scope': 'conversation' if draft.conversation else 'agent',
                      'agent': draft.agent or 'plain_chat',
                      'started': recovery.recovery['started'] if recovery else chat_jobs.now_ms()}
            cancellation.chat_job = job
            job.recoverable = not (contract_team or draft.legal_practice or draft.quick_action
                                   or has_photos or draft.developer_template)
        with streams_lock:
            if session_key in active_chat_sessions:
                raise HTTPException(409, str(ActiveRunError()))
            queued = bool(job and (waiting_runs or len(active_streams) >= 4))
            if (not job and len(active_streams) >= 4) or (queued and len(waiting_runs) >= 12):
                raise HTTPException(429, "Too many active runs")
            if draft.transport == 'poll' and len(poll_runs) >= 64:
                # Retain short-lived replay for other tabs without consuming active run slots.
                expired = next((key for key, row in poll_runs.items() if row.get('seen')), None)
                if expired is None:
                    expired = next((key for key, row in poll_runs.items() if row.get('resume') and row['done'].is_set()), None)
                if expired is None:
                    raise HTTPException(429, 'Слишком много запусков. Повторите позже.')
                poll_runs.pop(expired)['expiry'].cancel()
            project = bind_project(service, draft) if check_project else None
            if job and not recovery:
                snapshot = draft.model_copy(update={'message':original_message}).model_dump_json(exclude_defaults=True)
                if route:
                    snapshot = json.dumps({**json.loads(snapshot), '_auto_route': route}, ensure_ascii=False)
                job.enqueue(resume, snapshot, auth.digest(request.cookies['session']) if auth else None, queued=queued)
            if queued:
                waiting_runs.append(cancellation)
            else:
                active_streams.add(cancellation)
            active_chat_sessions.add(session_key)
            stream_users[cancellation] = request.state.user["id"] if auth else None
        clarify = browser_poll and not any((masked_document, word_device, client_token, word_file,
                                             code_agent, draft.quick_action, contract_team, draft.legal_practice))
        delegation = None
        if clarify and not trusted_only and draft.conversation and selected_agent and selected_agent.subagents:
            from superagent.core.subagents import SubagentTeam
            delegation = SubagentTeam(service.registry, service.audit, attached)
        events = BrowserRunEvents(clarify=clarify, job=job) if browser_poll else queue.Queue(maxsize=512)
        ids = set()
        run_done = threading.Event()
        if recovery:
            events.position = 1 << 40
            events.pending_text = getattr(request.state, 'pending_note', None)
        if queued:
            events.put({'type': 'phase', 'phase': 'queued'})
        entry = None
        if draft.transport == 'poll':
            with streams_lock:
                if job:
                    for previous in poll_runs.values():
                        old = previous.get('resume')
                        if (old and previous['owner'] == (request.state.user['id'] if auth else None)
                                and old['id'] == resume['id'] and old['scope'] == resume['scope']
                                and (draft.conversation or old['agent'] == resume['agent'])):
                            previous['seen'] = True
                entry = poll_runs[run_id] = {'resume': resume, 'job':job, 'owner': request.state.user['id'] if auth else None,
                                    'token_id': request.state.user.get('token_id') if auth else None,
                                    'word_device': word_device, 'word_run': bool(word_file),
                                    'events': events, 'cancel': cancellation, 'done': run_done, 'delegation': delegation}
            def expire():
                if not job:
                    cancellation.set()
                with streams_lock: poll_runs.pop(run_id, None)
            expiry = threading.Timer(900, expire)
            expiry.daemon = True
            with streams_lock: poll_runs[run_id]['expiry'] = expiry
            # For normal chat this is a replay cache TTL, never a task timeout.
            if not job:
                expiry.start()

        def emit(event):
            while not cancellation.is_set():
                try:
                    events.put(event, timeout=.25)
                    return True
                except queue.Full:
                    pass
            return False

        def confirm(event):
            with pending_lock:
                item = pending.get(event["id"])
            if item is None:
                return False
            while not cancellation.is_set() and time.monotonic() < item.deadline:
                if item.event.wait(.25):
                    break
            with pending_lock:
                pending.pop(event["id"], None)
            expired = not item.event.is_set()
            approved = not expired and item.approved and not cancellation.is_set()
            repair = not expired and item.repair and not cancellation.is_set()
            result = {'type': 'confirmation_result', 'id': event['id'], 'approved': approved, 'expired': expired, 'repair': repair}
            selected = item.exchange_tools if approved else None
            if selected is not None:
                result['exchange_tools'] = sorted(selected)
            emit(result)
            if selected is not None:
                return selected
            if approved and item.browser_result is not None:
                return item.browser_result
            return 'repair' if repair else approved

        def worker():
            terminal_delivered = False
            try:
                if queued:
                    while not cancellation.is_set():
                        with streams_lock:
                            if waiting_runs[0] is cancellation and len(active_streams) < 4:
                                waiting_runs.popleft()
                                active_streams.add(cancellation)
                                break
                        cancellation.wait(.2)
                    if cancellation.is_set():
                        return
                    events.phase = 'thinking'
                if job:
                    if cancellation.is_set():
                        return
                    if queued:
                        if draft.project_id:
                            bind_project(service, draft)
                        if draft.files:
                            store = OfficeFiles(service.root)
                            store.info_many(draft.files, require_files=True)
                    job.begin()
                access = model_policy.request_policy(service.config)
                if masked_document and access.mode != 'normal':
                    verify_masked(service.config, draft.message, cancellation)
                provider = override
                if route:
                    plan = model_routing.ModelPlan(
                        service, route, cancellation, auth=auth, request=request,
                        agent='privacy_mac' if masked_document else draft.agent or 'plain_chat',
                        trusted_only=trusted_only, reasoning=draft.reasoning, recovery=recovery,
                        session_id=None if masked_document else draft.session_id)
                    provider = plan.start()
                    cancellation.model_plan = plan
                images = draft.images
                if photo_store is not None:
                    images = []
                    preview_bytes = 0
                    for photo_id in draft.photo_ids:
                        if cancellation.is_set():
                            return
                        if photo_id in generated_photos:
                            with image_path(service.root, photo_id).open('rb') as stream:
                                preview = image_preview(stream, 'png')
                        else:
                            preview = photo_preview(photo_store, photo_id)
                        preview_bytes += len(preview)
                        if preview_bytes > CHAT_PREVIEWS_MAX_BYTES:
                            raise ValueError('Общий размер превью фотографий превышает 3,6 МБ. Разделите фото на несколько сообщений.')
                        images.append('data:image/jpeg;base64,' + base64.b64encode(preview).decode('ascii'))
                take = events.take_clarification if clarify else None
                if masked_document:
                    run = service.runner.run_masked_document(draft.message, draft.model, cancellation, provider)
                elif draft.conversation:
                    run = service.runner.run_conversation(draft.message, draft.model, provider=provider, project=project, attached_agent=draft.agent, session_id=draft.session_id, confirm=confirm, cancelled=cancellation, images=images, web_enabled=draft.web_enabled, connections=draft.connections,knowledge=draft.knowledge_collections, word_file=word_file, word_report=draft.word_report, code_agent=code_agent, code_mode=code_mode, folders=draft.smart_folders, quick_action=draft.quick_action, memory_enabled=draft.memory_enabled, excluded_rules=draft.excluded_rules, contract_team=contract_team, legal_practice=draft.legal_practice, source=source, chat_attachments=chat_attachments, selected_guides=draft.selected_guides, selected_guide_hashes=draft.selected_guide_hashes, garant_browser=garant_browser, take_clarification=take, delegation=delegation)
                else:
                    run = service.runner.run(draft.agent, draft.message, draft.session_id, confirm, cancelled=cancellation, images=images, web_enabled=draft.web_enabled,knowledge=draft.knowledge_collections, word_report=draft.word_report, memory_enabled=draft.memory_enabled, excluded_rules=draft.excluded_rules, source=source, chat_attachments=chat_attachments, selected_guides=draft.selected_guides, selected_guide_hashes=draft.selected_guide_hashes, garant_browser=garant_browser, take_clarification=take)
                with closing(run):
                    for event in run:
                        if cancellation.is_set():
                            break
                        if initial_receipt and event['type'] in ('session', 'done', 'error'):
                            event = {**event, 'routing': getattr(cancellation, 'model_route', initial_receipt)}
                        if event['type'] == 'clarification' and job:
                            # A new clarification may already have arrived. Don't erase it.
                            job.update("request=CASE WHEN json_extract(request,'$.pending_note')=? "
                                       "THEN json_remove(request,'$.pending_note') ELSE request END",event['text'])
                        if event['type'] == 'session' and not masked_document and (draft.files or draft.photo_ids):
                            service.operations.record_inputs([*(draft.files or []), *(draft.photo_ids or [])])
                        if event['type'] == 'confirmation':
                            deadline = time.monotonic() + service.config.confirmation_timeout
                            with pending_lock:
                                pending[event['id']] = Pending(details=event, deadline=deadline, cancelled=cancellation,
                                                               owner=request.state.user['id'] if auth else None,
                                                               word_run=run_id if word_file else None)
                                ids.add(event['id'])
                            mailer.enqueue(service.root, 'approvals')
                        delivered = emit(event)
                        if event['type'] in ('done', 'error'):
                            terminal_delivered = delivered
            except ActiveRunError as exc:
                emit({'type': 'error', 'error': str(exc), 'code': 'active_run'})
            except Exception as exc:
                emit({"type": "error", "error": service.audit.redact(str(exc)),
                      **({'routing': getattr(cancellation, 'model_route', initial_receipt)} if initial_receipt else {})})
            finally:
                # The poll handle can outlive the request. Release the live provider and session.
                cancellation.model_plan = None
                with pending_lock:
                    for id_ in ids:
                        pending.pop(id_, None)
                with streams_lock:
                    if cancellation in waiting_runs:
                        waiting_runs.remove(cancellation)
                    active_streams.discard(cancellation)
                    active_chat_sessions.discard(session_key)
                    stream_users.pop(cancellation, None)
                if browser_poll and not terminal_delivered and cancellation.is_set():
                    events.put({'type': 'cancelled'})
                if delegation:
                    with streams_lock:
                        if run_id in poll_runs:
                            poll_runs[run_id].pop('delegation', None)
                if job:
                    terminal = events.terminal or {}
                    try:
                        if entry.get('suspend') and not terminal_delivered:
                            job.handoff()
                        else:
                            job.finish(terminal.get('type', 'error'), terminal.get('message_id'))
                    finally:
                        run_done.set()
                        # The last event may already have been read while the
                        # durable receipt was still being committed.
                        events.wake_readers()
                    if not shutting_down.is_set():
                        expiry.start()
                else:
                    run_done.set()
                if draft.transport != 'poll':
                    emit(None)

        worker_context = contextvars.copy_context()
        if draft.transport == 'poll':
            threading.Thread(target=lambda: worker_context.run(worker), daemon=True).start()
            return JSONResponse({'run_id': run_id, 'session_id': draft.session_id, **({'routing':initial_receipt} if initial_receipt else {}), **({'can_clarify': True} if clarify else {})}, headers={'Cache-Control': 'no-store'})
        async def stream():
            threading.Thread(target=lambda: worker_context.run(worker), daemon=True).start()
            try:
                while True:
                    if cancellation.is_set() or await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.to_thread(events.get, True, 1)
                    except queue.Empty:
                        yield ": keepalive\n\n"
                        continue
                    if event is None:
                        break
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
            finally:
                cancellation.set()
                with pending_lock:
                    for id_ in ids:
                        item = pending.pop(id_, None)
                        if item:
                            item.event.set()

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get('/api/privacy/model')
    def privacy_model(project_id: str | None = None):
        model_policy.current(service.config, project_id).require('redaction')
        details, _ = privacy_target(service.config)
        return JSONResponse(details, headers={'Cache-Control': 'no-store'})

    async def private_operation(draft: PrivacyBlock, request: Request, process, payload):
        config = service.config
        model_policy.current(config, draft.project_id).require('redaction')
        details, target = privacy_target(config)
        if not target or draft.connection != details['connection']:
            raise HTTPException(409, 'Подключение для обезличивания изменилось. Проверьте его и повторите запрос.')
        cancelled = threading.Event()
        with streams_lock:
            if len(active_streams) >= 4:
                raise HTTPException(429, 'Слишком много запусков. Повторите позже.')
            active_streams.add(cancelled)
            stream_users[cancelled] = request.state.user['id'] if auth else None
        try:
            with model_policy.model_scope(draft.project_id, 'redaction'):
                job = asyncio.create_task(asyncio.to_thread(process, config, target, payload, cancelled))
            while not job.done():
                await asyncio.wait([job], timeout=0.25)
                if await request.is_disconnected():
                    cancelled.set()
            result = await job
            if cancelled.is_set():
                raise RunCancelled()
            return JSONResponse(result, headers={'Cache-Control': 'no-store'})
        except RunCancelled:
            raise HTTPException(409, 'Обработка остановлена.') from None
        finally:
            cancelled.set()
            with streams_lock:
                active_streams.discard(cancelled)
                stream_users.pop(cancelled, None)

    @app.post('/api/privacy/redact')
    async def redact_block(draft: PrivacyBlock, request: Request):
        return await private_operation(draft, request, detect_entities, draft.text)

    @app.post('/api/privacy/restore')
    async def restore_private_block(draft: RestoreBlock, request: Request):
        return await private_operation(draft, request, restore_block, draft)

    @app.post('/api/privacy/runs', status_code=202)
    async def process_masked_document(draft: MaskedDocumentRequest, request: Request):
        request.state.masked_document = True
        request.state.policy_project = draft.project_id
        request.state.local_only = draft.local_only
        response = await chat(ChatRequest(
            model=draft.model, message=draft.message, reasoning=draft.reasoning, routing=draft.routing, conversation=True, transport='poll',
            connections=[], web_enabled=False, knowledge_collections=[],
        ), request)
        response.status_code = 202
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get("/sw.js")
    def worker():
        return FileResponse(static / "sw.js", media_type="text/javascript", headers={"Cache-Control":"no-cache"})

    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/auth/keycloak/callback")
    @app.get("/")
    def index():
        return FileResponse(static / "index.html")

    from superagent.web.release_routes import register_release_routes
    register_release_routes(app, current_service.get if auth else lambda: owner, auth)

    if auth:
        from superagent.web.account_access import access_routes
        from superagent.web.client_api import register_client_api
        from superagent.web.vscode import register_vscode
        app.include_router(access_routes(auth, owner.config.web_hosts, revoke_streams))
        register_word_addin(app, static, auth)
        register_outlook_addin(app, static, service)
        from superagent.web.chat_drafts import register_chat_drafts
        vscode_agents = register_vscode(app, service, registry_lock, ChatRequest, chat, poll_chat, cancel_poll_chat)
        chat_drafts = register_chat_drafts(app, service, auth, registry_lock, vscode_agents)
        build_mcp = register_client_api(app, service, registry_lock, ChatRequest, chat, poll_chat, cancel_poll_chat)

    return app
