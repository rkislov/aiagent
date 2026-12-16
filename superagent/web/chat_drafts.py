"""One-use, account-bound handoff from desktop clients to an authenticated web chat."""
import asyncio
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from superagent.gateway.models import StrictModel
from superagent.integrations.office_files import OfficeFiles
from .client_api import office_agents, shared_chat_model
from .outlook_addin import MailContent
from .vscode import CodeRequest, RunRequest
from .word_addin import WordReview, require_word

LIFETIME = 600
UNAVAILABLE = ('Черновик недоступен. Проверьте, что вошли в тот же аккаунт. '
               'Ссылка действует 10 минут и открывается один раз.')
NO_STORE = {'Cache-Control': 'no-store'}


class Claim(StrictModel):
    draft_id: str = Field(pattern=r'^[a-f0-9]{32}$')


class MailDraft(StrictModel):
    agent: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    message: str = Field(min_length=1, max_length=10000)
    mail: MailContent


@dataclass(frozen=True)
class PendingDraft:
    owner: str
    token_id: str
    device: str | None
    expires: float
    source: str
    agent: str
    message: str
    context: str
    file_id: str | None
    template: bool


class DraftStore:
    """Process-local like the live chat queue. Never persist email or code before Send."""
    def __init__(self):
        self.items = {}
        self.lock = threading.Lock()

    def _expire(self):
        expired = [key for key, row in self.items.items() if row.expires <= time.monotonic()]
        for key in expired:
            del self.items[key]

    @contextmanager
    def lifetime(self):
        loop = asyncio.get_running_loop()

        def sweep():
            nonlocal timer
            with self.lock:
                self._expire()
            timer = loop.call_later(15, sweep)

        timer = loop.call_later(15, sweep)
        try:
            yield
        finally:
            timer.cancel()
            with self.lock:
                self.items.clear()

    def put(self, user, source, agent, message, context='', file_id=None, template=False):
        if not message.strip():
            raise HTTPException(400, 'Опишите задачу для агента')
        if len(context) + len(message) > 99_500:
            raise HTTPException(413, 'Сократите текст или выберите меньше файлов')
        with self.lock:
            self._expire()
            if len(self.items) >= 256 or sum(d.owner == user['id'] for d in self.items.values()) >= 12:
                raise HTTPException(429, 'Слишком много черновиков. Откройте один из них или подождите 10 минут.')
            key = uuid4().hex
            self.items[key] = PendingDraft(user['id'], user['token_id'], user.get('word_device'),
                                           time.monotonic() + LIFETIME, source, agent, message.strip(),
                                           context, file_id, template)
        return JSONResponse({'draft_id': key, 'expires_in': LIFETIME}, status_code=201, headers=NO_STORE)

    def take(self, key, uid):
        with self.lock:
            self._expire()
            row = self.items.get(key)
            if not row or row.owner != uid:
                raise HTTPException(404, UNAVAILABLE, headers=NO_STORE)
            return self.items.pop(key)


def _still_connected(auth, row):
    with auth.connect() as db:
        if not db.execute('SELECT 1 FROM client_tokens WHERE id=? AND user=? AND expires>?',
                          (row.token_id, row.owner, time.time())).fetchone():
            return False
        return not row.device or bool(db.execute(
            'SELECT 1 FROM word_devices WHERE token_id=? AND digest=? AND paired=1 AND expires>?',
            (row.token_id, row.device, time.time())).fetchone())


def _document(service, file_id):
    try:
        files = OfficeFiles(service.root)
        info = files.info(file_id)
        files.path(file_id)
    except ValueError:
        raise HTTPException(404, 'Документ недоступен. Откройте его заново из Word.') from None
    if info['extension'] != 'docx':
        raise HTTPException(400, 'Для передачи из Word нужен DOCX')
    return {key: info[key] for key in ('id', 'name', 'url', 'size', 'extension')}


def _mail_context(mail):
    if not (mail.subject.strip() or mail.body.strip() or mail.attachments):
        raise HTTPException(400, 'Откройте письмо или вставьте его текст')
    lines = []
    if mail.subject:
        lines.append('Тема письма — ' + mail.subject)
    if mail.sender:
        lines.append('Отправитель — ' + mail.sender)
    if mail.truncated:
        lines.append('Письмо или список вложений сокращены.')
    if mail.attachments:
        lines.append('Вложения (доступны только названия и размеры)')
        lines.extend(f'• {item.name} ({item.size} байт)' for item in mail.attachments)
    return '\n'.join([*lines, '', mail.body]).strip()


def _code_context(draft):
    if isinstance(draft, CodeRequest):
        if not draft.code.strip() or '\x00' in draft.code:
            raise HTTPException(400, 'Нужен текстовый фрагмент кода')
        return f'{draft.filename} · {draft.language} · со строки {draft.start_line}\n\n{draft.code}'
    return '\n\n'.join(f'{item.path} · {item.language}\n\n{item.code}' for item in draft.files)


def register_chat_drafts(app, service, auth, registry_lock, vscode_agents):
    store = DraftStore()

    def check_agent(name):
        try:
            service.registry.build(name)
        except ValueError:
            raise HTTPException(409, 'Проверьте модель и навыки выбранного агента или выберите другого.') from None

    def target(source, name):
        with registry_lock:
            if source == 'vscode':
                found = vscode_agents().get(name)
                if found:
                    if name in service.registry.agents:
                        check_agent(name)
                    return found[0].model, name not in service.registry.agents
            else:
                found = office_agents(service.registry).get(name)
                if found:
                    check_agent(name)
                    model = found['model']
                    if name.startswith('shared_'):
                        model = shared_chat_model(service.config, model)
                    return model, False
        raise HTTPException(404, 'Агент или его модель больше недоступны')

    @app.get('/api/v1/outlook/agents')
    def outlook_agents():
        with registry_lock:
            return {'agents': list(office_agents(service.registry).values())}

    @app.post('/api/v1/word/drafts', status_code=201)
    def word_draft(draft: WordReview, request: Request):
        require_word(request)
        target('word', draft.agent)
        _document(service, draft.file_id)
        return store.put(request.state.user, 'word', draft.agent, draft.message, file_id=draft.file_id)

    @app.post('/api/v1/outlook/drafts', status_code=201)
    def mail_draft(draft: MailDraft, request: Request):
        target('outlook', draft.agent)
        return store.put(request.state.user, 'outlook', draft.agent, draft.message, _mail_context(draft.mail))

    @app.post('/api/v1/vscode/drafts', status_code=201)
    def code_draft(draft: RunRequest, request: Request):
        _, template = target('vscode', draft.agent)
        return store.put(request.state.user, 'vscode', draft.agent, draft.instruction,
                         _code_context(draft), template=template)

    @app.post('/api/chat/drafts/claim')
    def claim(draft: Claim, request: Request):
        row = store.take(draft.draft_id, request.state.user['id'])
        if not _still_connected(auth, row):
            raise HTTPException(404, UNAVAILABLE, headers=NO_STORE)
        model, template = target(row.source, row.agent)
        if template != row.template:
            raise HTTPException(409, 'Выбор агента изменился. Подготовьте задание заново.')
        files = [_document(service, row.file_id)] if row.file_id else []
        return JSONResponse(dict(source=row.source, agent=row.agent, model=model, message=row.message,
                                 files=files, context=row.context, developer_template=template), headers=NO_STORE)

    return store
