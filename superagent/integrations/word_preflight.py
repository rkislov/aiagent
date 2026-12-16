"""Last pass over Word exports. Never use a converter's DOCX as the result."""
import io
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from xml.etree.ElementTree import ParseError

from defusedxml.ElementTree import fromstring
from docx import Document
from docx.shared import Mm, Pt
from docx.text.paragraph import Paragraph

from . import document_import
from .word_links import polish_links

_LOG = logging.getLogger(__name__)
_CLOSING = re.compile(r'^(?:с уважением\b|подпись\b|исполнитель:|дата:|yours sincerely\b|sincerely,)', re.I)
_SOURCE = re.compile(r'^(?:источник[и]?|материалы|примечание|source[s]?)\s*:', re.I)


def _keep_after(p):
    # A caller's explicit keep_with_next=False must win over the heuristic.
    if p.paragraph_format.keep_with_next is None:
        p.paragraph_format.keep_with_next = True


def _flow(paragraphs, resume):
    """Apply native pagination hints. Stop groups at tables and manual breaks."""
    previous = None
    for p in paragraphs:
        style = getattr(p.style, 'name', '')
        text = p.text.strip()
        fmt = p.paragraph_format
        if not text or fmt.page_break_before or (previous is not None and
                                                 previous._p.getnext() is not p._p):
            previous = None
        if not text:
            continue
        if fmt.widow_control is None:
            fmt.widow_control = True
        heading = style.startswith('Heading ') or style in {'Title', 'Subtitle', 'Role', 'Period'}
        if heading:
            _keep_after(p)
        if fmt.keep_together is None and (heading or (len(text) <= 235 and text.count('\n') <= 3)):
            fmt.keep_together = True
        if previous is not None:
            prior = previous.text.strip()
            lead = len(prior) <= 180 and prior.endswith(':')
            closing = _CLOSING.match(text) or _SOURCE.match(text)
            outcome = resume and text.casefold().startswith(('результат:', 'результаты:'))
            if (lead or closing or outcome) and len(prior) + len(text) <= 750:
                _keep_after(previous)
            if _CLOSING.match(prior) and len(text) <= 140:
                _keep_after(previous)
            # Avoid a solitary final list item, without chaining an entire long list.
            if style.startswith('List ') and previous._p.style == p._p.style:
                following = p._p.getnext()
                if (following is None or getattr(following, 'style', None) != p._p.style) and len(prior) + len(text) <= 450:
                    _keep_after(previous)
        previous = p


def _serialize(document):
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


@dataclass(frozen=True)
class Page:
    rows: int
    end: float  # Bottom of the last line relative to the page height, without page furniture.


def _parse_pages(markup):
    pages = []
    for number, page in enumerate(fromstring(markup).iterfind('.//{*}page'), 1):
        height = float(page.get('height', '0'))
        if height <= 0:
            raise ValueError('Не удалось определить высоту страницы')
        rows = set()
        bottom = 0
        for line in page.iterfind('.//{*}line'):
            end = float(line.get('yMax', '0')) / height
            # The generated header and footer are 8 mm from the page edge.
            if end < .05 or (end > .95 and ''.join(line.itertext()).strip() == str(number)):
                continue
            rows.add(round(end * height))
            bottom = max(bottom, end)
        pages.append(Page(len(rows), bottom))
    if not pages:
        raise ValueError('Не удалось определить границы страниц')
    return pages


def _pages(data, deadline):
    """Measure real page boundaries with the same offline sandbox as PDF export."""
    pdf = document_import.export_pdf('docx', io.BytesIO(data), timeout=deadline - monotonic())
    with TemporaryDirectory(prefix='aiagent-pagination-') as tmp:
        work = Path(tmp).resolve()
        source = work / 'layout.pdf'
        source.write_bytes(pdf)
        markup = document_import._run('pdftotext', ['-bbox-layout', '-enc', 'UTF-8', str(source), '-'],
                                      work, min(5, deadline - monotonic()))
    return _parse_pages(markup)


