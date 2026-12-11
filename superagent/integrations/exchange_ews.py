"""EWS SOAP transport for the user's Exchange Server mailbox."""

from contextlib import contextmanager
from xml.etree.ElementTree import Element, ParseError, SubElement, tostring

from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
import requests
from requests_ntlm import HttpNtlmAuth

from .exchange import RESPONSE_LIMIT, _http_error, calendar_window, exchange_id


SOAP = 'http://schemas.xmlsoap.org/soap/envelope/'
MSG = 'http://schemas.microsoft.com/exchange/services/2006/messages'
TYPES = 'http://schemas.microsoft.com/exchange/services/2006/types'
NS = {'m': MSG, 't': TYPES}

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


def _build(action, payload):
    envelope = Element(f'{{{SOAP}}}Envelope')
    header = _element(envelope, SOAP, 'Header')
    _element(header, TYPES, 'RequestServerVersion', Version='Exchange2010_SP2')
    body = _element(envelope, SOAP, 'Body')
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


def _parse(raw, action, operation, payload):
    try:
        tree = fromstring(raw)
    except (ParseError, DefusedXmlException):
        raise ValueError('Exchange Server вернул некорректный ответ EWS') from None
    reply_path = f'.//m:{operation}ResponseMessage'
    reply = tree.find(reply_path, NS)
    if reply is None or reply.get('ResponseClass') != 'Success':
        code = _text(reply, 'm:ResponseCode') if reply is not None else ''
        message = {
            'ErrorAccessDenied': 'Exchange запретил доступ к папке или письму.',
            'ErrorFolderNotFound': 'Папка Exchange не найдена или недоступна.',
            'ErrorItemNotFound': 'Письмо Exchange не найдено или недоступно.',
            'ErrorServerBusy': 'Exchange Server занят. Повторите позже.',
        }.get(code, 'Exchange не выполнил запрос EWS. Проверьте доступ к почтовому ящику.')
        raise ValueError(message)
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


@contextmanager
def ews_session(config):
    with requests.Session() as session:
        session.trust_env = False
        session.auth = (HttpNtlmAuth(config.username, config.key()) if config.auth_mode == 'ntlm'
                        else requests.auth.HTTPBasicAuth(config.username, config.key()))

        def read(action, payload):
            operation, body = _build(action, payload)
            try:
                with session.post(config.url, data=body, timeout=(6, 12), stream=True, allow_redirects=False, headers={
                    'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': f'"{MSG}/{operation}"',
                }) as reply:
                    if reply.status_code != 200:
                        _http_error(reply.status_code, 'Exchange Server')
                    raw = bytearray()
                    for chunk in reply.iter_content(65536):
                        raw.extend(chunk)
                        if len(raw) > RESPONSE_LIMIT:
                            raise ValueError('Ответ Exchange слишком большой. Уменьшите число записей или интервал.')
            except requests.exceptions.SSLError:
                raise ValueError('Не удалось проверить TLS-сертификат Exchange. Проверьте имя и цепочку сертификата.') from None
            except requests.exceptions.Timeout:
                raise ValueError('Exchange Server не ответил вовремя. Проверьте доступность сервера.') from None
            except requests.exceptions.RequestException:
                raise ValueError('Не удалось подключиться к EWS. Проверьте адрес и режим входа.') from None
            return _parse(bytes(raw), action, operation, payload)

        yield read
