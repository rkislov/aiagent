"""One approval per administrator mutation, including writes outside the auth database."""
import hmac
from contextlib import closing

from anyio import from_thread
from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import Field, SecretStr

from superagent import passkeys
from superagent.gateway.models import StrictModel


PURPOSE = 'admin_mutation'
APPROVED = 'admin_mutation_approved'
HEADER = 'X-Aiagent-Admin-Ticket'
LABELS = {
    '/api/admin/identity/{kind}': 'Изменение корпоративного входа',
    '/api/admin/identity/{kind}/test': 'Проверка корпоративного подключения',
    '/api/model-center/ner/vault/remove': 'Удаление личного набора разметки',
    '/api/model-center/ner': 'Включение модели обезличивания для всех пользователей',
    '/api/model-center/ner/restore': 'Восстановление модели обезличивания',
    '/api/users': 'Создание пользователя',
    '/api/users/{user_id}/models': 'Доступ пользователя к моделям',
    '/api/users/{user_id}/budget': 'Лимиты пользователя',
    '/api/user-groups': 'Создание группы доступа',
    '/api/user-groups/{group_id}': 'Изменение группы доступа',
    '/api/model-center/policy': 'Изменение политики моделей',
    '/api/model-center/reset': 'Возобновление работы модели',
    '/api/model-center/test': 'Проверка модели',
    '/api/notifications/smtp': 'Изменение настроек почты платформы',
    '/api/notifications/smtp/test': 'Отправка тестового письма',
    '/api/shared-agents': 'Публикация общего агента',
    '/api/shared-agents/{id_}/audience': 'Изменение доступа к агенту',
    '/api/shared-agents/{id_}': 'Снятие агента с публикации',
    '/api/settings': 'Изменение настроек моделей',
    '/api/providers/models/save': 'Сохранение ключа и списка моделей',
}


class AdminProof(StrictModel):
    binding: str = Field(pattern=r'^[a-f0-9]{64}$')
    credential: dict | None = None
    password: SecretStr | None = None
    code: SecretStr | None = None


class NeedsConfirmation(Exception):
    def __init__(self, response):
        self.response = response


def register_admin_confirmation(app, auth, hosts):
    @app.exception_handler(NeedsConfirmation)
    async def challenge_response(request, error):
        return error.response

    def require_role(request):
        if not auth or not getattr(request.state, 'user', {}).get('admin'):
            raise PermissionError('Только администратор')

    def require_admin(request):
        require_role(request)
        if request.method in ('GET', 'HEAD', 'OPTIONS'):
            return
        actor = request.state.user['id']
        ticket = request.headers.get(HEADER)
        with closing(auth.connect()) as db:
            registered = db.execute('SELECT rp_id FROM passkeys WHERE user=?', (actor,)).fetchall()
        # Previously session-only operations stay available to admins without keys.
        if not registered and not ticket and not request.url.path.startswith('/api/admin/identity/'):
            return

        session = request.cookies['session']
        origin = str(request.base_url).rstrip('/')
        # FastAPI has already read the JSON. Use the exact bytes (including secrets),
        # not a redacted Pydantic dump. Only the binding goes into the auth database.
        body = from_thread.run(request.body)
        data = b'\0'.join([PURPOSE.encode(), request.method.encode(), request.url.path.encode(),
                           request.scope['query_string'], body])
        binding = hmac.digest(session.encode(), data, 'sha256').hex()
        if ticket:
            try:
                _, saved = passkeys.take_challenge(auth, ticket, APPROVED, origin, actor, session)
            except ValueError:
                raise PermissionError('Подтверждение истекло. Повторите действие.') from None
            if not hmac.compare_digest(binding, saved):
                raise PermissionError('Параметры изменились. Подтвердите действие заново.')
            with closing(auth.connect()) as db:
                auth.require_session(db, actor, auth.digest(session))
                auth.groups.require_admin(db, actor)
            return

        options = token = None
        try:
            rp_id, rp_origin = passkeys.relying_party(request, hosts)
        except ValueError:
            rp_id = None  # The password and second factor remain available.
        if rp_id and (rp_id,) in registered:
            token, options = passkeys.start_verified_action(
                auth, actor, session, rp_id, rp_origin, request.cookies.get(passkeys.COOKIE, ''), PURPOSE, binding)
        label = LABELS.get(request.scope['route'].path, 'Действие администратора')
        response = JSONResponse({
            'detail': 'Подтвердите действие администратора.',
            'confirmation': {'username': request.state.user['username'], 'label': label,
                             'binding': binding, 'options': options},
        }, status_code=428, headers={'Cache-Control': 'no-store', 'X-Aiagent-Confirm': 'admin'})
        if token:
            response.set_cookie(passkeys.COOKIE, token, max_age=passkeys.CEREMONY_TTL, path='/api',
                                httponly=True, samesite='strict', secure=request.url.scheme == 'https')
        raise NeedsConfirmation(response)

    @app.post('/api/admin/confirm')
    def confirm(request: Request, proof: AdminProof):
        require_role(request)
        actor = request.state.user['id']
        session = request.cookies['session']
        origin = str(request.base_url).rstrip('/')
        if proof.credential is not None and proof.password is None and proof.code is None:
            rp_id, rp_origin = passkeys.relying_party(request, hosts)
            verified = passkeys.verified_action(
                auth, actor, session, rp_id, rp_origin, request.cookies.get(passkeys.COOKIE, ''),
                proof.credential, PURPOSE, proof.binding)
        elif proof.credential is None and proof.password and proof.code:
            verified = auth.verified_action(
                actor, session, proof.password.get_secret_value(), proof.code.get_secret_value())
        else:
            raise ValueError('Используйте ключ доступа или пароль и 2FA.')
        # Other stores use independent transactions. Exchange the verified proof for
        # a single-use ticket, scoped to this session, origin and exact request.
        with verified as db:
            auth.groups.require_admin(db, actor)
            ticket = passkeys.store_challenge(auth, db, APPROVED, origin, b'', request.cookies.get(passkeys.COOKIE, ''),
                                              actor, session, proof.binding)
        response = JSONResponse({'ticket': ticket}, headers={'Cache-Control': 'no-store'})
        response.delete_cookie(passkeys.COOKIE, path='/api')
        return response

    return require_role, require_admin
