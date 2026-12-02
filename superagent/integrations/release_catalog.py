"""Read-only selectors for projects, versions, and spaces used by a release."""

import json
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


def _options(rows, key, *, tag=None, name_key='name'):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        value = row.get(key)
        if type(value) not in (int, str) or not str(value).strip():
            continue
        value = str(value)
        name = row.get(name_key)
        name = (name.strip() if isinstance(name, str) else '') or value
        result[value] = {'value': value, 'name': name, 'code': str(row.get(tag) or '') if tag else '',
                         'id': str(row.get('id') or '')}
    return list(result.values())


def _jira(hub, cfg, project, cursor, query):
    path = '/project/' + quote(project_name(project), safe='') if project else '/project'
    if cfg.edition == 'server':
        if cursor:
            raise ValueError('У этого списка нет следующей страницы')
        path += '/versions' if project else ''
        rows = hub._work_request(cfg, '/rest/api/2' + path, result_type=list)
        return rows, ''
    path += '/version' if project else '/search'
    offset = _offset(cursor)
    params = {'startAt': offset, 'maxResults': PAGE_SIZE}
    if query:
        params['query'] = query
    page = hub._work_request(cfg, '/rest/api/3' + path, params=params)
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


def _space_key(space):
    if not space or space in ('.', '..') or re.search(r'[/\\%?#\x00-\x1f]', space):
        raise ValueError('Некорректный ключ пространства Confluence')
    return quote(space, safe='')


def _confluence_cursor(page, cursor):
    # Read only the cursor. Requests stay on the configured host and API path.
    link = page.get('_links', {}).get('next')
    next_cursor = parse_qs(urlsplit(link).query).get('cursor', [''])[0] if link else ''
    if link and (not next_cursor or next_cursor == cursor or len(next_cursor) > 4000):
        raise ValueError('Некорректная ссылка на следующую страницу Confluence')
    return next_cursor


def _confluence_offset(page, rows, offset):
    link = page.get('next') or page.get('_links', {}).get('next')
    next_start = parse_qs(urlsplit(link).query).get('start', [''])[0] if link else ''
    if next_start:
        if _offset(next_start) <= offset:
            raise ValueError('Confluence повторил страницу списка')
        return next_start
    return _next_offset(page, rows, offset, total_key='totalCount', has_next=bool(link))


def _confluence(hub, cfg, cursor, *, space=None):
    base = hub._confluence_base(cfg)
    if cfg.edition == 'cloud':
        params = {'limit': PAGE_SIZE, 'status': 'current'}
        if cursor:
            params['cursor'] = cursor
        path = '/api/v2/spaces' if space is None else '/api/v2/spaces/' + numeric(space) + '/pages'
        page = hub._work_request(cfg, path, base=base, params=params)
        return _rows(page, 'results'), _confluence_cursor(page, cursor)
    offset = _offset(cursor)
    path = '/rest/api/space'
    params = {'start': offset, 'limit': PAGE_SIZE}
    if space is not None:
        path += '/' + _space_key(space) + '/content/page'
        params['depth'] = 'all'
    page = hub._work_request(cfg, path, base=base, params=params)
    rows = _rows(page, 'results')
    return rows, _confluence_offset(page, rows, offset)


def release_options(hub, source, project='', cursor='', *, query=''):
    cfg = getattr(hub.config.connections, source)
    if not cfg.enabled or not cfg.key():
        raise ValueError('Настройте личное подключение в разделе «Подключения»')
    search = query.strip()
    native_search = source == 'jira' and cfg.edition == 'cloud'
    if source == 'jira':
        rows, next_cursor = _jira(hub, cfg, project, cursor, search)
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
    if search and not native_search:
        terms = search.casefold().split()
        options = [item for item in options if all(term in f"{item['name']} {item['code']}".casefold() for term in terms)]
    return {'options': options, 'next_cursor': next_cursor}


def _search_confluence_titles(hub, cfg, space, cursor, title):
    terms = re.findall(r'[^\W_]+', title.lower())
    if not terms:
        return [], ''
    cloud = cfg.edition == 'cloud'
    if cloud:
        key = space_details(hub, space)['key']
        if not key:
            raise ValueError('Confluence не вернул ключ пространства для поиска')
    else:
        _space_key(space)
        key = space
    cql = f'type = page AND space = {json.dumps(key, ensure_ascii=False)}'
    cql += ''.join(f' AND title ~ {json.dumps(term + "*", ensure_ascii=False)}' for term in dict.fromkeys(terms))
    params = {'cql': cql, 'limit': PAGE_SIZE}
    offset = 0
    if cloud:
        if cursor:
            params['cursor'] = cursor
    else:
        offset = _offset(cursor)
        params['start'] = offset
    page = hub._work_request(cfg, '/rest/api/search', base=hub._confluence_base(cfg), params=params)
    hits = _rows(page, 'results')
    rows = [hit.get('content') for hit in hits if isinstance(hit, dict)]
    next_cursor = _confluence_cursor(page, cursor) if cloud else _confluence_offset(page, hits, offset)
    return rows, next_cursor


def confluence_parent_options(hub, space, cursor, *, title=''):
    cfg = hub.config.connections.confluence
    if not cfg.enabled or not cfg.key():
        raise ValueError('Настройте подключение Confluence')
    if title.strip():
        rows, next_cursor = _search_confluence_titles(hub, cfg, space, cursor, title)
    else:
        rows, next_cursor = _confluence(hub, cfg, cursor, space=space)
    options = _options((row for row in rows if isinstance(row, dict) and row.get('status') in (None, 'current')
                        and row.get('type') in (None, 'page')
                        and re.fullmatch(r'[1-9][0-9]{0,19}', str(row.get('id', '')))), 'id', name_key='title')
    return {'options': options, 'next_cursor': next_cursor}


def space_details(hub, space):
    cfg = hub.config.connections.confluence
    if not cfg.enabled or not cfg.key():
        raise ValueError('Настройте подключение Confluence')
    cloud = cfg.edition == 'cloud'
    path = '/api/v2/spaces/' + numeric(space) if cloud else '/rest/api/space/' + _space_key(space)
    row = hub._work_request(cfg, path, base=hub._confluence_base(cfg))
    if str(row.get('id' if cloud else 'key', '')) != space or row.get('status') not in (None, 'current'):
        raise ValueError('Выберите доступное пространство Confluence')
    name = row.get('name')
    return {'name': (name.strip() if isinstance(name, str) else '') or space, 'key': str(row.get('key') or '')}
