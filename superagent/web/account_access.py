"""Cookie-authenticated settings and WebAuthn login routes."""

import hmac
from contextlib import closing
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr

from superagent import client_tokens, passkeys
from superagent.gateway.models import StrictModel


TOKEN_ISSUE = 'client_token_issue'
PASSWORD_RESET = 'admin_password_reset'
USER_ACTION = 'admin_user_action'
HISTORY_ACCESS = 'private_history'


class Proof(StrictModel):
    label: str = Field(min_length=1, max_length=80)
    password: SecretStr
    code: SecretStr


class TokenDetails(StrictModel):
    label: str = Field(min_length=1, max_length=80)
    can_run: bool = False
    word: bool = False
    vscode: bool = False
    outlook: bool = False
    days: int = Field(default=30, ge=1, le=365)


class CredentialResponse(StrictModel):
    credential: dict


class HistoryAction(StrictModel):
    action: Literal['enable', 'unlock']


class HistoryProof(HistoryAction):
    credential: dict


class TokenPasswordRequest(TokenDetails):
    username: str | None = None
    password: SecretStr
    code: SecretStr


class TokenPasskeyRequest(CredentialResponse):
    draft: TokenDetails


class ResetDetails(StrictModel):
    username: str = Field(pattern=r'^[a-z][a-z0-9_]{2,40}$')
    new_password: SecretStr = Field(min_length=12, max_length=256)

    def binding(self, session, target_id):
        # Never persist a plaintext password or a fast, unkeyed hash of one in the challenge.
        contents = '\0'.join((PASSWORD_RESET, target_id, self.username, self.new_password.get_secret_value()))
        return hmac.digest(session.encode(), contents.encode(), 'sha256').hex()


class ResetPasskeyRequest(CredentialResponse):
    draft: ResetDetails


class UserAction(StrictModel):
    username: str = Field(min_length=1, max_length=256)
    action: Literal['block', 'unblock', 'promote', 'demote', 'reset_2fa', 'revoke_sessions']

    def binding(self, session, target_id):
        contents = '\0'.join((USER_ACTION, self.action, target_id, self.username))
        return hmac.digest(session.encode(), contents.encode(), 'sha256').hex()


class UserActionRequest(CredentialResponse):
    draft: UserAction


