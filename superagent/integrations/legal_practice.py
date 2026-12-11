"""Find published court acts and build a report from checked text."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
import re
from unicodedata import normalize
from zoneinfo import ZoneInfo
from typing import Annotated

import httpx
from pydantic import Field, StringConstraints, field_validator, model_validator

from superagent.gateway.models import StrictModel
from .legal_sources import MAX_PDF_PAGES, MAX_RESPONSE, SOURCES, court_url, pdf_pages, read_court_url


SEARCH_DOMAINS = {'vsrf': ('vsrf.ru',), 'kad': ('kad.arbitr.ru', 'ras.arbitr.ru')}
SOURCE_INDEX = {'vsrf': 'https://vsrf.ru/documents/', 'kad': 'https://kad.arbitr.ru/'}
MAX_CANDIDATES = 4
MAX_QUOTES = 3
WORD = re.compile(r'[а-яё]{4,}|[0-9]{2,}', re.I)
FILLERS = {'подобрать', 'подбери', 'поиск', 'практика', 'практику', 'судебная', 'судебную',
           'решение', 'решения', 'судебных', 'спора', 'делам', 'судом'}


class PracticeCopy(StrictModel):
    file_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    url: str = Field(max_length=1600)

    @field_validator('url')
    @classmethod
    def validate_url(cls, value):
        return court_url(value)[0]


class PracticeBrowserText(StrictModel):
    url: str = Field(max_length=1600)
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=30, max_length=300_000)]
    pages: int | None = Field(default=None, ge=1, le=2000)

    @field_validator('url')
    @classmethod
    def validate_url(cls, value):
        url, source, kind = court_url(value)
        if (source, kind) != ('kad', 'pdf'):
            raise ValueError('Укажите ссылку на судебный акт КАД')
        return url


class PracticeRequest(StrictModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=350)]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ''
    links: list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=1600)]] = Field(default_factory=list, max_length=3)
    uploaded_copy: PracticeCopy | None = None
    browser_text: PracticeBrowserText | None = None
    specific_act: bool = False

    @field_validator('links')
    @classmethod
    def validate_links(cls, links):
        return list(dict.fromkeys(court_url(link)[0] for link in links))

    @model_validator(mode='after')
    def validate_specific_act(self):
        if self.browser_text and (not self.specific_act or self.uploaded_copy or self.links):
            raise ValueError('Текст из Chrome можно использовать для одного выбранного акта')
        if self.specific_act and not self.browser_text:
            if not self.uploaded_copy or court_url(self.uploaded_copy.url)[1:] != ('kad', 'pdf'):
                raise ValueError('Для чтения выбранного акта нужен его PDF или текст из Chrome')
        return self


def uses_legal_practice(agent):
    return bool(agent and (agent.template_id == 'lawyer_rf' or agent.name == 'lawyer_rf'
                           or agent.name.startswith('lawyer_') or re.search(r'\bюрист\b', agent.title or '', re.I)))


@dataclass
class Evidence:
    url: str
    page: int | None
    quote: str
    heading: str
    score: int
    copy: bool = False


def _text(value):
    return ' '.join(normalize('NFC', value).split())


def _terms(value):
    return {word[:6] for word in WORD.findall(value.lower().replace('ё', 'е')) if word not in FILLERS}


def _act_heading(pages):
    head = _text(pages[0][1])[:900]
    refs = re.findall(r'(?<![А-ЯA-Z0-9])(?:[АA][0-9]{1,3}-[0-9]+/[0-9]{2,4}|[0-9]{2,3}-[А-Я]{2,5}[0-9]{2}-[0-9]+)', head)
    date = re.search(r'\b(?:[0-3]?\d\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+20\d\d|[0-3]\d\.[01]\d\.20\d\d)\b', head, re.I)
    parts = [refs[0] if refs else '', date[0] if date else '']
    return ', '.join(part for part in parts if part) or 'Опубликованный судебный акт'


def evidence(url, pages, query, proposed):
    terms = _terms(query)
    checked = _text(proposed)
    best = None
    heading = _act_heading(pages)
    for page, source in pages:
        text = _text(source)
        if checked and checked in text:
            return Evidence(url, page, checked, heading, 1000)
        if checked:
            continue
        for sentence in re.split(r'(?<=[.!?;])\s+(?=[А-ЯЁ«])', text):
            if not 50 <= len(sentence) <= 460:
                continue
            score = len(terms & _terms(sentence))
            if score and (best is None or score > best.score):
                best = Evidence(url, page, sentence, heading, score)
    return best


def _discover(hub, source, query):
    config = hub.config.connections.search
    if not config.enabled:
        return [], 'Веб-поиск не настроен. Проверяются только введённые ссылки.'
    found = []
    errors = 0
    for domain in SEARCH_DOMAINS[source]:
        try:
            result = hub.web_search(config, {'query': f'site:{domain} {query}', 'limit': 10})
        except (httpx.HTTPError, ValueError, OSError):
            errors += 1
            continue
        for entry in result['results']:
            try:
                url, actual, _ = court_url(entry['url'])
            except (TypeError, ValueError):
                continue
            if actual == source and url not in found:
                found.append(url)
        if len(found) >= MAX_CANDIDATES:
            break
    if found:
        return found[:MAX_CANDIDATES], 'Поисковый сервис вернул ссылки на официальные ресурсы.'
    if errors:
        return [], 'Поисковый сервис ответил ошибкой или истёк срок ожидания.'
    return [], 'В поисковой выдаче нет прямых ссылок на акты или карточки дел по запросу.'


def _inspect(url, query, proposed, cancelled):
    examined = []
    hits = []
    pending = [url]
    seen = set()
    while pending and len(seen) < 3 and not cancelled():
        next_url = pending.pop(0)
        if next_url in seen:
            continue
        seen.add(next_url)
        try:
            final, pages, links = read_court_url(next_url)
        except ValueError as exc:
            examined.append((next_url, str(exc)))
            continue
        if links:
            pending.extend(links)
        if pages:
            match = evidence(final, pages, query, proposed)
            if match:
                hits.append(match)
            elif proposed:
                examined.append((final, 'В доступном тексте точное совпадение цитаты не найдено.'))
            else:
                examined.append((final, 'В доступном тексте не найден короткий фрагмент по словам запроса.'))
    return hits, examined


def find_candidates(hub, query):
    with ThreadPoolExecutor(max_workers=2) as executor:
        tasks = {source: executor.submit(_discover, hub, source, query) for source in SOURCES}
        return {source: future.result() for source, future in tasks.items()}


def check_candidates(candidates, draft, cancelled):
    requested = set(draft.links)
    urls = list(dict.fromkeys([*draft.links, *(url for found, _ in candidates.values() for url in found)]))
    with ThreadPoolExecutor(max_workers=6) as executor:
        tasks = [executor.submit(_inspect, url, draft.query, draft.quote, cancelled) for url in urls]
        hits, examined = {}, {}
        for url, task in zip(urls, tasks):
            citations, notes = task.result()
            for item in citations:
                hits.setdefault(item.url, (item, url in requested))
            for link, reason in notes:
                examined.setdefault(link, reason)
    ordered = []
    for source in SOURCES:
        available = [(item, explicit) for item, explicit in hits.values() if court_url(item.url)[1] == source]
        available.sort(key=lambda hit: (not hit[1], -hit[0].score))
        ordered.extend(item for item, _ in available[:MAX_QUOTES])
    return ordered, {url: reason for url, reason in examined.items() if url not in hits}


def check_copy(store, draft):
    copy = draft.uploaded_copy
    with store.open(copy.file_id) as (info, stream):
        if info['extension'] != 'pdf' or info['size'] > MAX_RESPONSE:
            raise ValueError('Для сверки по копии нужен PDF до 12 МиБ')
        pages = pdf_pages(stream.read())
    if not pages:
        return None, 'В загруженной копии нет читаемого текстового слоя.'
    match = evidence(copy.url, pages, draft.query, draft.quote)
    if match:
        match.copy = True
        return match, ''
    return None, 'В загруженной копии совпадение не найдено.'


def _escape(value):
    return re.sub(r'([\\`*_{}\[\]<>#!|&~+.\-])', r'\\\1', _text(value))


def report(draft, candidates, verified, unverified):
    checked_at = datetime.now(ZoneInfo('Europe/Moscow')).strftime('%d.%m.%Y %H:%M МСК')
    parts = ['# Судебный акт КАД' if draft.specific_act else '# Подборка судебной практики',
             f'Дата проверки {checked_at}', f'**Запрос.** {_escape(draft.query)}']
    if draft.quote:
        if draft.browser_text and verified:
            parts.append('Точное совпадение цитаты найдено в тексте из вкладки Chrome.')
        elif any(not entry.copy for entry in verified):
            parts.append('Точное совпадение введённой цитаты найдено в опубликованном акте.')
        elif verified:
            parts.append('Точное совпадение введённой цитаты найдено в загруженной копии.')
        else:
            parts.append('Точное совпадение введённой цитаты не найдено в прочитанных текстах.')
        if verified:
            parts.append('Совпадение учитывает переносы строк и пробелы. Смысл и применимость цитаты требуют отдельной оценки.')
    for source, label in SOURCES.items():
        if draft.specific_act and source != 'kad':
            continue
        parts += [f'## {label}', candidates[source][1]]
        found = [entry for entry in verified if court_url(entry.url)[1] == source]
        if not found:
            parts.append(f'Подтверждённых цитат по этому источнику нет. [Открыть официальный сайт]({SOURCE_INDEX[source]})')
        for item in found:
            page = f', стр. {item.page}' if item.page else ''
            href = item.url + (f'#page={item.page}' if item.page and not item.copy else '')
            if draft.browser_text:
                parts.append(f'**{_escape(item.heading)}.** Сверено по переданному тексту из Chrome. [Открыть акт в КАД]({href})')
            elif item.copy:
                parts.append(f'**{_escape(item.heading)}{page}.** Сверено по загруженной копии. [Указанная ссылка на акт]({href})')
            else:
                parts.append(f'**{_escape(item.heading)}{page}.** [Текст акта]({href})')
            parts.append(f'> {_escape(item.quote)}')
    if unverified:
        parts.append('## Проверено без подтверждения цитаты')
        for index, (url, reason) in enumerate(unverified.items(), 1):
            parts.append(f'- [Источник {index}]({url}) — {_escape(reason)}')
    if draft.browser_text:
        if draft.browser_text.pages:
            parts.append(f'Chrome передал текст со всех страниц документа. Обработано страниц — {draft.browser_text.pages}.')
        else:
            parts.append('Проверен текст, переданный из открытой вкладки. Нумерация страниц и полнота текста отдельно не проверялись.')
    else:
        parts.append(f'Проверен текстовый слой первых {MAX_PDF_PAGES} страниц PDF. '
                     'Подборка фиксирует найденные фрагменты. Применимость к спору и дальнейшее обжалование проверяются отдельно.')
    return '\n\n'.join(parts)
