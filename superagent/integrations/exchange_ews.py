"""EWS SOAP transport for the user's Exchange Server mailbox."""

from contextlib import contextmanager
from urllib.request import parse_http_list
from xml.etree.ElementTree import Element, ParseError, SubElement, tostring

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
import requests
from requests_ntlm import HttpNtlmAuth
from requests_ntlm.requests_ntlm import _get_certificate_hash
import urllib3

from .exchange import ExchangeConnectionError, RESPONSE_LIMIT, _http_error, calendar_window, exchange_id


SOAP = 'http://schemas.xmlsoap.org/soap/envelope/'
MSG = 'http://schemas.microsoft.com/exchange/services/2006/messages'
TYPES = 'http://schemas.microsoft.com/exchange/services/2006/types'
NS = {'m': MSG, 't': TYPES, 's': SOAP, 'e': 'http://schemas.microsoft.com/exchange/services/2006/errors'}

FIELDS = {
    'inbox': ('item:Subject', 'item:DateTimeReceived', 'message:From', 'message:IsRead'),
    'message': ('item:Subject', 'item:DateTimeReceived', 'item:Body', 'message:From', 'message:IsRead', 'message:ToRecipients'),
    'calendar': ('item:Subject', 'calendar:Start', 'calendar:End', 'calendar:Location', 'calendar:IsAllDayEvent', 'calendar:IsCancelled'),
    'contacts': ('contacts:DisplayName', 'contacts:EmailAddresses', 'contacts:PhoneNumbers', 'contacts:CompanyName'),
}


def _element(parent, ns, name, text=None, **attributes):
    child = SubElement(parent, f'{{{ns}}}{name}', attributes)
    child.text = text
    return child


def _folder(parent, default, external=''):
    if external:
        exchange_id(external)  # Validate the identifier before putting it into the XML request.
        _element(parent, TYPES, 'FolderId', Id=external)
    else:
        _element(parent, TYPES, 'DistinguishedFolderId', Id=default)


def _envelope():
    envelope = Element(f'{{{SOAP}}}Envelope')
    header = _element(envelope, SOAP, 'Header')
    _element(header, TYPES, 'RequestServerVersion', Version='Exchange2010_SP2')
    body = _element(envelope, SOAP, 'Body')
    return envelope, body


def _build(action, payload):
    if action not in FIELDS and action != 'calendars':
        raise ValueError('Неизвестная операция чтения Exchange')
    envelope, body = _envelope()
    operation = {'message': 'GetItem', 'calendars': 'FindFolder'}.get(action, 'FindItem')
    query = _element(body, MSG, operation)
    if action == 'calendars':
        query.set('Traversal', 'Deep')
        shape = _element(query, MSG, 'FolderShape')
        _element(shape, TYPES, 'BaseShape', 'Default')
        _element(query, MSG, 'IndexedPageFolderView', MaxEntriesReturned=str(payload['limit']), Offset='0', BasePoint='Beginning')
        restriction = _element(_element(query, MSG, 'Restriction'), TYPES, 'IsEqualTo')
        _element(restriction, TYPES, 'FieldURI', FieldURI='folder:FolderClass')
        _element(_element(restriction, TYPES, 'FieldURIOrConstant'), TYPES, 'Constant', Value='IPF.Appointment')
        _folder(_element(query, MSG, 'ParentFolderIds'), 'msgfolderroot')
        return operation, tostring(envelope, encoding='utf-8')
    shape = _element(query, MSG, 'ItemShape')
    _element(shape, TYPES, 'BaseShape', 'IdOnly')
    if action == 'message':
        _element(shape, TYPES, 'BodyType', 'Text')
    fields = _element(shape, TYPES, 'AdditionalProperties')
    for field in FIELDS[action]:
        _element(fields, TYPES, 'FieldURI', FieldURI=field)
    if action == 'message':
        exchange_id(payload['message_id'])
        _element(_element(query, MSG, 'ItemIds'), TYPES, 'ItemId', Id=payload['message_id'])
        return operation, tostring(envelope, encoding='utf-8')
    query.set('Traversal', 'Shallow')
    limit = str(payload['limit'])
    if action == 'calendar':
        start, end = calendar_window(payload)
        _element(query, MSG, 'CalendarView', StartDate=start, EndDate=end, MaxEntriesReturned=limit)
    else:
        _element(query, MSG, 'IndexedPageItemView', MaxEntriesReturned=limit,
                 Offset=str(payload.get('offset', 0)), BasePoint='Beginning')
    if action == 'inbox':
        if payload['unread']:
            restriction = _element(_element(query, MSG, 'Restriction'), TYPES, 'IsEqualTo')
            _element(restriction, TYPES, 'FieldURI', FieldURI='message:IsRead')
            _element(_element(restriction, TYPES, 'FieldURIOrConstant'), TYPES, 'Constant', Value='false')
        order = _element(_element(query, MSG, 'SortOrder'), TYPES, 'FieldOrder', Order='Descending')
        _element(order, TYPES, 'FieldURI', FieldURI='item:DateTimeReceived')
    _folder(_element(query, MSG, 'ParentFolderIds'), action, payload.get('calendar', ''))
    return operation, tostring(envelope, encoding='utf-8')


