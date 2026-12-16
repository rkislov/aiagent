"""Turn a saved Markdown answer into a standalone, editable Word document."""

import io
import re

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from .document_sources import SOURCE_URL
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
            value = {'hardbreak': '\n', 'softbreak': ' '}.get(kind, node.content)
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


def _literal_bullets(inline):
    """Some answers use a Unicode bullet instead of Markdown's list syntax."""
    if '\n• ' not in inline.content:
        return [inline], []
    lines = [[]]
    for token in inline.children:
        if token.type in {'softbreak', 'hardbreak'}:
            lines.append([])
        else:
            lines[-1].append(token)
    first = inline.content.partition('\n')[0].rstrip(' *_')
    intro = lines.pop(0) if not first.startswith('• ') and first.endswith(':') else []
    if len(lines) < 2 or not all(line and line[0].type == 'text' and line[0].content.startswith('• ')
                                 for line in lines):
        return [inline], []
    for line in lines:
        line[0].token.content = line[0].content[2:]
    return intro, lines


def _write_list(document, items, depth, quote, illustration, *, start=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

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
        paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        paragraph.paragraph_format.space_after = Pt(3)
        paragraph._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = sequence.numId
        _inline(paragraph, inline, illustration=illustration)
        if blocks:
            paragraph.paragraph_format.keep_with_next = True
            _write_blocks(document, blocks, depth=depth + 1, quote=quote, illustration=illustration)


def _write_blocks(document, nodes, *, depth=0, quote=False, illustration=None):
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
            _write_list(document, items, depth, quote, illustration, start=start)
        elif kind == 'blockquote':
            _write_blocks(document, node.children, depth=depth, quote=True, illustration=illustration)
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
            paragraph = document.add_heading(level=0 if index == depth == 0 and not quote and level == 1 else level)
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
            elif body:
                paragraph = document.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                if lines or (following is not None and following.type in {'table', 'ordered_list', 'bullet_list'}
                             and inline.content.rstrip('*_').endswith(':')):
                    paragraph.paragraph_format.keep_with_next = True
                if quote or depth:
                    paragraph.paragraph_format.left_indent = Inches(0.25 * (min(depth, 3) + int(quote)))
                else:
                    add_body_tab(paragraph)
            if body:
                _inline(paragraph, body, illustration=illustration)
            if lines:
                _write_list(document, ((line, []) for line in lines), depth, quote, illustration)


def report_bytes(markdown, *, source_origin=None, a4=False, illustration=None):
    """Word and PDF now share A4 by default. Keep the a4 keyword for existing clients."""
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

    document = Document()
    configure_document(document, layout='report', page_numbers=True)
    document.core_properties.title = 'Отчёт aiagent'

    _write_blocks(document, nodes, illustration=illustration)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
