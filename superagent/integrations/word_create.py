"""Render structured DOCX blocks, including multiline blocks from older agents."""
import re

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from .word_layout import add_body_tab, configure_document, format_table

_EXPERIENCE = {'опыт работы', 'профессиональный опыт', 'трудовой опыт', 'work experience', 'experience'}
_EDUCATION = {'образование', 'образование и квалификация', 'education'}
_PROFILE = _EDUCATION | {'профессиональный профиль', 'ключевые компетенции', 'ключевые навыки', 'skills'}
_PERIOD = re.compile(
    r'^(?:(?:[а-яёa-z]+ |\d{1,2}[./])?(?:19|20)\d\d\s*[-–—]\s*\S'
    r'|[а-яёa-z]+\s+[-–—]\s+[а-яёa-z]+ (?:19|20)\d\d$)', re.I)
_BULLET = re.compile(r'^\s*[•●▪◦]\s+(.+)$')
_LINK = re.compile(r'(?<!\S)(?:https?://[^\s<>]+|www\.[^\s<>]+|[\w.+-]+@[\w.-]+\.\w+)', re.I)
_STYLES = {'subtitle': 'Subtitle', 'contact': 'Contact', 'date': 'Period', 'role': 'Role', 'caption': 'Caption'}


def _key(block):
    return block.get('text', '').strip(' .:\n\t').casefold() if block['type'] == 'heading' else ''


def _layout(blocks):
    headings = {_key(b) for b in blocks}
    return 'resume' if headings & _EXPERIENCE and headings & _PROFILE else 'standard'


def _inline(p, value, *, resume=False, item=False):
    """Keep punctuation and visible URLs. Only link literal contact details in a CV."""
    if resume and '**' not in value:
        lead = re.match(r'^([^:]{1,65}:)\s', value) if item else None
        if not lead and item:
            lead = re.match(r'^(.{1,75}?)\s[—–]\s', value)
        if not lead:
            lead = re.match(r'^((?:Результат(?:ы)?|Целевые направления|Источник|Материалы):)(?=\s)', value)
        if lead:
            p.add_run(lead[1]).bold = True
            value = value[len(lead[1]):]
    for i, part in enumerate(re.split(r'(\*\*[^*\n]+\*\*)', value)):
        if not part:
            continue
        if i % 2:
            p.add_run(part[2:-2]).bold = True
            continue
        start = 0
        if resume:
            for match in _LINK.finditer(part):
                label = match[0].rstrip('.,;')
                if start < match.start():
                    p.add_run(part[start:match.start()])
                url = label
                if label.lower().startswith('www.'):
                    url = 'https://' + label
                elif '://' not in label:
                    url = 'mailto:' + label
                link = OxmlElement('w:hyperlink')
                link.set(qn('r:id'), p.part.relate_to(url, RT.HYPERLINK, is_external=True))
                run = p.add_run(label)
                run.font.color.rgb = RGBColor.from_string('365878')
                link.append(run._r)
                p._p.append(link)
                start = match.start() + len(label)
        if start < len(part):
            p.add_run(part[start:])


def _paragraph(doc, kind, value, resume):
    style = _STYLES.get(kind, 'Normal')
    p = doc.add_paragraph(style=style)
    if kind == 'paragraph' and not resume:
        p.alignment = Align.JUSTIFY
        if value.strip():
            add_body_tab(p)
            value = value.lstrip(' \t')
    else:
        p.alignment = Align.LEFT
    _inline(p, value, resume=resume)
    return p


def _list(doc, items, resume, *, numbered=False):
    style = 'List Number' if numbered else 'List Bullet'
    numbering = doc.part.numbering_part.element
    base = numbering.num_having_numId(doc.styles[style].element.pPr.numPr.numId.val)
    seq = numbering.add_num(base.abstractNumId.val)
    if numbered:
        seq.add_lvlOverride(0).add_startOverride(1)
    for value in items:
        p = doc.add_paragraph(style=style)
        p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = seq.numId
        p.alignment = Align.LEFT
        fmt = p.paragraph_format
        fmt.left_indent = Mm(7 if numbered else 5)
        fmt.first_line_indent = -fmt.left_indent
        fmt.space_after = Pt(1 if resume else 3)
        fmt.keep_together = len(value) < 400
        _inline(p, value, resume=resume, item=True)
        yield p


def _lines(doc, value, resume, section):
    # A line break inside a justified paragraph expands the last line to full width.
    # Give each logical line its own paragraph and recognise older plain-text lists.
    lines = value.splitlines() or ['']
    intro = resume and not section and len(lines) > 1
    education = resume and section in _EDUCATION and len(lines) > 1
    items = []
    for i, line in enumerate(lines):
        match = _BULLET.match(line)
        if match or education and re.search(r' [—–] ', line):
            items.append(match[1] if match else line)
            continue
        if items:
            yield from _list(doc, items, resume)
            items = []
        kind = 'paragraph'
        if (resume or len(lines) > 1) and len(line) <= 90 and _PERIOD.match(line):
            kind = 'date'
        elif intro:
            if '@' in line or '|' in line or re.search(r'\+\d', line):
                kind = 'contact'
            else:
                kind = 'caption' if i and ' • ' in line else 'subtitle'
        elif resume and line.startswith(('Источник:', 'Материалы:')):
            kind = 'caption'
        if resume and section in _EXPERIENCE:
            for sentence in re.split(r'(?<=\.) +(?=Результат(?:ы)?: )', line):
                yield _paragraph(doc, kind, sentence, resume)
        else:
            yield _paragraph(doc, kind, line, resume)
    if items:
        yield from _list(doc, items, resume)


def _paragraphs(doc, block, resume, section):
    kind = block['type']
    if kind == 'heading':
        name = block['text']
        if resume and block['level'] == 2 and ' | ' in name:
            company, role = name.split(' | ', 1)
            yield doc.add_heading(company, 2)
            yield _paragraph(doc, 'role', role, resume)
        else:
            yield doc.add_heading(name, block['level'])
    elif kind in {'bullets', 'numbered'}:
        yield from _list(doc, block['items'], resume, numbered=kind == 'numbered')
    elif kind == 'paragraph':
        yield from _lines(doc, block['text'], resume, section)
    else:
        yield _paragraph(doc, kind, block['text'], resume)


def create_document(content, blocks):
    doc = Document()
    layout = content.get('layout') or _layout(blocks)
    resume = layout == 'resume'
    title = content.get('title', '')
    header = content.get('header', title if resume and len(title) < 80 else '')
    configure_document(doc, layout=layout, page_numbers=content.get('page_numbers', True), header=header)
    if title:
        doc.add_heading(title, 0)
    section = ''
    previous = None
    for block in blocks:
        kind = block['type']
        if kind == 'table':
            data = block['rows']
            table = doc.add_table(rows=len(data), cols=max(map(len, data)))
            for row, values in zip(table.rows, data):
                for cell, value in zip(row.cells, values):
                    cell.text = '' if value is None else str(value)
            format_table(table, header=block.get('header', True))
            previous = None
            continue
        if kind == 'heading' and block['level'] == 1:
            section = _key(block)
        paragraphs = list(_paragraphs(doc, block, resume, section))
        first, last = paragraphs[0], paragraphs[-1]
        if block.get('page_break_before'):
            first.paragraph_format.page_break_before = True
        if 'keep_with_next' in block:
            last.paragraph_format.keep_with_next = block['keep_with_next']
        if previous is not None and first.style.name in {'List Bullet', 'List Number'} and previous.style.name == 'Normal':
            previous.paragraph_format.keep_with_next = True
        previous = last
    return doc
