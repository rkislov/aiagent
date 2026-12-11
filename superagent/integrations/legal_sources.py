"""Read published Russian court acts at recognized public source URLs."""

import http.client
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import re
import socket
import ssl
from tempfile import TemporaryDirectory
import time
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from .document_import import _run, _stage_input
from .web_read import WEB_USER_AGENT, public_address


SOURCES = {'vsrf': 'Верховный Суд РФ', 'kad': 'КАД и Банк решений арбитражных судов'}
COURT_HOSTS = {'vsrf.ru': 'vsrf', 'www.vsrf.ru': 'vsrf', 'kad.arbitr.ru': 'kad', 'ras.arbitr.ru': 'kad'}
GUID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
VS_PDF = re.compile(r'/lk/practice/stor_pdf(?:_ec)?/[0-9]+/?', re.I)
VS_PUBLICATION = re.compile(r'/(?:documents/(?:all|own)/[0-9]+|files/[0-9]+)/?', re.I)
KAD_CARD = re.compile(r'/Card/' + GUID + r'/?', re.I)
KAD_PDF = re.compile(rf'/(?:Document/Pdf|Kad/PdfDocument)/{GUID}/{GUID}/[^/]+\.pdf', re.I)
MAX_RESPONSE = 12 * 1024 * 1024
MAX_HTML = 1_500_000
MAX_PDF_PAGES = 60


def court_url(value):
    """Return a canonical act or card URL, its source, and its route type."""
    if len(value) > 1600 or any(c.isspace() or ord(c) < 32 or c == '\\' for c in value):
        raise ValueError('Некорректная ссылка на судебный акт')
    parsed = urlsplit(value)
    host = parsed.hostname
    source = COURT_HOSTS.get(host)
    if (parsed.scheme not in ('http', 'https') or not source or parsed.username is not None
            or parsed.port not in (None, 443 if parsed.scheme == 'https' else 80)):
        raise ValueError('Используйте ссылку на акт Верховного Суда, КАД или Банка решений арбитражных судов')
    path = unquote(parsed.path)
    if any(ord(c) < 32 or c == '\\' for c in path):
        raise ValueError('Некорректная ссылка на судебный акт')
    if source == 'vsrf' and VS_PDF.fullmatch(path):
        kind = 'pdf'
    elif source == 'vsrf' and VS_PUBLICATION.fullmatch(path):
        kind = 'publication'
    elif source == 'kad' and KAD_CARD.fullmatch(path):
        kind = 'card'
    elif source == 'kad' and KAD_PDF.fullmatch(path):
        kind = 'pdf'
    else:
        raise ValueError('Нужна прямая ссылка на акт либо карточку арбитражного дела')
    return urlunsplit(('https', host, quote(path, safe='/-_.~'), '', '')), source, kind


class CourtHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.parts = []
        self.depth = 0
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'a' and values.get('href') and len(self.links) < 5000:
            self.links.append(values['href'])
        if tag in ('script', 'style', 'noscript'):
            self.hidden = True
        if tag in ('article', 'main'):
            self.depth += 1
        if self.depth and tag in ('p', 'div', 'br', 'li', 'h1', 'h2'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'noscript'):
            self.hidden = False
        if tag in ('article', 'main'):
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if self.depth and not self.hidden:
            self.parts.append(data)


def fetch(url):
    source = court_url(url)[1]
    deadline = time.monotonic() + 12
    for _ in range(3):
        url, actual, _ = court_url(url)
        if actual != source:
            raise ValueError('Судебный источник перенаправил запрос за пределы своего сайта')
        parsed = urlsplit(url)
        timeout = min(7, deadline - time.monotonic())
        if timeout <= 0:
            break
        connection = http.client.HTTPConnection(parsed.hostname, 443, timeout=timeout)
        try:
            address = public_address(parsed.hostname, 443)
            connection.sock = socket.create_connection((address, 443), timeout=timeout)
            connection.sock = ssl.create_default_context().wrap_socket(connection.sock, server_hostname=parsed.hostname)
            connection.request('GET', parsed.path, headers={
                'Host': parsed.hostname, 'User-Agent': WEB_USER_AGENT, 'Accept-Encoding': 'identity', 'Connection': 'close',
            })
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308) and response.getheader('Location'):
                url = urljoin(url, response.getheader('Location'))
                continue
            if response.status != 200:
                raise ValueError(f'Сайт суда ответил HTTP {response.status}')
            media_type = response.headers.get_content_type()
            limit = MAX_HTML if media_type == 'text/html' else MAX_RESPONSE
            raw = bytearray()
            while len(raw) <= limit and time.monotonic() < deadline:
                chunk = response.read1(min(65536, limit + 1 - len(raw)))
                if not chunk:
                    return url, media_type, bytes(raw), response.headers.get_content_charset() or 'utf-8'
                raw.extend(chunk)
            if len(raw) > limit:
                raise ValueError('Опубликованный файл превышает лимит чтения')
            break
        finally:
            connection.close()
    raise ValueError('Сайт суда не отдал документ за отведённое время')


def pdf_pages(raw):
    with TemporaryDirectory(prefix='aiagent-court-pdf-') as draft:
        work = Path(draft).resolve()
        source = _stage_input(BytesIO(raw), 'pdf', work)
        text = _run('pdftotext', ['-layout', '-enc', 'UTF-8', '-l', str(MAX_PDF_PAGES), str(source), '-'], work, 15)
    return [(number, page) for number, page in enumerate(text.split('\f'), 1) if page.strip()]


def read_court_url(url):
    """Return pages or official document links. Card text is never quote evidence."""
    url, source, kind = court_url(url)
    try:
        try:
            final, media_type, raw, charset = fetch(url)
        except (TimeoutError, http.client.RemoteDisconnected):
            final, media_type, raw, charset = fetch(url)
        final, _, final_kind = court_url(final)
        if raw.startswith(b'%PDF-') and final_kind != 'card':
            pages = pdf_pages(raw)
            if pages:
                return final, pages, []
            raise ValueError('В PDF нет читаемого текстового слоя')
        if source == 'kad' and media_type == 'text/html' and b'captcha' in raw[:24576].lower():
            raise ValueError('КАД запросил проверку браузера. Можно сверить цитату по загруженному PDF.')
        if media_type != 'text/html' or kind == 'pdf':
            raise ValueError('Сайт не выдал опубликованный текст акта')
        parser = CourtHTML()
        parser.feed(raw.decode(charset, errors='replace'))
    except (OSError, http.client.HTTPException, LookupError):
        raise ValueError('Сайт суда не ответил или соединение прервано') from None
    links = []
    for value in parser.links:
        try:
            href, child_source, route = court_url(urljoin(final, value))
        except ValueError:
            continue
        if href != final and child_source == source and route != 'card':
            links.append(href)
    if links:
        return final, [], list(dict.fromkeys(links))[:3]
    text = ''.join(parser.parts)
    if final_kind == 'publication' and len(text) >= 450 and re.search(
            r'постановление|определение|обзор судебной практики|решение верховного суда', text, re.I):
        return final, [(None, text)], []
    raise ValueError('Страница не предоставила доступный текст акта')
