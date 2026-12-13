"""Read-only search and source verification through the Garant Connect API."""

import json
import re
from typing import Literal
from urllib.parse import unquote, urlsplit

import httpx
from pydantic import Field

from superagent.gateway.models import StrictModel
from .web_read import Text

GARANT_API = 'https://api.garant.ru/v2'
GARANT_TOOLS = ('garant_search', 'garant_info', 'garant_excerpt')
GARANT_SITE = 'https://internet.garant.ru'
GARANT_WEB_ORIGINS = {GARANT_SITE, 'https://d.garant.ru'}
_DOCUMENT_ROOT = 'https://d.garant.ru/#/document/'
_MAX_RESPONSE = 1_000_000
_BLOCK_TAGS = {'p', 'div', 'br', 'li', 'blockquote', 'tr', 'td', 'th', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
_ERRORS = {
    400: 'ГАРАНТ не принял запрос. Уточните поисковую фразу или реквизиты документа.',
    401: 'ГАРАНТ отклонил API-токен. Проверьте его на вкладке «Источники».',
    403: 'Токен ГАРАНТа не даёт доступа к этому методу или документу.',
    404: 'ГАРАНТ не нашёл документ или фрагмент.',
    423: 'Достигнут лимит вызовов этого метода ГАРАНТа.',
    429: 'ГАРАНТ ограничил частоту запросов. Повторите позже.',
}


def _request(config, method, path, payload=None):
    if config.auth_mode == 'browser':
        raise ValueError('Откройте веб-диалог aiagent в Chrome для доступа к интернет-версии ГАРАНТа.')
    key = config.key()
    if not config.enabled or not key:
        raise ValueError('Включите ГАРАНТ и сохраните токен «Гарант Коннект» в разделе «Подключения → Источники».')
    if not re.fullmatch(r'[!-~]{1,4096}', key):
        raise ValueError('В настройках ГАРАНТа укажите только API-токен без префикса Bearer.')
    headers = {'Authorization': f'Bearer {key}', 'Accept': 'application/json', 'Content-Type': 'application/json'}
    try:
        with httpx.Client(timeout=12, trust_env=False, follow_redirects=False) as client:
            with client.stream(method, GARANT_API + path, headers=headers, json=payload) as response:
                status = response.status_code
                if status != 200:
                    raise ValueError(_ERRORS.get(status, f'ГАРАНТ вернул HTTP {status}. Повторите запрос позже.'))
                data = bytearray()
                for chunk in response.iter_bytes():
                    if len(chunk) > _MAX_RESPONSE - len(data):
                        raise ValueError('Ответ ГАРАНТа превышает допустимый размер.')
                    data.extend(chunk)
        document = json.loads(data)
    except (httpx.HTTPError, UnicodeError, json.JSONDecodeError):
        raise ValueError('Не удалось получить ответ от API ГАРАНТа. Проверьте доступность сервиса.') from None
    if not isinstance(document, dict):
        raise ValueError('ГАРАНТ вернул неожиданный формат ответа.')
    return document


def _query(value):
    result = ' '.join(value.split())
    if not result or len(result.encode()) > 16_384:
        raise ValueError('Укажите поисковую фразу до 16 КиБ.')
    return result


def _topic(value):
    if type(value) is not int or not 1 <= value <= 2**53 - 1:
        raise ValueError('Нужен номер документа из результатов поиска ГАРАНТа.')
    return value


def browser_request(skill, payload):
    if skill == 'garant_search':
        query = _query(payload['query'])
        if len(query) > 300 or not 1 <= payload['limit'] <= 10:
            raise ValueError('Поиск в браузере принимает до 300 знаков и от 1 до 10 результатов.')
        return {'action': 'search', 'query': query, 'limit': payload['limit']}
    request = {'action': 'info' if skill == 'garant_info' else 'excerpt', 'topic': _topic(payload['topic'])}
    if skill == 'garant_excerpt':
        query = _query(payload['query'])
        if len(query) > 300:
            raise ValueError('Описание фрагмента должно быть не длиннее 300 знаков.')
        request['query'] = query
    return request


class BrowserDocument(StrictModel):
    url: str = Field(max_length=350)
    title: str = Field(min_length=1, max_length=1000)
    revision: str = Field(default='', max_length=240)
    text: str = Field(default='', max_length=14000)

    def source(self):
        parts = urlsplit(self.url)
        route = unquote(parts.fragment)
        match = re.fullmatch(r'/document/([1-9]\d{0,15})(/(?:entry|paragraph)/\d{1,16})?(?::\d+)?', route)
        if f'{parts.scheme}://{parts.netloc}' not in GARANT_WEB_ORIGINS or parts.path not in ('', '/') or not match or parts.query:
            raise ValueError('Ожидалась прямая ссылка на документ интернет-версии ГАРАНТа.')
        topic = _topic(int(match[1]))
        return {'topic': topic, 'url': GARANT_SITE + '/#/document/' + match[1] + (match[2] or ''),
                'title': self.title.strip(), 'revision': self.revision.strip()}


class BrowserResult(StrictModel):
    kind: Literal['results', 'document']
    documents: list[BrowserDocument] = Field(max_length=10)

    def for_request(self, request):
        result = {'source': 'ГАРАНТ', 'access': 'browser', 'untrusted': True}
        action = request['action']
        if action == 'search':
            if self.kind != 'results':
                raise ValueError('Ожидался результат поиска ГАРАНТа.')
            return {**result, 'query': request['query'],
                    'results': [document.source() for document in self.documents[:request['limit']]]}
        if self.kind != 'document' or len(self.documents) != 1:
            raise ValueError('Ожидался один открытый документ ГАРАНТа.')
        document = self.documents[0]
        source = document.source()
        if source['topic'] != request['topic']:
            raise ValueError('Открыт другой документ ГАРАНТа.')
        if action == 'excerpt' and not document.text.strip():
            raise ValueError('ГАРАНТ не показал искомый фрагмент.')
        return {**result, **source, 'text': document.text.strip(),
                'scope': 'Фрагмент, доступный в открытой вкладке Chrome.'}


def _rows(data, key):
    rows = data.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError('ГАРАНТ вернул неожиданный формат ответа.')
    return rows


def _label(data, key):
    value = data.get(key)
    return ' '.join(value.split())[:1000] if isinstance(value, str) else ''


def _strings(data, key):
    values = data.get(key)
    return [value[:250] for value in values[:12] if isinstance(value, str)] if isinstance(values, list) else []


class _ExcerptText(Text):
    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if not self.hidden and tag in _BLOCK_TAGS:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if not self.hidden and tag in _BLOCK_TAGS:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def search(config, query, limit):
    if not 1 <= limit <= 10:
        raise ValueError('Выберите от 1 до 10 результатов.')
    query = _query(query)
    data = _request(config, 'POST', '/search', {
        'text': query, 'env': 'internet', 'sort': 0, 'sortOrder': 0, 'page': 1,
    })
    results = []
    for row in _rows(data, 'documents')[:limit]:
        topic = _topic(row.get('topic'))
        relative = row.get('url')
        url = _DOCUMENT_ROOT + str(topic)
        if isinstance(relative, str) and re.fullmatch(rf'/#/document/{topic}/(?:entry|paragraph)/\d{{1,16}}', relative):
            url = 'https://d.garant.ru' + relative
        results.append({'topic': topic, 'title': _label(row, 'name'), 'url': url})
    return {'source': 'ГАРАНТ', 'query': query, 'results': results, 'untrusted': True}


def document_info(config, topic):
    topic = _topic(topic)
    data = _request(config, 'GET', f'/topic/{topic}')
    return {'source': 'ГАРАНТ', 'topic': topic, 'url': _DOCUMENT_ROOT + str(topic),
            'title': _label(data, 'name'), 'status': _label(data, 'status'), 'active': _label(data, 'active'),
            'dates': _strings(data, 'date'), 'number': _strings(data, 'number'),
            'type': _strings(data, 'type'), 'kind': _strings(data, 'kind'),
            'amendment_dates': _strings(data, 'chdate'), 'untrusted': True}


def excerpt(config, topic, query):
    topic = _topic(topic)
    query = _query(query)
    snippets = _rows(_request(config, 'POST', '/snippets', {'topic': topic, 'text': query}), 'snippets')
    if not snippets:
        return {'source': 'ГАРАНТ', 'topic': topic, 'url': _DOCUMENT_ROOT + str(topic),
                'text': '', 'untrusted': True}
    # The API returns snippets in document order, not relevance order.
    def relevance(snippet):
        try:
            return min(1., max(0., float(snippet.get('relevance', 0))))
        except (ValueError, TypeError):
            return 0.
    entry = max(snippets, key=relevance).get('entry')
    if type(entry) is not int or not 0 <= entry <= 2**53 - 1:
        raise ValueError('ГАРАНТ не вернул номер фрагмента.')
    block = _request(config, 'GET', f'/topic/{topic}/entry/{entry}/html')
    if not isinstance(block.get('text'), str):
        raise ValueError('ГАРАНТ не вернул текст фрагмента.')
    parser = _ExcerptText()
    parser.feed(block['text'])
    parser.close()
    text = '\n'.join(line for raw in ''.join(parser.parts).split('\n') if (line := ' '.join(raw.split())))
    return {'source': 'ГАРАНТ', 'topic': topic, 'entry': entry, 'title': _label(block, 'title'),
            'url': _DOCUMENT_ROOT + f'{topic}/entry/{entry}', 'text': text[:14000],
            'truncated': len(text) > 14000, 'untrusted': True}
