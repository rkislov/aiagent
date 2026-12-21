"""Authenticated administration and same-browser OIDC authorization code flow."""
import json
import re
import secrets

from fastapi import Request
from fastapi.responses import JSONResponse

from superagent import passkeys
from superagent.identity import CALLBACK

FLOW = 'aiagent_oidc'


def register_identity(app, auth, require_admin, hosts):
    identity = auth.identity

    @app.get('/api/admin/identity')
    def settings(request: Request):
        require_admin(request)
        return {**{k:v.public() for k,v in identity.settings.items()}, 'ldap_managed':identity.managed,
                'ldap_active':auth.directory is not None, 'callback':str(request.base_url).rstrip('/') + CALLBACK}

    @app.post('/api/admin/identity/{kind}/test')
    def check(kind: str, draft: dict, request: Request):
        require_admin(request)
        return identity.update(kind, draft, request.state.user['id'], test=True)

    @app.put('/api/admin/identity/{kind}')
    def save(kind: str, draft: dict, request: Request):
        require_admin(request)
        return identity.update(kind, draft, request.state.user['id'])

    @app.post('/api/auth/keycloak/start')
    def start(request: Request):
        _, origin = passkeys.relying_party(request, hosts)
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        with auth.lock, auth.connect() as db:
            provider = identity.keycloak
            if not provider or not db.execute("SELECT 1 FROM users WHERE admin=1 AND disabled=0").fetchone():
                raise ValueError('Вход через Keycloak недоступен')
            # Store only hashes of browser cookies. PKCE and nonce stay on this server.
            cookie = passkeys.store_challenge(auth, db, 'oidc', origin, state.encode(),
                request.cookies.get(FLOW,''), payload=json.dumps([nonce,verifier]))
            response = JSONResponse({'url':provider.authorize(origin,state,nonce,verifier)})
        response.set_cookie(FLOW,cookie,max_age=passkeys.CEREMONY_TTL,httponly=True,
                            secure=request.url.scheme=='https',samesite='lax',path='/api/auth/keycloak')
        return response

    @app.post('/api/auth/keycloak/finish')
    def finish(request: Request, draft: dict):
        _, origin = passkeys.relying_party(request, hosts)
        provider = identity.keycloak
        code, state = draft.get('code'), draft.get('state')
        if not provider or not isinstance(code,str) or not 1<=len(code)<=4096 or not isinstance(state,str):
            raise ValueError('Вход через Keycloak отменён или не завершён')
        try:
            expected, payload = passkeys.take_challenge(auth,request.cookies.get(FLOW,''),'oidc',origin)
        except ValueError:
            raise ValueError('Запрос Keycloak истёк. Начните вход заново.') from None
        if not secrets.compare_digest(expected,state.encode()):
            raise ValueError('Вход через Keycloak не подтверждён')
        claims = provider.exchange(origin,code,*json.loads(payload))
        subject = claims['sub']
        display = claims.get('preferred_username') or subject
        if not isinstance(display,str) or not re.fullmatch(r'[\w.@+-]{1,120}',display):
            display = auth.digest(subject)[:24]
        with auth.lock:
            if provider is not identity.keycloak:
                raise ValueError('Настройки изменились. Повторите вход.')
            row = auth.corporate_account('keycloak:'+display.lower(),provider.provider,subject.encode())
            response = JSONResponse(auth.login_challenge(row))
        response.delete_cookie(FLOW,path='/api/auth/keycloak')
        return response
