"""Exchange reads and opt-in Microsoft Graph creation for the current workspace."""

from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import time
from urllib.parse import quote, unquote

import httpx

GRAPH = 'https://graph.microsoft.com/v1.0/me'
PERMISSIONS = ('Mail.Read', 'Calendars.Read', 'Contacts.Read')
WRITE_PERMISSIONS = ('Mail.ReadWrite', 'Calendars.ReadWrite', 'Contacts.Read')
READ_LIMIT = 25
RESPONSE_LIMIT = 3_000_000


def microsoft_scope(allow_writes=False):
    permissions = WRITE_PERMISSIONS if allow_writes else PERMISSIONS
    return ' '.join(['offline_access', *('https://graph.microsoft.com/' + p for p in permissions)])


SCOPE = microsoft_scope()


class ExchangeConnectionError(ValueError):
    """A session-wide failure. Do not retry credentials for each folder."""


COLLECTIONS = {
    'inbox': ('/mailFolders/inbox/messages', 'messages', 'id,subject,from,receivedDateTime,isRead,bodyPreview'),
    'calendars': ('/calendars', 'calendars', 'id,name,isDefaultCalendar'),
    'calendar': ('/calendarView', 'events', 'id,subject,start,end,location,isAllDay,isCancelled'),
    'contacts': ('/contacts', 'contacts', 'id,displayName,emailAddresses,businessPhones,mobilePhone,companyName'),
}


def microsoft_endpoint(config, action):
    return f'https://login.microsoftonline.com/{config.tenant_id}/oauth2/v2.0/{action}'


def microsoft_grant(client, config, **fields):
    reply = client.post(microsoft_endpoint(config, 'token'), data={
        'client_id': config.client_id, 'client_secret': config.client_secret.get_secret_value(),
        'scope': microsoft_scope(config.allow_writes), **fields,
    })
    if not reply.is_success:
        return {}
    try:
        payload = reply.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def has_permissions(grant, allow_writes=False):
    granted = grant.get('scope', '')
    required = WRITE_PERMISSIONS if allow_writes else PERMISSIONS
    return isinstance(granted, str) and {p.lower() for p in required} <= {
        scope.lower().removeprefix('https://graph.microsoft.com/') for scope in unquote(granted).split()
    }


def _token(client, config, root):
    from superagent.gateway.registry import atomic_write

    token = config.key()
    # Keep existing rotated read-only refresh tokens, but never mix grant profiles.
    cache_key = [config.tenant_id, config.client_id, config.client_secret.get_secret_value(), token]
    if config.allow_writes:
        cache_key.append(microsoft_scope(True))
    identity = sha256(json.dumps(cache_key).encode()).hexdigest()
    if root is None:
        return _refresh(client, config, token)['access_token']
    cache = root / 'exchange-online-token.json'
    try:
        stored = json.loads(cache.read_text())
    except (OSError, ValueError):
        stored = {}
    if isinstance(stored, dict) and stored.get('identity') == identity:
        if stored.get('expires_at', 0) > time.time():
            return stored['access_token']
        token = stored.get('refresh_token') or token
    grant = _refresh(client, config, token)
    expires = grant.get('expires_in')
    seconds = min(expires, 86400) if type(expires) is int else 0
    atomic_write(cache, json.dumps({
        'identity': identity, 'access_token': grant['access_token'],
        'refresh_token': grant.get('refresh_token') or token, 'expires_at': time.time() + seconds - 60,
    }))
    return grant['access_token']


def _refresh(client, config, token):
    grant = microsoft_grant(client, config, grant_type='refresh_token', refresh_token=token)
    access = grant.get('access_token')
    if not isinstance(access, str) or not re.fullmatch(r'[!-~]+', access) or not has_permissions(grant, config.allow_writes):
        raise ValueError('Microsoft не обновил доступ. Войдите заново и проверьте разрешения Microsoft Graph.')
    return grant


def _graph_data(response):
    data = bytearray()
    for chunk in response.iter_bytes():
        data.extend(chunk)
        if len(data) > RESPONSE_LIMIT:
            raise ValueError('Ответ Exchange слишком большой. Уменьшите число записей или интервал.')
    try:
        result = json.loads(data)
    except ValueError:
        raise ValueError('Microsoft Graph вернул некорректный ответ') from None
    if not isinstance(result, dict):
        raise ValueError('Microsoft Graph вернул некорректный ответ')
    return result


def _graph_json(client, path, params, *, body=False):
    headers = {'Prefer': 'outlook.body-content-type="text"'} if body else {}
    with client.stream('GET', GRAPH + path, params=params, headers=headers) as response:
        if not response.is_success:
            _http_error(response.status_code, 'Microsoft Graph')
        return _graph_data(response)


def _http_error(status, title):
    if status in (401, 403):
        raise ValueError(f'{title} отклонил доступ (HTTP {status}). Проверьте учётные данные и разрешения.')
    if status == 429:
        raise ValueError(f'{title} ограничил частоту запросов (HTTP 429). Повторите позже.')
    raise ValueError(f'{title} вернул HTTP {status}. Проверьте адрес и состояние сервиса.')


def exchange_id(value):
    if not re.fullmatch(r'[A-Za-z0-9_+=/\-]{1,2048}', value):
        raise ValueError('Используйте идентификатор из списка Exchange')
    return quote(value, safe='')


