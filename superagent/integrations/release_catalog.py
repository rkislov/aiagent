"""Read-only selectors for projects, versions, and spaces used by a release."""

import re
from urllib.parse import parse_qs, quote, urlsplit

from .work_tools import numeric
from .workflows import project_name


PAGE_SIZE = 50


def _offset(cursor):
    if not re.fullmatch(r'0|[1-9][0-9]{0,9}', cursor or '0'):
        raise ValueError('Некорректная страница списка')
    return int(cursor or '0')


def _rows(page, key):
    items = page.get(key)
    if not isinstance(items, list):
        raise ValueError('Сервис вернул список в неизвестном формате')
    return items


def _next_offset(page, items, offset, *, total_key='total', has_next=False):
    following = offset + len(items)
    if page.get('isLast') is True:
        return ''
    total = page.get(total_key)
    more = has_next or page.get('isLast') is False or (type(total) is int and total > following)
    if more and not items:
        raise ValueError('Сервис вернул пустую страницу списка, попробуйте обновить')
    return str(following) if more else ''


def _options(rows, key, *, tag=None):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        value = row.get(key)
        if type(value) not in (int, str) or not str(value).strip():
            continue
        value = str(value)
        name = row.get('name')
        name = (name.strip() if isinstance(name, str) else '') or value
        result[value] = {'value': value, 'name': name, 'code': str(row.get(tag) or '') if tag else '',
                         'id': str(row.get('id') or '')}
    return list(result.values())


def _jira(hub, cfg, project, cursor):
    path = '/project/' + quote(project_name(project), safe='') if project else '/project'
    if cfg.edition == 'server':
        if cursor:
            raise ValueError('У этого списка нет следующей страницы')
        path += '/versions' if project else ''
        rows = hub._work_request(cfg, '/rest/api/2' + path, result_type=list)
        return rows, ''
    path += '/version' if project else '/search'
    offset = _offset(cursor)
    page = hub._work_request(cfg, '/rest/api/3' + path, params={'startAt': offset, 'maxResults': PAGE_SIZE})
    rows = _rows(page, 'values')
    return rows, _next_offset(page, rows, offset, has_next=bool(page.get('nextPage')))


def _redmine(hub, cfg, project, cursor):
    if project:
        if cursor:
            raise ValueError('У этого списка нет следующей страницы')
        path = '/projects/' + quote(project_name(project), safe='') + '/versions.json'
        return _rows(hub._work_request(cfg, path, redmine=True), 'versions'), ''
    offset = _offset(cursor)
    page = hub._work_request(cfg, '/projects.json', params={'offset': offset, 'limit': PAGE_SIZE}, redmine=True)
    rows = _rows(page, 'projects')
    return rows, _next_offset(page, rows, offset, total_key='total_count')


def _confluence(hub, cfg, cursor):
    base = hub._confluence_base(cfg)
    cloud = cfg.edition == 'cloud'
    if cloud:
        params = {'limit': PAGE_SIZE, 'status': 'current'}
        if cursor:
            params['cursor'] = cursor
        page = hub._work_request(cfg, '/api/v2/spaces', base=base, params=params)
        link = page.get('_links', {}).get('next')
        # A pagination link supplies a cursor only. Requests stay on the configured host and API path.
        next_cursor = parse_qs(urlsplit(link).query).get('cursor', [''])[0] if link else ''
        if link and (not next_cursor or next_cursor == cursor or len(next_cursor) > 4000):
            raise ValueError('Некорректная ссылка на следующую страницу Confluence')
        return _rows(page, 'results'), next_cursor
    offset = _offset(cursor)
    page = hub._work_request(cfg, '/rest/api/space', base=base, params={'start': offset, 'limit': PAGE_SIZE})
    rows = _rows(page, 'results')
    return rows, _next_offset(page, rows, offset, total_key='totalCount', has_next=bool(page.get('_links', {}).get('next')))


def release_options(hub, source, project='', cursor=''):
    cfg = getattr(hub.config.connections, source)
    if not cfg.enabled or not cfg.key():
        raise ValueError('Настройте личное подключение в разделе «Подключения»')
    if source == 'jira':
        rows, next_cursor = _jira(hub, cfg, project, cursor)
        options = _options(rows, 'id' if project else 'key', tag=None if project else 'key')
    elif source == 'redmine':
        rows, next_cursor = _redmine(hub, cfg, project, cursor)
        options = _options(rows, 'id' if project else 'identifier', tag=None if project else 'identifier')
    else:
        if project:
            raise ValueError('Список пространств Confluence не зависит от проекта')
        rows, next_cursor = _confluence(hub, cfg, cursor)
        options = _options([row for row in rows if isinstance(row, dict) and row.get('status') in (None, 'current')],
                           'id' if cfg.edition == 'cloud' else 'key', tag='key')
    return {'options': options, 'next_cursor': next_cursor}


def space_details(hub, space):
    cfg = hub.config.connections.confluence
    if not cfg.enabled or not cfg.key():
        raise ValueError('Настройте подключение Confluence')
    cloud = cfg.edition == 'cloud'
    if not cloud and (not space or space in ('.', '..') or re.search(r'[/\\%?#\x00-\x1f]', space)):
        raise ValueError('Некорректный ключ пространства Confluence')
    path = '/api/v2/spaces/' + numeric(space) if cloud else '/rest/api/space/' + quote(space, safe='')
    row = hub._work_request(cfg, path, base=hub._confluence_base(cfg))
    if str(row.get('id' if cloud else 'key', '')) != space or row.get('status') not in (None, 'current'):
        raise ValueError('Выберите доступное пространство Confluence')
    name = row.get('name')
    return {'name': (name.strip() if isinstance(name, str) else '') or space, 'key': str(row.get('key') or '')}