def _create_request(action, payload):
    envelope, body = _envelope()
    if action == 'create_draft':
        query = _element(body, MSG, 'CreateItem', MessageDisposition='SaveOnly')
        _folder(_element(query, MSG, 'SavedItemFolderId'), 'drafts')
        item = _element(_element(query, MSG, 'Items'), TYPES, 'Message')
        _element(item, TYPES, 'Subject', payload['subject'])
        _element(item, TYPES, 'Body', payload['body'], BodyType='Text')
        for field, tag in (('to', 'ToRecipients'), ('cc', 'CcRecipients')):
            if payload[field]:
                recipients = _element(item, TYPES, tag)
                for address in payload[field]:
                    _element(_element(recipients, TYPES, 'Mailbox'), TYPES, 'EmailAddress', address)
    elif action == 'create_event':
        start, end = calendar_window(payload)
        query = _element(body, MSG, 'CreateItem', SendMeetingInvitations='SendToNone')
        _folder(_element(query, MSG, 'SavedItemFolderId'), 'calendar', payload['calendar'])
        item = _element(_element(query, MSG, 'Items'), TYPES, 'CalendarItem')
        _element(item, TYPES, 'Subject', payload['subject'])
        _element(item, TYPES, 'Body', payload['body'], BodyType='Text')
        _element(item, TYPES, 'Start', start.removesuffix('+00:00') + 'Z')
        _element(item, TYPES, 'End', end.removesuffix('+00:00') + 'Z')
        if payload['location']:
            _element(item, TYPES, 'Location', payload['location'])
    else:
        raise ValueError('Неизвестная операция записи Exchange')
    return tostring(envelope, encoding='utf-8')


def _text(item, path):
    return item.findtext(path, default='', namespaces=NS)


def _mailbox(item, path):
    return {'emailAddress': {'name': _text(item, path + '/t:Name'), 'address': _text(item, path + '/t:EmailAddress')}}


def _identifier(item, name='ItemId'):
    node = item.find('t:' + name, NS)
    return node.get('Id', '') if node is not None else ''


def _row(action, item):
    if action == 'calendars':
        return {'id': _identifier(item, 'FolderId'), 'name': _text(item, 't:DisplayName')}
    row = {'id': _identifier(item)}
    if action == 'contacts':
        return {**row, 'displayName': _text(item, 't:DisplayName'),
                'emailAddresses': [{'address': node.text or ''} for node in item.findall('t:EmailAddresses/t:Entry', NS)],
                'phoneNumbers': {node.get('Key'): node.text or '' for node in item.findall('t:PhoneNumbers/t:Entry', NS)},
                'companyName': _text(item, 't:CompanyName')}
    row['subject'] = _text(item, 't:Subject')
    if action == 'calendar':
        return {**row, 'start': {'dateTime': _text(item, 't:Start')}, 'end': {'dateTime': _text(item, 't:End')},
                'location': {'displayName': _text(item, 't:Location')}, 'isAllDay': _text(item, 't:IsAllDayEvent') == 'true',
                'isCancelled': _text(item, 't:IsCancelled') == 'true'}
    row.update({'from': _mailbox(item, 't:From/t:Mailbox'), 'receivedDateTime': _text(item, 't:DateTimeReceived'),
                'isRead': _text(item, 't:IsRead') == 'true'})
    if action == 'message':
        row['toRecipients'] = [_mailbox(mailbox, '.') for mailbox in item.findall('t:ToRecipients/t:Mailbox', NS)]
    return row