def _short_pages(pages):
    # A forced new section can also leave a nearly empty page in the middle.
    return sum(page.rows <= 12 and page.end < .28 for page in pages[1:])


def _crowded(pages):
    # Leave about two lines of slack for font substitutions on another computer.
    return pages[-1].end > .9


def _compact(document, layout, *, margins):
    """Only templates created by us. Never shrink fonts, images or custom page breaks."""
    styles = document.styles
    normal = styles['Normal'].paragraph_format
    normal.line_spacing = 1.0 if layout == 'resume' else 1.04
    normal.space_after = Pt(2 if layout == 'resume' else 4)
    for name in ('Heading 1', 'Heading 2', 'Heading 3', 'Period'):
        fmt = styles[name].paragraph_format
        for key in ('space_before', 'space_after'):
            value = getattr(fmt, key)
            if value and value.pt > 2:
                setattr(fmt, key, Pt(value.pt - 1))
    if margins:
        section = document.sections[0]
        inset = Mm(16 if layout != 'standard' else 18)
        section.left_margin = section.right_margin = inset
        section.top_margin = section.bottom_margin = inset


def _group_tail(document):
    """If the last lines cannot be moved up, keep a short ending together instead."""
    group = []
    size = 0
    for p in reversed(document.paragraphs[-8:]):
        if (p.paragraph_format.page_break_before or p.paragraph_format.keep_with_next is False
                or (group and p._p.getnext() is not group[-1]._p)):
            break
        size += len(p.text)
        if size > 820:
            break
        group.append(p)
        if p.style.name.startswith('Heading ') or size >= 650:
            break
    if len(group) < 2:
        return False
    for p in group[1:]:
        _keep_after(p)
    return True


def _measure_and_fit(document, original, layout):
    # Share a time budget across the preview and optional retries. Return exactly
    # the bytes that were checked. No temporary PDF is published.
    deadline = monotonic() + 16
    pages = _pages(original, deadline)
    short = _short_pages(pages)
    _LOG.info('Word layout: pages=%d short=%d template=%s', len(pages), short, layout is None)
    if (layout is None or len(document.sections) != 1 or document.inline_shapes
            or not (short or _crowded(pages))):
        return original
    best, count = original, len(pages)
    for attempt in ('spacing', 'margins', 'group'):
        if monotonic() >= deadline:
            break
        # Never compound the adjustments. All candidates use native Word styles.
        candidate = Document(io.BytesIO(original))
        if attempt == 'group':
            if not short or best is not original or not _group_tail(candidate):
                break
        else:
            _compact(candidate, layout, margins=attempt == 'margins')
        data = _serialize(candidate)
        try:
            after = _pages(data, deadline)
        except (OSError, ValueError, ParseError):
            break
        if len(after) > count or not all(p.rows for p in after):
            continue
        if short:
            if _short_pages(after) >= short:
                continue
        elif _short_pages(after) or _crowded(after):
            continue
        if len(after) < len(pages) or not _crowded(after):
            _LOG.info('Word layout: %s, %d pages to %d', attempt, len(pages), len(after))
            best, count = data, len(after)
            if not _crowded(after):
                break
    return best


def save_word(document, *, layout=None, appended=None, measure=True):
    """Serialize a new export, or inspect a template without restyling existing content.

    Only new content receives links and grouping. In particular a redline's quoted
    text, revision boundaries, anchors and existing links must remain literal.
    """
    if layout is not None:
        polish_links(document)
        _flow(document.paragraphs, layout == 'resume')
    elif appended:
        polish_links(document, paragraphs=appended)
        _flow([Paragraph(p, document) for p in appended], False)
    original = _serialize(document)
    if not measure:
        return original
    try:
        return _measure_and_fit(document, original, layout)
    except (OSError, ValueError, ParseError) as error:
        # Missing tools, converter timeout or busy PDF slots must not suppress a
        # usable file. Do not log filenames, text, URLs or document contents.
        _LOG.info('Word layout: structural checks only (%s)', type(error).__name__)
        return original