def calendar_window(payload):
    try:
        start, end = (datetime.fromisoformat(payload[key]) for key in ('start', 'end'))
        if start.tzinfo and end.tzinfo and 0 < (end - start).total_seconds() <= 93 * 86400:
            return tuple(value.astimezone(timezone.utc).isoformat() for value in (start, end))
    except (ValueError, OverflowError):
        pass
    raise ValueError('Укажите интервал до 93 дней в формате ISO 8601 с часовым поясом')


def _graph_read(client, action, payload):
    if action == 'message':
        row = _graph_json(client, '/messages/' + exchange_id(payload['message_id']), {
            '$select': 'id,subject,from,toRecipients,receivedDateTime,isRead,body',
        }, body=True)
        if 'id' not in row:
            raise ValueError('Microsoft Graph не вернул письмо')
        content = (row.pop('body', {}) or {}).get('content', '')
        row['body'] = content[:20000]
        return {'message': row, 'truncated': len(content) > 20000, 'untrusted': True}
    if action not in COLLECTIONS:
        raise ValueError('Неизвестная операция чтения Exchange')
    path, key, fields = COLLECTIONS[action]
    params = {'$top': payload['limit'], '$select': fields}
    if action == 'inbox':
        params['$orderby'] = 'receivedDateTime desc'
        if payload['unread']:
            until = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            params['$filter'] = f'receivedDateTime le {until} and isRead eq false'
    if action == 'calendar':
        params['startDateTime'], params['endDateTime'] = calendar_window(payload)
        path = ('/calendars/' + exchange_id(payload['calendar']) if payload['calendar'] else '/calendar') + path
    if action == 'contacts':
        params['$skip'] = payload['offset']
    data = _graph_json(client, path, params)
    records = data.get('value')
    if not isinstance(records, list):
        raise ValueError('Microsoft Graph не вернул список записей')
    result = {key: records[:payload['limit']], 'truncated': bool(data.get('@odata.nextLink')) or len(records) > payload['limit'],
              'untrusted': True}
    if action == 'contacts' and result['truncated'] and records:
        result['next_offset'] = payload['offset'] + len(result[key])
    return result


@contextmanager
def _graph_client(config, root):
    with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
        try:
            client.headers['Authorization'] = 'Bearer ' + _token(client, config, root)
        except httpx.RequestError:
            raise ExchangeConnectionError('Microsoft не ответил при обновлении доступа. Повторите подключение.') from None
        yield client


def _graph_create_request(action, payload):
    if action not in ('create_draft', 'create_event'):
        raise ValueError('Неизвестная операция записи Exchange')
    item = {'subject': payload['subject'], 'body': {'contentType': 'text', 'content': payload['body']}}
    if action == 'create_draft':
        for field in ('to', 'cc'):
            item[field + 'Recipients'] = [{'emailAddress': {'address': address}} for address in payload[field]]
        return '/messages', item
    calendar = '/calendars/' + exchange_id(payload['calendar']) if payload['calendar'] else '/calendar'
    for key, utc in zip(('start', 'end'), calendar_window(payload)):
        item[key] = {'dateTime': utc.removesuffix('+00:00'), 'timeZone': 'UTC'}
    if payload['location']:
        item['location'] = {'displayName': payload['location']}
    return calendar + '/events', item


def create_graph_item(config, root, action, payload):
    """Create one confirmed draft or appointment. Do not retry an uncertain POST."""
    if not config.enabled or not config.allow_writes:
        raise ValueError('Разрешите создание черновиков и событий в подключении Microsoft 365 и войдите заново.')
    path, item = _graph_create_request(action, payload)
    uncertain = 'Microsoft Graph не подтвердил сохранение. Проверьте результат в Outlook перед повтором.'
    try:
        with _graph_client(config, root) as client:
            with client.stream('POST', GRAPH + path, json=item) as response:
                if 400 <= response.status_code < 500:
                    _http_error(response.status_code, 'Microsoft Graph')
                if response.status_code != 201:
                    raise ValueError(f'HTTP {response.status_code}. {uncertain}')
                try:
                    result = _graph_data(response)
                    identity = result.get('id')
                    if not isinstance(identity, str) or (action == 'create_draft' and result.get('isDraft') is not True):
                        raise ValueError
                    exchange_id(identity)
                except ValueError:
                    raise ValueError(uncertain) from None
                return identity
    except httpx.RequestError:
        raise ValueError(uncertain) from None


@contextmanager
def exchange_session(config, root):
    from superagent.gateway.config import ExchangeOnlineConfig

    if isinstance(config, ExchangeOnlineConfig):
        with _graph_client(config, root) as client:
            yield lambda action, payload: _graph_read(client, action, payload)
    else:
        from .exchange_ews import ews_session
        with ews_session(config) as read:
            yield read


def run_exchange(config, root, action, payload):
    if not 1 <= payload.get('limit', 1) <= READ_LIMIT:
        raise ValueError(f'Число записей должно быть от 1 до {READ_LIMIT}')
    if not 0 <= payload.get('offset', 0) <= 100000:
        raise ValueError('Укажите offset от 0 до 100000')
    with exchange_session(config, root) as read:
        return read(action, payload)
