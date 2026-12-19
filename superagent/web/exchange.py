"""Exchange connection setup and per-resource checks."""

import base64
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import secrets
import time
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
import httpx
from pydantic import Field

from superagent.gateway.models import StrictModel
from superagent.integrations.exchange import (
    ExchangeConnectionError, exchange_session, has_permissions, microsoft_endpoint, microsoft_grant, microsoft_scope,
)
from superagent.settings import public, unpack, update


class MicrosoftReturn(StrictModel):
    state: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')
    code: str = Field(min_length=1, max_length=4096)


def _checks(config, root):
    now = datetime.now(timezone.utc)
    probes = {
        'inbox': {'unread': False, 'limit': 1},
        'calendar': {'start': now.isoformat(), 'end': (now + timedelta(days=7)).isoformat(), 'calendar': '', 'limit': 1},
        'contacts': {'limit': 1, 'offset': 0},
    }
    result = {}
    mode = None
    try:
        with exchange_session(config, root) as read:
            mode = getattr(read, 'auth_mode', None)
            for name, payload in probes.items():
                try:
                    read(name, payload)
                    result[name] = {'ok': True}
                except ExchangeConnectionError:
                    raise
                except ValueError as exc:
                    result[name] = {'ok': False, 'error': str(exc)}
                except httpx.RequestError:
                    result[name] = {'ok': False, 'error': 'Нет ответа от Microsoft Graph. Проверьте доступ сервера aiagent к Microsoft.'}
    except (ValueError, httpx.RequestError) as exc:
        error = str(exc) if isinstance(exc, ValueError) else 'Не удалось подключиться к Microsoft. Проверьте доступ сервера aiagent к Microsoft.'
        for name in probes:
            result.setdefault(name, {'ok': False, 'error': error})
    report = {'checks': result, 'ok': all(row['ok'] for row in result.values())}
    if mode:
        report['auth_mode'] = mode
    return report


def check_access(service, source):
    config = getattr(service.config.connections, source)
    if not config.enabled:
        raise ValueError('Включите подключение Exchange и сохраните настройки')
    started = time.monotonic()
    result = _checks(config, service.root)
    service.audit.record(agent='__test__', kind='skill', skill='exchange_check', status='ok' if result['ok'] else 'error',
                         output={'source': source, **result}, duration_ms=(time.monotonic()-started)*1000)
    return result


def register_exchange(app, service, lock, tests_lock):
    pending = {}

    @app.get('/exchange/callback')
    def exchange_callback():
        # Entra returns the code in the URL fragment. Browsers retain it on this redirect.
        return RedirectResponse('/?cloud=exchange', status_code=303, headers={'Cache-Control': 'no-store'})

    @app.post('/api/exchange/authorize')
    def authorize_exchange(request: Request):
        config = service.config.connections.exchange_online
        if not config.client_id or not config.client_secret:
            raise ValueError('Сохраните Client ID и Client Secret приложения Microsoft Entra')
        redirect_uri = str(request.url_for('exchange_callback'))
        if request.url.scheme != 'https' and request.url.hostname not in ('localhost', '127.0.0.1'):
            raise ValueError('Для входа Microsoft нужен HTTPS')
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip('=')
        # Bind the grant to the aiagent workspace and the browser session that started it.
        session = request.cookies.get('session')
        workspace = service.root
        expires = time.monotonic() + 600
        with lock:
            for key, entry in tuple(pending.items()):
                if entry[0] <= time.monotonic() or entry[1:3] == (workspace, session):
                    pending.pop(key)
            pending[state] = (expires, workspace, session, config, redirect_uri, verifier)
        return {'url': microsoft_endpoint(config, 'authorize') + '?' + urlencode({
            'client_id': config.client_id, 'response_type': 'code', 'response_mode': 'fragment',
            'redirect_uri': redirect_uri, 'scope': microsoft_scope(config.allow_writes), 'prompt': 'select_account',
            'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256',
        })}

    @app.post('/api/exchange/complete')
    def complete_exchange(draft: MicrosoftReturn, request: Request):
        with lock:
            entry = pending.get(draft.state)
            if not entry or entry[0] <= time.monotonic() or entry[1:3] != (service.root, request.cookies.get('session')):
                raise ValueError('Запрос Microsoft истёк. Запустите подключение заново.')
            pending.pop(draft.state)
        _, _, _, previous, redirect_uri, verifier = entry
        try:
            with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
                grant = microsoft_grant(client, previous, grant_type='authorization_code', code=draft.code,
                                        redirect_uri=redirect_uri, code_verifier=verifier)
        except httpx.RequestError:
            raise ValueError('Microsoft не ответил при входе. Повторите подключение.') from None
        token = grant.get('refresh_token')
        if not isinstance(token, str) or not token or not has_permissions(grant, previous.allow_writes):
            raise ValueError('Microsoft не выдал постоянный доступ. Проверьте Client Secret, адрес возврата и разрешения Microsoft Graph.')
        with lock:
            if service.config.connections.exchange_online != previous:
                raise HTTPException(409, 'Настройки Exchange изменились. Войдите в Microsoft заново.')
            sources = public(service.config)['connections']
            sources['exchange_online'].update(unpack(previous.model_dump()), enabled=True, refresh_token=token)
            return update(service, {'connections': sources})['connections']['exchange_online']

    @app.post('/api/exchange/{source}/check')
    def check_exchange(source: str):
        if source not in ('exchange_online', 'exchange_server'):
            raise HTTPException(404, 'Подключение Exchange не найдено')
        if not tests_lock.acquire(blocking=False):
            raise HTTPException(429, 'Сейчас выполняются другие проверки. Повторите через несколько секунд.')
        try:
            return check_access(service, source)
        finally:
            tests_lock.release()