def access_routes(auth, allowed_hosts, revoke_streams):
    router = APIRouter()

    def browser_session(request):
        return request.cookies.get('session', '')

    def challenge_cookie(request):
        return request.cookies.get(passkeys.COOKIE, '')

    def options_response(request, token, options):
        response = JSONResponse(options)
        response.set_cookie(passkeys.COOKIE, token, max_age=passkeys.CEREMONY_TTL, path='/api', httponly=True,
                            samesite='strict', secure=request.url.scheme=='https')
        return response

    @router.post('/api/users/manage/passkey/options')
    def manage_options(draft: UserAction, request: Request):
        actor = request.state.user['id']
        session = browser_session(request)
        with closing(auth.connect()) as db:
            target = auth.user_action_target(db, actor, draft.username, draft.action)
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token, options = passkeys.start_verified_action(
            auth, actor, session, rp_id, origin, challenge_cookie(request),
            USER_ACTION, draft.binding(session, target))
        return options_response(request, token, options)

    @router.post('/api/users/manage/passkey/verify')
    def manage_verify(proof: UserActionRequest, request: Request):
        actor = request.state.user['id']
        session = browser_session(request)
        draft = proof.draft
        with closing(auth.connect()) as db:
            target = auth.user_action_target(db, actor, draft.username, draft.action)
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        with passkeys.verified_action(auth, actor, session, rp_id, origin, challenge_cookie(request),
                                      proof.credential, USER_ACTION, draft.binding(session, target)) as db:
            uid = auth.apply_user_action(db, actor, draft.username, draft.action)
            if uid != target:
                raise PermissionError('Учётная запись изменилась. Выберите пользователя заново.')
        revoke_streams(uid)
        response = JSONResponse({'ok': True})
        response.delete_cookie(passkeys.COOKIE, path='/api')
        return response

    @router.post('/api/users/reset-password/passkey/options')
    def reset_options(draft: ResetDetails, request: Request):
        actor = request.state.user['id']
        session = browser_session(request)
        with closing(auth.connect()) as db:
            target = auth.password_reset_target(db, actor, draft.username)
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token, options = passkeys.start_verified_action(
            auth, actor, session, rp_id, origin, challenge_cookie(request),
            PASSWORD_RESET, draft.binding(session, target))
        return options_response(request, token, options)

    @router.post('/api/users/reset-password/passkey/verify')
    def reset_verify(proof: ResetPasskeyRequest, request: Request):
        actor = request.state.user['id']
        session = browser_session(request)
        draft = proof.draft
        with closing(auth.connect()) as db:
            target = auth.password_reset_target(db, actor, draft.username)
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        with passkeys.verified_action(auth, actor, session, rp_id, origin, challenge_cookie(request),
                                      proof.credential, PASSWORD_RESET, draft.binding(session, target)) as db:
            uid = auth.apply_admin_password_reset(db, actor, draft.username, draft.new_password.get_secret_value())
            if uid != target:
                raise PermissionError('Учётная запись изменилась. Выберите пользователя заново.')
        revoke_streams(uid)
        response = JSONResponse({'ok': True})
        response.delete_cookie(passkeys.COOKIE, path='/api')
        return response

    @router.get('/api/passkeys')
    def list_passkeys(request: Request):
        rp_id, _ = passkeys.relying_party(request, allowed_hosts)
        return passkeys.list_keys(auth, request.state.user['id'], rp_id)

    @router.post('/api/passkeys/options')
    def register_options(draft: Proof, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token, options = passkeys.start_registration(auth, request.state.user, browser_session(request),
            draft.password.get_secret_value(), draft.code.get_secret_value(), draft.label.strip() or 'Ключ доступа',
            rp_id, origin, challenge_cookie(request))
        return options_response(request, token, options)

    @router.post('/api/passkeys/verify')
    def register_verify(draft: CredentialResponse, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        passkeys.finish_registration(auth, request.state.user['id'], browser_session(request), rp_id, origin,
                                     challenge_cookie(request), draft.credential)
        response = JSONResponse({'ok': True})
        response.delete_cookie(passkeys.COOKIE, path='/api')
        return response

    @router.delete('/api/passkeys/{key_id}')
    def remove_passkey(key_id: str, request: Request):
        if len(key_id) > 2048:
            raise HTTPException(404, 'Ключ доступа не найден')
        rp_id, _ = passkeys.relying_party(request, allowed_hosts)
        passkeys.remove_key(auth, request.state.user['id'], rp_id, key_id, browser_session(request))
        return {'ok': True}

    @router.post('/api/passkeys/history/options')
    def history_options(draft: HistoryAction, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token, options = passkeys.start_verified_action(
            auth, request.state.user['id'], browser_session(request), rp_id, origin,
            challenge_cookie(request), HISTORY_ACCESS, draft.action)
        response = options_response(request, token, options)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @router.post('/api/passkeys/history/verify')
    def history_verify(proof: HistoryProof, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        uid = request.state.user['id']
        with passkeys.verified_action(auth, uid, browser_session(request), rp_id, origin,
                                      challenge_cookie(request), proof.credential, HISTORY_ACCESS, proof.action):
            response = JSONResponse({'user': uid}, headers={'Cache-Control': 'no-store'})
        response.delete_cookie(passkeys.COOKIE, path='/api')
        return response

    @router.post('/api/passkeys/unlock/options')
    def unlock_options(request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token, options = passkeys.start_verified_action(auth, request.state.user['id'], browser_session(request),
            rp_id, origin, challenge_cookie(request), 'mobile_unlock', 'unlock')
        return options_response(request, token, options)

    @router.post('/api/passkeys/unlock/verify')
    def unlock_verify(draft: CredentialResponse, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        uid = request.state.user['id']
        with passkeys.verified_action(auth, uid, browser_session(request), rp_id, origin,
                                      challenge_cookie(request), draft.credential, 'mobile_unlock', 'unlock'):
            response = JSONResponse({'user':uid})
        response.delete_cookie(passkeys.COOKIE, path='/api')
        return response

    @router.post('/api/auth/passkey/options')
    def login_options(request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token, options = passkeys.start_authentication(auth, rp_id, origin, challenge_cookie(request))
        return options_response(request, token, options)

    @router.post('/api/auth/passkey/verify')
    def login_verify(draft: CredentialResponse, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token = passkeys.finish_authentication(auth, rp_id, origin, challenge_cookie(request), draft.credential)
        response = JSONResponse({'ok': True})
        response.delete_cookie(passkeys.COOKIE, path='/api')
        response.set_cookie('session', token, httponly=True, samesite='strict', secure=request.url.scheme=='https', max_age=43200)
        return response

    @router.get('/api/access-tokens')
    def tokens(request: Request):
        return client_tokens.list_tokens(auth, request.state.user['id'])

    @router.post('/api/access-tokens')
    def create_token(draft: TokenPasswordRequest, request: Request):
        user = request.state.user
        if draft.username is not None and draft.username != user['username']:
            raise PermissionError('Введите логин текущей учётной записи')
        with auth.verified_action(user['id'], browser_session(request),
                                  draft.password.get_secret_value(), draft.code.get_secret_value()) as db:
            return client_tokens.issue_token(auth, db, user['id'], draft.label.strip() or 'Клиент',
                                             draft.can_run, draft.days, word=draft.word, vscode=draft.vscode,
                                             outlook=draft.outlook)

    @router.post('/api/access-tokens/passkey/options')
    def token_options(draft: TokenDetails, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        token, options = passkeys.start_verified_action(auth, request.state.user['id'], browser_session(request),
            rp_id, origin, challenge_cookie(request), TOKEN_ISSUE, auth.digest(draft.model_dump_json()))
        return options_response(request, token, options)

    @router.post('/api/access-tokens/passkey/verify')
    def token_verify(proof: TokenPasskeyRequest, request: Request):
        rp_id, origin = passkeys.relying_party(request, allowed_hosts)
        uid = request.state.user['id']
        draft = proof.draft
        with passkeys.verified_action(auth, uid, browser_session(request), rp_id, origin, challenge_cookie(request),
                                     proof.credential, TOKEN_ISSUE, auth.digest(draft.model_dump_json())) as db:
            created = client_tokens.issue_token(auth, db, uid, draft.label.strip() or 'Клиент',
                                                draft.can_run, draft.days, word=draft.word, vscode=draft.vscode,
                                                outlook=draft.outlook)
        response = JSONResponse(created)
        response.delete_cookie(passkeys.COOKIE, path='/api')
        return response

    @router.delete('/api/access-tokens/{token_id}')
    def remove_token(token_id: str, request: Request):
        client_tokens.revoke_token(auth, request.state.user['id'], token_id)
        return {'ok': True}

    return router
