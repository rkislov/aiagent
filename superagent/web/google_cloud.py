import base64
from hashlib import sha256
import secrets
import time
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from fastapi.responses import RedirectResponse
import httpx
from pydantic import Field

from superagent.gateway.models import StrictModel
from superagent.integrations.cloud_sources import GOOGLE_TOKEN_URL
from superagent.settings import public, unpack, update


GOOGLE_SCOPES = {
    'google_calendar': 'https://www.googleapis.com/auth/calendar.readonly',
    'google_drive': 'https://www.googleapis.com/auth/drive.readonly',
}


class OAuthReturn(StrictModel):
    state: str = Field(pattern=r'^[A-Za-z0-9_-]{30,100}$')
    code: str = Field(min_length=1, max_length=2048)


def register_google_cloud(app, service, lock):
    pending = {}

    @app.get('/google-workspace/callback')
    def google_callback(state: str = '', code: str = '', error: str = ''):
        nonce = state[:100]
        # The browser completes the exchange on the same origin with its strict session cookie.
        fragment = urlencode({'state': nonce, 'code': code[:2048], 'error': error[:100]})
        return RedirectResponse('/?cloud=google#' + fragment, status_code=303,
                                headers={'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'})

    @app.post('/api/cloud-services/google/{source}/authorize')
    def google_authorize(source: str, request: Request):
        if source not in GOOGLE_SCOPES:
            raise HTTPException(404, 'Сервис Google не найден')
        config = getattr(service.config.connections, source)
        if not config.client_id or not config.client_secret:
            raise ValueError('Сохраните Client ID и Client Secret приложения Google')
        redirect_uri = str(request.url_for('google_callback'))
        if not redirect_uri.startswith('https://') and request.url.hostname not in ('localhost', '127.0.0.1'):
            raise ValueError('Для Google OAuth требуется HTTPS')
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip('=')
        with lock:
            for key, entry in tuple(pending.items()):
                if entry[0] <= time.monotonic() or entry[1:3] == (service.root, source):
                    pending.pop(key)
            pending[state] = (time.monotonic() + 600, service.root, source, config, redirect_uri, verifier)
        query = urlencode({
            'client_id': config.client_id, 'response_type': 'code', 'redirect_uri': redirect_uri,
            'scope': GOOGLE_SCOPES[source], 'access_type': 'offline', 'prompt': 'consent',
            'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256',
        })
        return {'url': 'https://accounts.google.com/o/oauth2/v2/auth?' + query}

    @app.post('/api/cloud-services/google/complete')
    def complete_google(draft: OAuthReturn):
        with lock:
            entry = pending.get(draft.state)
            if not entry or entry[0] <= time.monotonic() or entry[1] != service.root:
                raise ValueError('Запрос Google истёк. Запустите подключение заново.')
            pending.pop(draft.state)
        _, _, source, previous, redirect_uri, verifier = entry
        try:
            with httpx.Client(timeout=20, trust_env=False) as client:
                response = client.post(GOOGLE_TOKEN_URL, data={
                    'grant_type': 'authorization_code', 'code': draft.code, 'client_id': previous.client_id,
                    'client_secret': previous.client_secret.get_secret_value(), 'redirect_uri': redirect_uri,
                    'code_verifier': verifier,
                })
                response.raise_for_status()
                grant = response.json()
        except (httpx.HTTPError, ValueError):
            raise ValueError('Google не завершил подключение. Проверьте настройки OAuth-приложения.') from None
        token = grant.get('refresh_token')
        granted_scopes = grant.get('scope', '')
        if not token or GOOGLE_SCOPES[source] not in granted_scopes.split():
            raise ValueError('Google не выдал постоянный доступ к выбранному сервису')
        with lock:
            if getattr(service.config.connections, source) != previous:
                raise HTTPException(409, 'Настройки Google изменились. Подключите аккаунт заново.')
            services = public(service.config)['connections']
            services[source].update(unpack(previous.model_dump()), enabled=True, refresh_token=token)
            result = update(service, {'connections': services})
        return {'source': source, 'settings': result['connections'][source]}
