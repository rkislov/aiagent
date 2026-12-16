"""Turn a saved Markdown answer into a standalone, editable Word document."""

import re

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from .document_sources import SOURCE_URL
from .word_intent import infer_document_layout, is_period
from .word_layout import add_body_tab, configure_document, format_table


MAX_REPORT_LENGTH = 500_000
_XML_INVALID = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def _inline(paragraph, nodes, *, bold=False, italic=False, strike=False, link=None, illustration=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    for node in nodes:
        kind = node.type
        if kind == 'image' and illustration is not None and illustration(paragraph, node):
            continue
        if kind in {'text', 'code_inline', 'image', 'hardbreak', 'softbreak'}:
            # Word stretches even a short line before a manual break when justified.
            if kind == 'hardbreak' and paragraph.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            if kind == 'softbreak':
                value = '\n' if paragraph.style.name == 'Contact' else ' '
            else:
                value = '\n' if kind == 'hardbreak' else node.content
            run = paragraph.add_run(value)
            if bold: run.bold = True
            if italic: run.italic = True
            if strike: run.font.strike = True
            if kind == 'code_inline': run.font.name = 'Courier New'
            if link is not None:
                run.underline = True
                run.font.color.rgb = RGBColor.from_string('214F76')
                link.append(run._r)
            continue
        if kind == 'link':
            href = node.attrGet('href') or ''
            if href.startswith(('https://', 'http://', 'mailto:')):
                link_element = OxmlElement('w:hyperlink')
                link_element.set(qn('r:id'), paragraph.part.relate_to(href, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
                paragraph._p.append(link_element)
            else:
                link_element = None
            _inline(paragraph, node.children, bold=bold, italic=italic, strike=strike, link=link_element,
                    illustration=illustration)
        elif node.children:
            _inline(paragraph, node.children, bold=bold or kind == 'strong', italic=italic or kind == 'em',
                    strike=strike or kind == 's', link=link, illustration=illustration)


def _write_table(document, node):
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    rows = [row for section in node.children for row in section.children]
    width = len(rows[0].children)
    if len(rows) * width > 20_000:
        raise ValueError('Таблица в отчёте слишком большая для выгрузки в Word')
    table = document.add_table(rows=len(rows), cols=width)
    alignments = {'text-align:left': WD_ALIGN_PARAGRAPH.LEFT,
                  'text-align:center': WD_ALIGN_PARAGRAPH.CENTER,
                  'text-align:right': WD_ALIGN_PARAGRAPH.RIGHT}
    for index, (row, source) in enumerate(zip(table.rows, rows)):
        for cell, column in zip(row.cells, source.children):
            paragraph = cell.paragraphs[0]
            paragraph.alignment = alignments.get(column.attrGet('style'), WD_ALIGN_PARAGRAPH.LEFT)
            _inline(paragraph, column.children, bold=index == 0)
    format_table(table, header=True)


def _visible(nodes):
    """Only use visible prose as layout evidence, never link targets or code."""
    return ''.join('\n' if part.type != 'text' else part.content
                   for node in nodes for part in node.walk()
                   if part.type in {'text', 'hardbreak', 'softbreak'}).strip()


def _infer_layout(nodes, title):
    headings, lines = [], []
    for node in nodes:
        if node.type == 'heading':
            label = _visible(node.children)
            headings.append(label)
            if node is nodes[0] and not title:
                title = label
        elif node.type == 'paragraph':
            inline = node.children[0]
            # Some models render a section name as a standalone bold line.
            if inline.content.startswith(('**', '__')):
                first = inline.content.partition('\n')[0].strip()
                if first.endswith(first[:2]):
                    headings.append(_visible(inline.children).partition('\n')[0])
            if len(lines) < 8:
                lines.extend(_visible(inline.children).splitlines()[:8])
    return infer_document_layout(title=title, headings=headings, lines=lines) or 'report'


def _split_lines(inline):
    lines = [[]]
    for token in inline.children:
        if token.type in {'softbreak', 'hardbreak'}:
            lines.append([])
        else:
            lines[-1].append(token)
    return lines


def _literal_bullets(inline):
    """Some answers use a Unicode bullet instead of Markdown's list syntax."""
    if '\n• ' not in inline.content:
        return [inline], []
    lines = _split_lines(inline)
    first = inline.content.partition('\n')[0].rstrip(' *_')
    intro = lines.pop(0) if not first.startswith('• ') and first.endswith(':') else []
    if len(lines) < 2 or not all(line and line[0].type == 'text' and line[0].content.startswith('• ')
                                 for line in lines):
        return [inline], []
    for line in lines:
        line[0].token.content = line[0].content[2:]
    return intro, lines


def _write_resume_lines(document, inline, following, after_title):
    """Separate contact details, job titles and periods without flattening inline markup."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH as Align

    lines = _split_lines(inline)
    text = [_visible(line) for line in lines]
    next_text = _visible(following.children).partition('\n')[0] if following and following.type == 'paragraph' else ''
    for index, (parts, value) in enumerate(zip(lines, text)):
        if not parts:
            continue
        after = text[index + 1] if index + 1 < len(text) else next_text
        style = 'Normal'
        if is_period(value):
            style = 'Period'
        elif len(value) <= 180 and (re.search(r'@|\+\d|^контакты\b|^тел\.|^телефон\b', value, re.I)
                                   or any(part.type == 'link' for part in parts) and after_title):
            style = 'Contact'
        elif len(value) <= 160 and (is_period(after) or value.casefold().startswith('должность:')):
            style = 'Role'
        elif index == 0 and after_title and len(value) <= 120 and not value.endswith('.'):
            style = 'Subtitle'
        paragraph = document.add_paragraph(style=style)
        paragraph.alignment = Align.LEFT
        _inline(paragraph, parts)
        if value.endswith(':') and following and following.type in {'table', 'ordered_list', 'bullet_list'}:
            paragraph.paragraph_format.keep_with_next = True


def _write_list(document, items, depth, quote, illustration, *, layout, start=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Mm, Pt

    style = 'List Number' if start is not None else 'List Bullet'
    if depth:
        style += f' {min(depth + 1, 3)}'
    numbering = document.part.numbering_part.element
    base = numbering.num_having_numId(document.styles[style].element.pPr.numPr.numId.val)
    sequence = numbering.add_num(base.abstractNumId.val)
    if start is not None:
        sequence.add_lvlOverride(0).add_startOverride(start)
    for inline, blocks in items:
        paragraph = document.add_paragraph(style=style)
        fmt = paragraph.paragraph_format
        if layout == 'resume':
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            fmt.space_after = Pt(1)
            fmt.keep_together = len(_visible(inline)) < 400
            if not depth:
                fmt.left_indent = Mm(7 if start is not None else 5)
                fmt.first_line_indent = -fmt.left_indent
        else:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            fmt.space_after = Pt(3)
        paragraph._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = sequence.numId
        _inline(paragraph, inline, illustration=illustration)
        if blocks:
            paragraph.paragraph_format.keep_with_next = True
            _write_blocks(document, blocks, depth=depth + 1, quote=quote, illustration=illustration, layout=layout)


def _write_blocks(document, nodes, *, layout, depth=0, quote=False, illustration=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt

    for index, node in enumerate(nodes):
        kind = node.type
        following = nodes[index + 1] if index + 1 < len(nodes) else None
        if kind in {'bullet_list', 'ordered_list'}:
            items = []
            for item in node.children:
                blocks = item.children
                if blocks and blocks[0].type == 'paragraph':
                    items.append((blocks[0].children, blocks[1:]))
                else:
                    items.append(([], blocks))
            start = int(node.attrs.get('start', 1)) if kind == 'ordered_list' else None
            _write_list(document, items, depth, quote, illustration, start=start, layout=layout)
        elif kind == 'blockquote':
            _write_blocks(document, node.children, depth=depth, quote=True, illustration=illustration, layout=layout)
        elif kind == 'table':
            _write_table(document, node)
        elif kind in {'fence', 'code_block'}:
            paragraph = document.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            run = paragraph.add_run(node.content.rstrip('\n'))
            run.font.name = 'Courier New'
            run.font.size = Pt(10)
        elif kind == 'heading':
            level = int(node.tag[1:])
            if depth == 0 and not quote and nodes[0].tag == 'h1':
                if index == 0:
                    level = 0
                elif layout == 'resume':
                    level = max(1, level - 1)
            paragraph = document.add_heading(level=level)
            _inline(paragraph, node.children, illustration=illustration)
        elif kind == 'paragraph':
            inline = node.children[0]
            body, lines = _literal_bullets(inline)
            if not lines and following is not None and following.type == 'table' and re.match(
                    r'^[*_]*(?:таблица|table)\b', inline.content, re.IGNORECASE):
                paragraph = document.add_paragraph(style='Caption')
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
                paragraph.paragraph_format.keep_with_next = True
                paragraph.paragraph_format.keep_together = True
            elif layout == 'resume' and not (depth or quote or lines):
                _write_resume_lines(document, inline, following, after_title=index == 1 and nodes[0].tag == 'h1')
                continue
            elif layout == 'standard' and not (depth or quote or lines) and re.match(
                    r'^(?:кому:|от:|адресат:|с уважением\b|уважаем(?:ый|ая|ые)\b)', _visible(body), re.I):
                paragraph = document.add_paragraph(style='Contact')
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            elif body:
                paragraph = document.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT if layout == 'resume' else WD_ALIGN_PARAGRAPH.JUSTIFY
                if lines or (following is not None and following.type in {'table', 'ordered_list', 'bullet_list'}
                             and inline.content.rstrip('*_').endswith(':')):
                    paragraph.paragraph_format.keep_with_next = True
                if quote or depth:
                    paragraph.paragraph_format.left_indent = Inches(0.25 * (min(depth, 3) + int(quote)))
                elif layout != 'resume':
                    add_body_tab(paragraph)
            if body:
                _inline(paragraph, body, illustration=illustration)
            if lines:
                _write_list(document, ((line, []) for line in lines), depth, quote, illustration, layout=layout)


def report_bytes(markdown, *, source_origin=None, a4=False, illustration=None, layout='report', measure=True):
    """Use layout=None for saved answers without metadata. PDF and dedicated reports keep their layout."""
    from docx import Document

    if len(markdown) > MAX_REPORT_LENGTH:
        raise ValueError('Ответ слишком большой для одного отчёта Word')
    parser = MarkdownIt('commonmark', {'html': False}).enable(['table', 'strikethrough'])
    tokens = parser.parse(_XML_INVALID.sub('\ufffd', markdown))
    if source_origin:
        for token in tokens:
            for child in token.children or ():
                href = child.attrGet('href') if child.type == 'link_open' else None
                if href and SOURCE_URL.fullmatch(href):
                    child.attrSet('href', source_origin + href)
    nodes = SyntaxTreeNode(tokens).children

    title = _visible(nodes[0].children) if nodes and nodes[0].tag == 'h1' else ''
    if layout is None:
        layout = _infer_layout(nodes, title)
    document = Document()
    header = title if layout == 'resume' and len(title) < 80 else ''
    configure_document(document, layout=layout, page_numbers=True, header=header)
    document.core_properties.title = title[:255] if title and layout != 'report' else 'Отчёт aiagent'

    _write_blocks(document, nodes, illustration=illustration, layout=layout)
    from .word_preflight import save_word
    return save_word(document, layout=layout, measure=measure)
