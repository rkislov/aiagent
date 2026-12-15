"""Authenticated, read-only sessions for mail and calendar sources."""

import imaplib
import ssl
from contextlib import contextmanager

import caldav

from .imap_folders import encode_mailbox, parse_folders


class PimConnectionError(ValueError):
    pass


@contextmanager
def imap_session(config):
    context = ssl.create_default_context()
    if config.security == 'tls':
        connection = imaplib.IMAP4_SSL(config.host, config.port, ssl_context=context, timeout=20)
    else:
        connection = imaplib.IMAP4(config.host, config.port, timeout=20)
    with connection as mailbox:
        if config.security == 'starttls':
            mailbox.starttls(ssl_context=context)
        try:
            mailbox.login(config.username, config.key())
        except imaplib.IMAP4.error:
            raise PimConnectionError('IMAP отклонил вход. Проверьте логин, пароль и разрешение доступа по IMAP.') from None
        yield mailbox


def open_imap_folder(mailbox, folder):
    folder = encode_mailbox(folder)
    quoted = '"' + folder.replace('\\', '\\\\').replace('"', '\\"') + '"'
    status, _ = mailbox.select(quoted, readonly=True)
    if status != 'OK':
        raise PimConnectionError('Не удалось открыть папку. Проверьте список разрешённых папок.')


def caldav_client(config):
    return caldav.DAVClient(url=config.url, username=config.username, password=config.key(),
                            timeout=20, ssl_verify_cert=True)


def allowed_calendars(client, names):
    for calendar in client.principal().calendars():
        if not names or str(calendar.name) in names or str(calendar.url) in names:
            yield calendar


def list_folders(config):
    if not config.enabled or not config.key():
        raise ValueError('Сначала сохраните и включите подключение к почте.')
    try:
        with imap_session(config) as mailbox:
            status, rows = mailbox.list('""', '*')
            if status != 'OK':
                raise PimConnectionError('Сервер IMAP отклонил запрос списка папок.')
            return parse_folders(rows)
    except PimConnectionError:
        raise
    except TimeoutError:
        raise ValueError('Сервер IMAP не ответил вовремя. Повторите загрузку папок.') from None
    except Exception:
        raise ValueError('Не удалось получить папки IMAP. Проверьте подключение к почте.') from None
