"""Server discovery and connection checks for the mail and calendar wizard."""

import re
import socket
import ssl
from ipaddress import ip_address
from urllib.parse import urlsplit

from caldav.lib.error import AuthorizationError
from dns import resolver
from dns.exception import DNSException
from pydantic import ValidationError

from superagent.integrations.pim import PimConnectionError, allowed_calendars, caldav_client, imap_session, open_imap_folder


def _domain(value):
    if not isinstance(value, str) or len(value) > 254:
        raise ValueError('Укажите корректный домен')
    try:
        domain = value.strip().rstrip('.').encode('idna').decode('ascii').lower()
    except UnicodeError:
        raise ValueError('Укажите корректный домен') from None
    if not domain or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                             for label in domain.split('.')):
        raise ValueError('Укажите корректный домен')
    return domain


def _dns_records(name, record_type):
    try:
        return list(resolver.resolve(name, record_type, lifetime=2.0, search=False))
    except DNSException:
        return []


def discover_server(source, domain):
    domain = _domain(domain)
    if '.' not in domain:
        return {}
    services = ('_imaps', '_imap') if source == 'imap' else ('_caldavs',)
    for service in services:
        name = f'{service}._tcp.{domain}.'
        records = sorted(_dns_records(name, 'SRV'), key=lambda item: (item.priority, -item.weight))
        if not records:
            continue
        record = records[0]
        if not record.port or record.target.to_text() == '.':
            continue
        host = _domain(record.target.to_text(omit_final_dot=True))
        if source == 'imap':
            return {'host': host, 'port': record.port, 'security': 'tls' if service == '_imaps' else 'starttls'}
        path = ''
        for item in _dns_records(name, 'TXT'):
            for entry in item.strings:
                if re.fullmatch(rb'path=/(?!/)[\x21-\x7e]*', entry) and not any(ch in entry for ch in (b'?', b'#', b'\\')):
                    path = entry[5:].decode('ascii')
                    break
            if path:
                break
        authority = host if record.port == 443 else f'{host}:{record.port}'
        return {'url': f'https://{authority}{path}'}
    return {}


def setup_candidate(source, draft, previous):
    fields = ('host', 'port', 'security') if source == 'imap' else ('url',)
    values = {key: draft[key] for key in (*fields, 'username', 'password') if key in draft}
    for field in ('username', 'password'):
        value = values.get(field)
        if not isinstance(value, str) or not value.strip() or any(ch in value for ch in '\r\n\x00'):
            raise ValueError('Укажите логин и пароль приложения')
    values['username'] = values['username'].strip()
    if source == 'imap':
        host = values.get('host')
        if not isinstance(host, str) or not host.strip():
            raise ValueError('Укажите имя или IP-адрес IMAP-сервера')
        try:
            values['host'] = str(ip_address(host.strip()))
        except ValueError:
            values['host'] = _domain(host)
    else:
        url = values.get('url')
        if not isinstance(url, str) or any(ch.isspace() for ch in url) or '\\' in url:
            raise ValueError('Укажите HTTPS-адрес CalDAV')
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            raise ValueError('Проверьте HTTPS-адрес и порт CalDAV') from None
        if parsed.scheme != 'https' or not parsed.hostname or parsed.query or port == 0:
            raise ValueError('Укажите HTTPS-адрес CalDAV без параметров запроса')
    data = type(previous)().model_dump()
    try:
        candidate = type(previous).model_validate({**data, **values, 'enabled': True, 'password_env': None})
    except ValidationError:
        raise ValueError('Проверьте адрес сервера, логин и настройки шифрования') from None
    if all(getattr(candidate, key) == getattr(previous, key) for key in (*fields, 'username')):
        setting = 'folders' if source == 'imap' else 'calendars'
        saved = getattr(previous, setting)
        if saved:
            setattr(candidate, setting, saved.copy())
    return candidate


def verify_connection(source, candidate):
    try:
        if source == 'imap':
            with imap_session(candidate) as mailbox:
                open_imap_folder(mailbox, candidate.folders[0])
            return {}
        with caldav_client(candidate) as client:
            count = sum(1 for _ in allowed_calendars(client, candidate.calendars))
        if candidate.calendars and count == 0:
            raise PimConnectionError('Разрешённые календари не найдены. Проверьте их названия в настройках.')
        return {'calendar_count': count}
    except AuthorizationError:
        raise ValueError('CalDAV отклонил вход. Проверьте логин и пароль приложения.') from None
    except ssl.SSLCertVerificationError:
        raise ValueError('Не удалось проверить сертификат TLS. Проверьте имя и сертификат сервера.') from None
    except TimeoutError:
        raise ValueError('Сервер не ответил вовремя. Проверьте адрес и порт.') from None
    except socket.gaierror:
        raise ValueError('Не удалось найти сервер. Проверьте его имя.') from None
    except PimConnectionError:
        raise
    except Exception:
        raise ValueError('Не удалось подключиться. Проверьте адрес, порт и доступность сервера.') from None
