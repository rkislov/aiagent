"""One SMTP relay for the platform, with private verified subscriptions."""

import json
import logging
import queue
import re
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from email.headerregistry import Address
from email.errors import HeaderParseError
from email.utils import formatdate, make_msgid
from typing import Literal

from pydantic import Field, SecretStr, field_validator

from .gateway.models import StrictModel
from .gateway.registry import atomic_write


def mailbox(value):
    value = value.strip()
    if not value.isascii() or not re.fullmatch(r'[^\s,<>;:]+@[^\s,<>;:@]+\.[^\s,<>;:@]+', value):
        raise ValueError('Укажите один адрес электронной почты')
    try:
        Address(addr_spec=value)
    except (ValueError, HeaderParseError):
        raise ValueError('Укажите корректный адрес электронной почты') from None
    return value


class SmtpConfig(StrictModel):
    enabled: bool = False
    host: str = Field(default='', max_length=253)
    port: int = Field(default=465, ge=1, le=65535)
    security: Literal['tls', 'starttls'] = 'tls'
    username: str = Field(default='', max_length=254)
    password: SecretStr = SecretStr('')
    sender: str = Field(default='', max_length=254)

    @field_validator('host')
    @classmethod
    def valid_host(cls, value):
        value = value.strip()
        if value and not re.fullmatch(r'[a-zA-Z0-9.:-]+', value):
            raise ValueError('Укажите имя SMTP-сервера без протокола и пути')
        return value

    @field_validator('sender')
    @classmethod
    def valid_sender(cls, value):
        return mailbox(value) if value.strip() else ''

    def public(self):
        return {**self.model_dump(exclude={'password'}), 'password_present': bool(self.password)}


def read_json(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}


def preference_path(root):
    return root / 'data/email_notifications.json'


def send_mail(config, recipient, subject, body):
    if not config.host or not config.sender or (config.username and not config.password):
        raise ValueError('Укажите SMTP-сервер, адрес отправителя и пароль при использовании логина')
    message = EmailMessage()
    message['From'] = Address(display_name='aiagent', addr_spec=config.sender)
    message['To'] = recipient
    message['Subject'] = subject
    message['Date'] = formatdate(usegmt=True)
    message['Message-ID'] = make_msgid(domain=config.sender.rsplit('@', 1)[1])
    message.set_content(body)
    context = ssl.create_default_context()
    try:
        if config.security == 'tls':
            client = smtplib.SMTP_SSL(config.host, config.port, timeout=10, context=context)
        else:
            client = smtplib.SMTP(config.host, config.port, timeout=10)
        with client:
            if config.security == 'starttls':
                client.starttls(context=context)
            if config.username:
                client.login(config.username, config.password.get_secret_value())
            client.send_message(message)
    except smtplib.SMTPAuthenticationError:
        raise ValueError('SMTP отклонил вход. Проверьте логин и пароль приложения.') from None
    except ssl.SSLCertVerificationError:
        raise ValueError('Не удалось проверить TLS-сертификат SMTP-сервера.') from None
    except smtplib.SMTPRecipientsRefused:
        raise ValueError('SMTP-сервер отклонил адрес получателя.') from None
    except (OSError, smtplib.SMTPException):
        raise ValueError('Не удалось отправить письмо. Проверьте SMTP-сервер, порт и режим шифрования.') from None


class Mailer:
    messages = {
        'approvals': ('Требуется подтверждение', 'Агент ожидает вашего решения. Откройте aiagent и проверьте панель подтверждений.'),
        'schedules': ('Завершилось задание по расписанию', 'Откройте раздел «Расписание» в aiagent, чтобы посмотреть состояние и результат запуска.'),
    }

    def __init__(self, root):
        self.path = root / 'data/platform_smtp.json'
        self.queue = queue.Queue(maxsize=64)
        self.stop = threading.Event()
        self.thread = None
        self.recent_approvals = {}

    def config(self):
        return SmtpConfig.model_validate(read_json(self.path))

    def save(self, config):
        data = {**config.model_dump(exclude={'password'}), 'password': config.password.get_secret_value()}
        atomic_write(self.path, json.dumps(data, ensure_ascii=False))

    def start(self):
        self.stop.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name='aiagent-notifications')
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=1)

    def enqueue(self, root, kind):
        if not preference_path(root).exists():
            return
        try:
            self.queue.put_nowait((root, kind))
        except queue.Full:
            logging.getLogger(__name__).warning('Email notification queue is full')

    def _run(self):
        while not self.stop.is_set():
            try:
                root, kind = self.queue.get(timeout=.25)
            except queue.Empty:
                continue
            try:
                prefs = read_json(preference_path(root))
                if not prefs.get('address') or not prefs.get(kind):
                    continue
                config = self.config()
                if not config.enabled:
                    continue
                now = time.monotonic()
                if kind == 'approvals':
                    self.recent_approvals = {key: expiry for key, expiry in self.recent_approvals.items() if expiry > now}
                    if root in self.recent_approvals:
                        continue
                    self.recent_approvals[root] = now + 90
                subject, body = self.messages[kind]
                send_mail(config, prefs['address'], 'aiagent · ' + subject, body)
            except Exception:
                logging.getLogger(__name__).warning('Email notification delivery failed (%s)', kind)
