"""Turn a saved Markdown answer into a standalone, editable Word document."""

import io
import re

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode

from .document_sources import SOURCE_URL
from .word_layout import add_body_tab


MAX_REPORT_LENGTH = 500_000
_XML_INVALID = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def _inline(paragraph, nodes, *, bold=False, italic=False, strike=False, link=None, illustration=None):
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    for node in nodes:
        kind = node.type
        if kind == 'image' and illustration is not None and illustration(paragraph, node):
            continue
        if kind in {'text', 'code_inline', 'image', 'hardbreak', 'softbreak'}:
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
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    rows = [row for section in node.children for row in section.children]
    width = len(rows[0].children)
    if len(rows) * width > 20_000:
        raise ValueError('Таблица в отчёте слишком большая для выгрузки в Word')
    table = document.add_table(rows=len(rows), cols=width)
    table.style = 'Light Shading Accent 1'
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
    for index, (row, source) in enumerate(zip(table.rows, rows)):
        for cell, node in zip(row.cells, source.children):
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_before = Pt(3)
            paragraph.paragraph_format.space_after = Pt(3)
            if index == 0:
                paragraph.paragraph_format.keep_with_next = True
                shading = OxmlElement('w:shd')
                shading.set(qn('w:fill'), 'E8EEF4')
                cell._tc.get_or_add_tcPr().append(shading)
            _inline(paragraph, node.children, bold=index == 0)


def _write_blocks(document, nodes, *, depth=0, quote=False, illustration=None):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt

    for index, node in enumerate(nodes):
        kind = node.type
        if kind in {'bullet_list', 'ordered_list'}:
            style = 'List Number' if kind == 'ordered_list' else 'List Bullet'
            if depth: style += f' {min(depth + 1, 3)}'
            numbering = document.part.numbering_part.element
            base = numbering.num_having_numId(document.styles[style].element.pPr.numPr.numId.val)
            sequence = numbering.add_num(base.abstractNumId.val)
            if kind == 'ordered_list':
                sequence.add_lvlOverride(0).add_startOverride(int(node.attrGet('start') or 1))
            for item in node.children:
                paragraph = document.add_paragraph(style=style)
                paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                paragraph._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = sequence.numId
                blocks = item.children
                if blocks and blocks[0].type == 'paragraph':
                    _inline(paragraph, blocks[0].children, illustration=illustration)
                    blocks = blocks[1:]
                _write_blocks(document, blocks, depth=depth + 1, quote=quote, illustration=illustration)
        elif kind == 'blockquote':
            _write_blocks(document, node.children, depth=depth, quote=True, illustration=illustration)
        elif kind == 'table':
            _write_table(document, node)
        elif kind in {'fence', 'code_block'}:
            paragraph = document.add_paragraph()
            run = paragraph.add_run(node.content.rstrip('\n'))
            run.font.name = 'Courier New'
            run.font.size = Pt(10)
        elif kind in {'heading', 'paragraph'}:
            if kind == 'heading':
                level = int(node.tag[1:])
                paragraph = document.add_heading(level=0 if index == depth == 0 and not quote and level == 1 else level)
            else:
                paragraph = document.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
                if quote or depth:
                    paragraph.paragraph_format.left_indent = Inches(0.25 * (min(depth, 3) + int(quote)))
                else:
                    add_body_tab(paragraph)
            _inline(paragraph, node.children, illustration=illustration)


def report_bytes(markdown, *, source_origin=None, a4=False, illustration=None):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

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
    if a4:
        section = document.sections[0]
        section.page_width, section.page_height = Mm(210), Mm(297)
        section.left_margin = section.right_margin = Mm(18)
        section.top_margin = section.bottom_margin = Mm(18)
    document.core_properties.author = 'aiagent'
    document.core_properties.title = 'Отчёт aiagent'
    normal = document.styles['Normal']
    normal.paragraph_format.line_spacing = 1.1
    normal.paragraph_format.space_after = Pt(6)
    styles = {'Normal': 12, 'Title': 18, 'Heading 1': 15, **{f'Heading {level}': 13 for level in range(2, 7)}}
    for name, size in styles.items():
        style = document.styles[name]
        style.font.name = 'Times New Roman'
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string('000000')
        fonts = style.element.get_or_add_rPr().rFonts
        for attribute in ('asciiTheme', 'hAnsiTheme', 'eastAsiaTheme', 'cstheme'):
            fonts.attrib.pop(qn(f'w:{attribute}'), None)
    for border in document.styles['Title'].element.xpath('./w:pPr/w:pBdr/w:bottom'):
        border.set(qn('w:val'), 'nil')

    _write_blocks(document, nodes, illustration=illustration)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
