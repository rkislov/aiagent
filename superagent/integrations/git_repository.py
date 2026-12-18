"""Read-only, anonymous repository inspection. Never clone or run project files."""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import json
import re
import time
from urllib.parse import quote, urlsplit

import httpx

from .web_read import WEB_USER_AGENT


ACTIONS = ('overview', 'tree', 'file', 'commits', 'diff')
_HOSTS = {'github.com': 'https://api.github.com/repos/', 'gitlab.com': 'https://gitlab.com/api/v4/projects/'}
_BAD_URL = 'Укажите HTTPS-ссылку на публичный репозиторий github.com или gitlab.com без логина, токена и параметров.'
_BAD_DATA = 'Сервис Git вернул неожиданные данные. Проверьте ссылку и повторите запрос.'
_TOO_LARGE = 'Ответ сервиса Git слишком большой. Выберите отдельную папку, файл или другой коммит.'
_SHA = re.compile(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', re.I)
_PAGE_SIZE = 60
_TEXT_SIZE = 12_000
_MAX_RESPONSE = 3_000_000


def _check_path(value: str, *, ref=False):
    if not value:
        return
    if (len(value) > (255 if ref else 1024) or '\\' in value
            or any(not part or part in {'.', '..', '.git'} for part in value.split('/'))
            or any(not char.isprintable() for char in value)
            or (ref and re.search(r'[\s~^:?*\[\]#]|\.\.|@\{', value))):
        raise ValueError('Укажите относительный путь в репозитории и корректное имя ветки, тега или SHA.')


def _project(url: str) -> tuple[str, str]:
    if len(url) > 1024 or any(c.isspace() or not c.isprintable() for c in url):
        raise ValueError(_BAD_URL)
    try:
        parts = urlsplit(url)
    except ValueError:
        raise ValueError(_BAD_URL) from None
    host = parts.netloc.lower()
    if parts.scheme != 'https' or host not in _HOSTS or parts.query or not parts.path.startswith('/'):
        raise ValueError(_BAD_URL)
    path = parts.path[1:].rstrip('/').removesuffix('.git')
    names = path.split('/')
    if (len(names) < 2 or (host == 'github.com' and len(names) != 2)
            or any(not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or name in {'.', '..', '-', '.git'} for name in names)):
        raise ValueError(_BAD_URL + ' Используйте корень проекта, ветку и путь передавайте отдельно.')
    return host, path


def _get(client, url, params, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError('Превышено время чтения репозитория. Повторите запрос.')
    with client.stream('GET', url, params=params, timeout=min(remaining, 12)) as response:
        code = response.status_code
        if code == 429 or (code == 403 and response.headers.get('x-ratelimit-remaining') == '0'):
            raise ValueError('Сервис Git исчерпал лимит запросов. Повторите попытку позже.')
        if code in (401, 403, 404):
            raise ValueError(f'Нет доступа к проекту, версии или пути (HTTP {code}). Проверьте ссылку. Доступны только публичные репозитории.')
        if code == 409:
            raise ValueError('В репозитории пока нет доступных коммитов.')
        if code != 200:
            raise ValueError(f'Сервис Git вернул HTTP {code}. Проверьте ссылку на проект и версию.')
        if response.headers.get('content-type', '').partition(';')[0].strip().lower() != 'application/json':
            raise ValueError(_BAD_DATA)
        body = bytearray()
        for block in response.iter_bytes(chunk_size=65536):
            if time.monotonic() > deadline:
                raise ValueError('Превышено время чтения репозитория. Повторите запрос.')
            if len(body) + len(block) > _MAX_RESPONSE:
                raise ValueError(_TOO_LARGE)
            body.extend(block)
        try:
            return json.loads(body)
        except (ValueError, RecursionError):
            raise ValueError(_BAD_DATA) from None


@dataclass
class _Repository:
    host: str
    project: str
    client: httpx.Client
    deadline: float

    @property
    def github(self):
        return self.host == 'github.com'

    @property
    def url(self):
        return f'https://{self.host}/{self.project}'

    def link(self, kind, sha, path=''):
        route = kind if self.github else '-/' + kind
        return f'{self.url}/{route}/{sha}' + ('/' + quote(path) if path else '')

    def get(self, route, **params):
        project = self.project if self.github else quote(self.project, safe='') + '/repository'
        query = {key: value for key, value in params.items() if value != ''}
        return _get(self.client, _HOSTS[self.host] + project + '/' + route, query, self.deadline)

    def commits(self, ref, path='', page=1, size=10):
        key = 'sha' if self.github else 'ref_name'
        items = self.get('commits', page=page, per_page=size, path=path, **{key: ref})
        rows = []
        for item in items[:size]:
            sha = item['sha' if self.github else 'id']
            if not _SHA.fullmatch(sha):
                raise ValueError(_BAD_DATA)
            entry = item['commit'] if self.github else item
            date = (entry.get('committer') or {}).get('date') if self.github else entry.get('committed_date')
            rows.append(dict(sha=sha, date=date, title=entry['message'].partition('\n')[0][:250],
                             url=self.link('commit', sha)))
        return rows

    def tree(self, sha, path, page):
        if self.github:
            items = self.get('contents' + ('/' + quote(path) if path else ''), ref=sha)
            if not isinstance(items, list):
                raise ValueError('Это файл. Используйте действие file.')
            start = (page - 1) * _PAGE_SIZE
            more = len(items) > start + _PAGE_SIZE
            limited = len(items) >= 1000
            items = items[start:start + _PAGE_SIZE]
        else:
            items = self.get('tree', path=path, ref=sha, page=page, per_page=_PAGE_SIZE)
            more, limited = len(items) == _PAGE_SIZE, False
        entries = []
        for entry in items:
            kind = entry['type']
            if not self.github:
                kind = {'tree': 'dir', 'blob': 'file', 'commit': 'submodule'}.get(kind, kind)
            entries.append({'name': entry['name'], 'type': kind})
        return dict(entries=entries, url=self.link('tree', sha, path),
                    next_page=page + 1 if more else None, truncated=more or limited)

    def file(self, sha, path, page):
        _check_path(path)
        route = 'contents/' + quote(path) if self.github else 'files/' + quote(path, safe='')
        data = self.get(route, ref=sha)
        if not isinstance(data, dict) or data.get('type', 'file') != 'file':
            raise ValueError('Выберите отдельный текстовый файл через tree.')
        if data.get('size', 0) > 1024 * 1024 or data.get('encoding') != 'base64':
            raise ValueError('Чтение доступно для текстовых файлов до 1 МиБ.')
        try:
            raw = base64.b64decode(''.join(data['content'].split()), validate=True)
            if len(raw) > 1024 * 1024 or b'\0' in raw:
                raise ValueError
            text = raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
        except (binascii.Error, ValueError):
            raise ValueError('Выберите текстовый файл UTF-8 размером до 1 МиБ.') from None
        start = (page - 1) * _TEXT_SIZE
        if page > 1 and start >= len(text):
            raise ValueError('В файле нет такой страницы.')
        chunk = text[start:start + _TEXT_SIZE]
        first = text.count('\n', 0, start) + 1
        more = start + len(chunk) < len(text)
        return dict(path=path, url=self.link('blob', sha, path) + f'#L{first}',
                    first_line=first, text=chunk, next_page=page + 1 if more else None, truncated=more)

    def diff(self, sha, page):
        size = 10
        result = self.get('commits/' + sha + ('' if self.github else '/diff'), per_page=size, page=page)
        items = result['files'] if self.github else result
        files = []
        for item in items[:size]:
            path = item['filename' if self.github else 'new_path']
            before = item.get('previous_filename', path) if self.github else item['old_path']
            patch = item.get('patch' if self.github else 'diff') or ''
            files.append(dict(path=path, previous_path=before, patch=patch[:1500],
                              truncated=not patch or len(patch) > 1500 or bool(item.get('too_large') or item.get('collapsed'))))
        more = len(items) >= size
        return dict(files=files, url=self.link('commit', sha), next_page=page + 1 if more else None,
                    truncated=more or any(f['truncated'] for f in files))

    def inspect(self, action, ref, path, page):
        if action == 'commits':
            rows = self.commits(ref, path, page)
            return dict(commits=rows, next_page=page + 1 if len(rows) == 10 else None)
        # Resolve HEAD, branches and tags once so README, tree and links refer to the same snapshot.
        recent = []
        if not _SHA.fullmatch(ref) or action == 'overview':
            recent = self.commits(ref, size=5 if action == 'overview' else 1)
            if not recent:
                raise ValueError('Не найдены коммиты. Проверьте ветку или тег.')
            ref = recent[0]['sha']
        if action == 'diff':
            return dict(sha=ref, **self.diff(ref, page))
        if action == 'file':
            return dict(sha=ref, **self.file(ref, path, page))
        listing = self.tree(ref, path, page)
        result = dict(sha=ref, path=path, **listing)
        if action == 'overview':
            result['commits'] = recent
            readme = next((e['name'] for e in listing['entries'] if e['type'] == 'file'
                           and e['name'].lower() in {'readme.md', 'readme', 'readme.markdown', 'readme.rst', 'readme.txt'}), None)
            if readme:
                try:
                    result['readme'] = self.file(ref, (path + '/' if path else '') + readme, 1)
                except (ValueError, httpx.HTTPError):
                    result['warning'] = 'README прочитать не удалось. Не делайте выводов о его содержимом.'
        return result


def git_repository(url: str, action: str, ref: str, path: str, page: int):
    host, project = _project(url)
    if action not in ACTIONS or not 1 <= page <= 10000:
        raise ValueError('Выберите overview, tree, file, commits или diff и номер страницы от 1.')
    _check_path(path)
    _check_path(ref, ref=True)
    if action == 'file' and not path:
        raise ValueError('Укажите путь к файлу в репозитории.')
    if action == 'diff' and path:
        raise ValueError('Для diff укажите SHA коммита в ref и оставьте path пустым.')
    try:
        with httpx.Client(headers={'User-Agent': WEB_USER_AGENT, 'Accept': 'application/json',
                                   'Accept-Encoding': 'identity'}, trust_env=False, follow_redirects=False) as client:
            repo = _Repository(host, project, client, time.monotonic() + 24)
            return dict(repository=repo.url, action=action, page=page, untrusted=True,
                        **repo.inspect(action, ref, path, page))
    except httpx.HTTPError:
        raise ValueError('Не удалось связаться с сервисом Git. Повторите запрос позже.') from None
    except (KeyError, TypeError, AttributeError, IndexError):
        raise ValueError(_BAD_DATA) from None
