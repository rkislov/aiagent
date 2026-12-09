import hashlib
import hmac
import json
import secrets
import time

from fastapi import Request
from pydantic import Field

from superagent.gateway.models import StrictModel
from superagent.gateway.registry import atomic_write
from superagent.notifications import SmtpConfig, mailbox, preference_path, read_json, send_mail


class Destination(StrictModel):
    address: str = Field(max_length=254)


class Verification(StrictModel):
    code: str = Field(pattern=r'^\d{6}$')


class Subscription(StrictModel):
    approvals: bool
    schedules: bool


def signature(salt, code):
    return hashlib.sha256((salt + code).encode()).hexdigest()


def register_notifications(app, service, mailer, require_admin, lock):
    def public_preferences(prefs):
        return {'address': prefs.get('address', ''), 'approvals': bool(prefs.get('approvals')), 'schedules': bool(prefs.get('schedules')),
                'pending': prefs.get('pending_address', '') if prefs.get('expires', 0) > time.time() else '',
                'available': mailer.config().enabled}

    @app.get('/api/notifications/smtp')
    def smtp_settings(request: Request):
        require_admin(request)
        return mailer.config().public()

    @app.put('/api/notifications/smtp')
    def save_smtp(draft: dict, request: Request):
        from pydantic import ValidationError
        require_admin(request)
        with lock:
            old = mailer.config()
            try:
                updated = SmtpConfig.model_validate(draft)
            except ValidationError:
                raise ValueError('Проверьте адрес SMTP-сервера, режим шифрования, порт и адрес отправителя') from None
            if not updated.password and (updated.host, updated.username) == (old.host, old.username):
                updated.password = old.password
            if updated.enabled and (not updated.host or not updated.sender or (updated.username and not updated.password)):
                raise ValueError('Укажите SMTP-сервер, адрес отправителя и пароль при использовании логина')
            mailer.save(updated)
            return updated.public()

    @app.post('/api/notifications/smtp/test')
    def test_smtp(request: Request):
        require_admin(request)
        config = mailer.config()
        send_mail(config, config.sender, 'Тестовое письмо aiagent', 'Сервер aiagent отправил тестовое уведомление через SMTP.')
        return {'recipient': config.sender}

    @app.get('/api/notifications')
    def notification_settings():
        return public_preferences(read_json(preference_path(service.root)))

    @app.post('/api/notifications/address')
    def verify_address(draft: Destination):
        address = mailbox(draft.address)
        config = mailer.config()
        if not config.enabled:
            raise ValueError('Администратор ещё не включил почтовые уведомления')
        path = preference_path(service.root)
        code = f'{secrets.randbelow(1_000_000):06d}'
        salt = secrets.token_hex(16)
        with lock:
            prefs = read_json(path)
            now = time.time()
            if now - prefs.get('sent_at', 0) < 60:
                raise ValueError('Повторная отправка возможна через минуту')
            prefs.update(pending_address=address, sent_at=now, expires=now + 900, salt=salt,
                         code_hash=signature(salt, code), attempts=0)
            atomic_write(path, json.dumps(prefs))
        send_mail(config, address, 'Код подтверждения почты aiagent', f'Код подтверждения: {code}\n\nОн действует 15 минут.')
        return public_preferences(prefs)

    @app.post('/api/notifications/address/verify')
    def confirm_address(draft: Verification):
        path = preference_path(service.root)
        with lock:
            prefs = read_json(path)
            if prefs.get('expires', 0) <= time.time() or prefs.get('attempts', 0) >= 5:
                raise ValueError('Запросите новый код подтверждения')
            match = hmac.compare_digest(prefs['code_hash'], signature(prefs['salt'], draft.code))
            if match:
                prefs['address'] = prefs.pop('pending_address')
                for key in ('salt', 'code_hash', 'expires', 'attempts'):
                    prefs.pop(key, None)
            else:
                prefs['attempts'] += 1
            atomic_write(path, json.dumps(prefs))
        if not match:
            raise ValueError('Неверный код подтверждения адреса')
        return public_preferences(prefs)

    @app.put('/api/notifications')
    def save_preferences(draft: Subscription):
        path = preference_path(service.root)
        with lock:
            prefs = read_json(path)
            if (draft.approvals or draft.schedules) and not prefs.get('address'):
                raise ValueError('Сначала подтвердите адрес электронной почты')
            prefs.update(draft.model_dump())
            atomic_write(path, json.dumps(prefs))
        return public_preferences(prefs)