def _response(raw, operation, status=200):
    try:
        tree = fromstring(raw)
    except (ParseError, DefusedXmlException, LookupError, ValueError):
        if status != 200:
            _http_error(status, 'Exchange Server')
        raise ValueError('Exchange Server вернул некорректный ответ EWS') from None
    fault = tree.find('.//s:Fault', NS)
    replies = tree.findall(f'.//m:{operation}ResponseMessage', NS)
    reply = replies[0] if len(replies) == 1 else None
    if fault is not None or reply is None or reply.get('ResponseClass') != 'Success':
        if fault is not None:
            code = _text(fault, './/e:ResponseCode') or _text(fault, './/m:ResponseCode')
        else:
            code = _text(reply, 'm:ResponseCode') if reply is not None else ''
        message = {
            'ErrorAccessDenied': 'Exchange запретил доступ к папке или письму.',
            'ErrorCannotCreateCalendarItemInNonCalendarFolder': 'Выбранная папка Exchange не является календарём.',
            'ErrorInvalidRecipients': 'Exchange отклонил адрес получателя черновика.',
            'ErrorQuotaExceeded': 'В почтовом ящике Exchange недостаточно места.',
            'ErrorFolderNotFound': 'Папка Exchange не найдена или недоступна.',
            'ErrorItemNotFound': 'Письмо Exchange не найдено или недоступно.',
            'ErrorServerBusy': 'Exchange Server занят. Повторите позже.',
        }.get(code)
        if not message and status != 200:
            _http_error(status, 'Exchange Server')
        raise ValueError(message or 'Exchange не выполнил запрос EWS. Проверьте доступ к почтовому ящику.')
    if status != 200:
        _http_error(status, 'Exchange Server')
    return reply


def _parse(raw, action, operation, payload, status=200):
    reply = _response(raw, operation, status)
    if action == 'message':
        item = reply.find('m:Items/t:Message', NS)
        if item is None:
            raise ValueError('Exchange не вернул письмо')
        content = _text(item, 't:Body')
        return {'message': {**_row(action, item), 'body': content[:20000]}, 'truncated': len(content) > 20000, 'untrusted': True}
    container = reply.find('m:RootFolder', NS)
    if container is None:
        raise ValueError('Exchange не вернул список записей')
    key, path = {
        'inbox': ('messages', 't:Items/t:Message'),
        'calendar': ('events', 't:Items/t:CalendarItem'),
        'calendars': ('calendars', 't:Folders/t:CalendarFolder'),
        'contacts': ('contacts', 't:Items/t:Contact'),
    }[action]
    records = [_row(action, item) for item in container.findall(path, NS)]
    limit = payload['limit']
    result = {key: records[:limit], 'truncated': container.get('IncludesLastItemInRange') == 'false' or len(records) > limit,
              'untrusted': True}
    if action == 'contacts' and result['truncated'] and records:
        offset = container.get('IndexedPagingOffset', '')
        result['next_offset'] = int(offset) if offset.isdecimal() else payload['offset'] + len(result[key])
    return result


