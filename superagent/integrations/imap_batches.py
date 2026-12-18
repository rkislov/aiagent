"""Read one IMAP search snapshot, newest UIDs first, without changing flags."""
import imaplib
import re
import ssl
from email import policy
from email.parser import BytesParser

from superagent.core.cancellation import RunCancelled
from .pim import open_imap_folder
from .web_read import Text

BATCH_SIZE = 20
_MAX_BYTES = 131_072
_MAX_CHARS = 12_000
_UID = re.compile(rb'\bUID\s+([0-9]{1,10})\b', re.I)
_SIZE = re.compile(rb'\bRFC822\.SIZE\s+([0-9]{1,20})\b', re.I)


def _check(stopped):
    if stopped is not None and stopped():
        raise RunCancelled()


def _snapshot(mailbox, query):
    status, rows = mailbox.uid('search', None, query or 'ALL')
    if status != 'OK':
        raise ValueError('IMAP отклонил критерии поиска')
    uids = set()
    for row in rows or ():
        if not row:
            continue
        if not isinstance(row, bytes):
            raise ValueError('Некорректный ответ IMAP на поиск писем')
        for token in row.split():
            uid = int(token) if len(token) <= 10 and token.isdigit() else 0
            if not 0 < uid <= 0xffffffff:
                raise ValueError('Сервер IMAP вернул некорректный идентификатор письма')
            uids.add(uid)
    return sorted(uids, reverse=True)


def _fetch(mailbox, requested):
    # The server may reorder results or omit UIDs that were expunged after SEARCH.
    ids = ','.join(map(str, requested)).encode('ascii')
    status, parts = mailbox.uid('fetch', ids, f'(UID RFC822.SIZE BODY.PEEK[]<0.{_MAX_BYTES}>)')
    found = {}
    if status != 'OK' or not parts:
        return found
    for index, part in enumerate(parts):
        if not isinstance(part, tuple) or len(part) != 2:
            continue
        meta, raw = part
        if not isinstance(meta, bytes) or not isinstance(raw, bytes) or not raw:
            continue
        # imaplib splits a FETCH response around its literal. UID and RFC822.SIZE
        # can occur after BODY[], in the next bytes item, as well as before it.
        if index + 1 < len(parts) and isinstance(parts[index + 1], bytes):
            meta += b' ' + parts[index + 1]
        match = _UID.search(meta)
        if match:
            uid = int(match[1])
        elif len(requested) == 1 and meta == ids:
            uid = requested[0]
        else:
            continue
        if uid not in requested or uid in found:
            continue
        size = _SIZE.search(meta)
        partial = int(size[1]) > len(raw) if size else len(raw) >= _MAX_BYTES
        found[uid] = (raw[:_MAX_BYTES], partial or len(raw) > _MAX_BYTES)
    return found


def _message(uid, raw, partial):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if not message.keys():
        raise ValueError('Повреждены заголовки письма')
    body = message.get_body(preferencelist=('plain', 'html'))
    text = ''
    if body is not None:
        if body.get_content_charset() is None:
            text = body.get_payload(decode=True).decode('utf-8', errors='replace')
        else:
            text = body.get_content()
        if body.get_content_type() == 'text/html':
            parser = Text()
            parser.feed(text)
            parser.close()
            text = '\n'.join(parser.parts)
    return {
        'uid': str(uid), 'subject': str(message.get('subject', ''))[:1024],
        'from': str(message.get('from', ''))[:1024], 'date': str(message.get('date', ''))[:200],
        'body': text[:_MAX_CHARS], 'shortened': partial or len(text) > _MAX_CHARS,
    }


def imap_batches(cfg, p, stopped=None):
    """Yield up to 20 messages with cumulative coverage. Only approved analyses may request limit=0."""
    # Use the same session factory as ordinary Hub reads and connection checks.
    from .hub import imap_session

    _check(stopped)
    if not cfg.enabled:
        raise ValueError('Подключение IMAP выключено.')
    if p['folder'] not in cfg.folders:
        raise ValueError('Нет доступа к этой папке IMAP. Выберите разрешённую папку в настройках подключения.')
    query, limit = p['query'], p['limit']
    if not isinstance(query, str) or any(c in query for c in '\r\n\x00') or len(query) > 512:
        raise ValueError('Некорректный запрос IMAP. Допустимо до 512 символов без переноса строки и нулевого байта.')
    if type(limit) is not int or limit < 0:
        raise ValueError('Недопустимый limit')
    searching = False
    try:
        with imap_session(cfg) as mailbox:
            _check(stopped)
            open_imap_folder(mailbox, p['folder'])
            _check(stopped)
            searching = True
            snapshot = _snapshot(mailbox, query)
            searching = False
            _check(stopped)
            total = len(snapshot)
            selected = min(total, limit) if limit else total
            failed = shortened = 0
            result = dict(messages=[], total=total, selected=selected, scanned=0, failed=0, shortened=0)
            for start in range(0, selected, BATCH_SIZE):
                _check(stopped)
                end = min(start + BATCH_SIZE, selected)
                requested = snapshot[start:end]
                found = _fetch(mailbox, requested)
                messages = []
                for uid in requested:
                    _check(stopped)
                    if uid not in found:
                        failed += 1
                        continue
                    try:
                        message = _message(uid, *found[uid])
                    except Exception:
                        # Keep a malformed MIME part or header local to this message.
                        failed += 1
                        continue
                    shortened += int(message['shortened'])
                    messages.append(message)
                del found  # Do not keep raw MIME literals while the model analyzes this batch.
                _check(stopped)
                result = dict(messages=messages, total=total, selected=selected, scanned=end,
                              failed=failed, shortened=shortened)
                if end < selected:
                    yield result
    except RunCancelled:
        raise
    except TimeoutError:
        _check(stopped)
        raise ValueError('Сервер IMAP не ответил вовремя. Повторите запрос.') from None
    except ssl.SSLCertVerificationError:
        raise ValueError('Не удалось проверить сертификат TLS. Проверьте имя сервера и цепочку сертификата.') from None
    except (imaplib.IMAP4.error, OSError, UnicodeError) as exc:
        _check(stopped)
        # An oversized SEARCH line can surface as an error during LOGOUT as well.
        # Keep imaplib's process-wide limit and never expose the raw response.
        if searching and isinstance(exc, imaplib.IMAP4.error):
            raise ValueError('Не удалось получить список писем IMAP. Сузьте период поиска и проверьте условия запроса.') from None
        raise ValueError('Не удалось прочитать почту. Проверьте подключение и критерии поиска IMAP.') from None
    # Release the session before the caller starts processing the final batch.
    _check(stopped)
    yield result