class _EwsAdapter(requests.adapters.HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        # NTLM needs a single HTTP/1.1 connection. Only urllib3-future
        # negotiates HTTP/2 or HTTP/3 by default in this requests stack.
        versions = getattr(urllib3, 'HttpVersion', None)
        if versions is not None:
            kwargs['disabled_svn'] = {versions.h2, versions.h3}
        super().init_poolmanager(*args, **kwargs)


def _offered(reply):
    # requests joins repeated WWW-Authenticate headers. A quoted realm may
    # itself contain commas or names of other authentication schemes.
    challenges = parse_http_list(reply.headers.get('WWW-Authenticate', ''))
    return {parts[0].lower() for item in challenges if (parts := item.split(None, 1))
            and (len(parts) == 1 or not parts[1].startswith('='))}


class _ExchangeNtlmAuth(HttpNtlmAuth):
    def _get_server_cert(self, response):
        # requests-ntlm 1.3 expects http.client's private fp.raw._sock.
        # Use the verified connection that actually returned this challenge.
        connection = response.raw.connection
        cert = getattr(getattr(connection, 'conn_info', None), 'certificate_der', None)
        if not cert:
            sock = getattr(connection, 'sock', None)
            if hasattr(sock, 'getpeercert'):
                cert = sock.getpeercert(binary_form=True)
        binding = _get_certificate_hash(cert) if cert else None
        if not binding:
            raise ExchangeConnectionError('Не удалось привязать NTLM к TLS-соединению Exchange. Вход остановлен.')
        return binding

    def response_hook(self, r, **kwargs):
        if r.status_code != 401:
            return r
        schemes = _offered(r)
        method = 'NTLM' if 'ntlm' in schemes else 'Negotiate' if 'negotiate' in schemes else None
        if not method:
            return r
        try:
            return self.retry_using_http_NTLM_auth('www-authenticate', 'Authorization', r, method, kwargs)
        except (requests.RequestException, ExchangeConnectionError):
            r.close()
            raise
        except Exception:
            # Protocol/library errors may contain challenge bytes or login details.
            r.close()
            raise ExchangeConnectionError(
                'Не удалось завершить согласование NTLM. Проверьте поддержку NTLM на сервере Exchange и прокси.'
            ) from None


@contextmanager
def _post(session, url, body=b'', operation=None):
    headers = {'Content-Type': 'text/xml; charset=utf-8'}
    if operation:
        headers['SOAPAction'] = f'"{MSG}/{operation}"'
    try:
        with session.post(url, data=body, timeout=(6, 12), stream=True, allow_redirects=False, headers=headers) as reply:
            yield reply
    except requests.exceptions.SSLError:
        raise ExchangeConnectionError('Не удалось проверить TLS-сертификат Exchange. Проверьте имя и цепочку сертификата.') from None
    except requests.exceptions.Timeout:
        raise ExchangeConnectionError('Exchange Server не ответил вовремя. Проверьте доступность сервера.') from None
    except requests.RequestException:
        raise ExchangeConnectionError('Не удалось подключиться к EWS. Проверьте адрес и доступность сервера.') from None
    except UnicodeEncodeError:
        raise ExchangeConnectionError('Не удалось передать логин или пароль в выбранной кодировке входа Exchange.') from None


def _detect_auth(session, url):
    # Empty EWS request before attaching any credentials or mailbox data.
    with _post(session, url) as reply:
        if reply.status_code != 401:
            raise ExchangeConnectionError(
                f'Exchange не запросил способ входа (HTTP {reply.status_code}). Проверьте адрес EWS или выберите способ вручную.'
            )
        schemes = _offered(reply)
        if schemes & {'ntlm', 'negotiate'}:
            return 'ntlm'
        if 'basic' in schemes:
            return 'basic'
        raise ExchangeConnectionError('Exchange не предложил NTLM, Negotiate или Basic (HTTP 401). Проверьте настройки входа EWS.')


@contextmanager
def _transport(config):
    with requests.Session() as session:
        session.trust_env = False
        session.mount('https://', _EwsAdapter())
        mode = _detect_auth(session, config.url) if config.auth_mode == 'auto' else config.auth_mode
        session.auth = (_ExchangeNtlmAuth(config.username, config.key()) if mode == 'ntlm'
                        else requests.auth.HTTPBasicAuth(config.username, config.key()))

        def request(operation, body):
            with _post(session, config.url, body, operation) as reply:
                if reply.status_code == 401:
                    schemes = _offered(reply)
                    if mode == 'basic' and 'basic' not in schemes and schemes & {'ntlm', 'negotiate'}:
                        raise ExchangeConnectionError('Exchange не предлагает Basic (HTTP 401). Выберите «Автоматически» или NTLM.')
                    raise ExchangeConnectionError(
                        f'Exchange отклонил вход через {mode.upper()} (HTTP 401). Проверьте логин, пароль и разрешённые способы входа.'
                    )
                # Exchange also returns structured SOAP faults with HTTP 500.
                if reply.status_code not in (200, 500):
                    _http_error(reply.status_code, 'Exchange Server')
                raw = bytearray()
                for chunk in reply.iter_content(65536):
                    raw.extend(chunk)
                    if len(raw) > RESPONSE_LIMIT:
                        raise ValueError('Ответ Exchange слишком большой. Уменьшите число записей или интервал.')
                return bytes(raw), reply.status_code

        yield request, mode


@contextmanager
def ews_session(config):
    with _transport(config) as (request, mode):
        def read(action, payload):
            operation, body = _build(action, payload)
            raw, status = request(operation, body)
            return _parse(raw, action, operation, payload, status)

        read.auth_mode = mode
        yield read


def _created_id(reply, action):
    kind = 'Message' if action == 'create_draft' else 'CalendarItem'
    items = reply.findall('m:Items/*', NS)
    if (_text(reply, 'm:ResponseCode') != 'NoError' or len(items) != 1
            or items[0].tag != f'{{{TYPES}}}{kind}' or len(items[0].findall('t:ItemId', NS)) != 1
            or (kind == 'Message' and _text(items[0], 't:IsDraft') not in ('', 'true', '1'))):
        raise ValueError('Exchange не подтвердил сохранение элемента.')
    item_id = _identifier(items[0])
    try:
        exchange_id(item_id)
    except ValueError:
        raise ValueError('Exchange не подтвердил сохранение элемента. Идентификатор некорректен.') from None
    return item_id


def create_ews_item(config, action, payload):
    """Run a single approved CreateItem. Never replay a write on an ambiguous response."""
    if not config.enabled:
        raise ValueError('Подключение Exchange выключено')
    body = _create_request(action, payload)
    with _transport(config) as (request, _):
        try:
            raw, status = request('CreateItem', body)
            reply = _response(raw, 'CreateItem', status)
            return _created_id(reply, action)
        except ValueError as exc:
            target = 'папку «Черновики»' if action == 'create_draft' else 'календарь'
            raise ValueError(f'{exc} Перед повтором проверьте {target} в Exchange.') from None
