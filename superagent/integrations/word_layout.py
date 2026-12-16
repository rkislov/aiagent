"""Shared page geometry, named Word styles, table layout and paragraph indents."""

from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Mm, Pt, RGBColor

BODY_TAB = Cm(1.25)


def add_body_tab(paragraph):
    paragraph.paragraph_format.tab_stops.add_tab_stop(BODY_TAB)
    paragraph.add_run('\t')


def body_text(paragraph):
    value = paragraph.text
    if value.startswith('\t') and paragraph.runs and paragraph.runs[0].text == '\t':
        if any(stop.position.twips == BODY_TAB.twips for stop in paragraph.paragraph_format.tab_stops):
            return value[1:]
    return value


def _style(document, name, face, size, color, *, bold=False, before=0, after=0, keep=False):
    if name not in document.styles:
        style = document.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        style.base_style = document.styles['Normal']
    style = document.styles[name]
    style.font.name = face
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.italic = False
    style.font.color.rgb = RGBColor.from_string(color)
    # The default template's theme overrides explicit heading fonts in Word.
    fonts = style.element.rPr.rFonts
    for attr in ('asciiTheme', 'hAnsiTheme', 'eastAsiaTheme', 'cstheme'):
        fonts.attrib.pop(qn('w:' + attr), None)
    fmt = style.paragraph_format
    fmt.space_before, fmt.space_after = Pt(before), Pt(after)
    fmt.widow_control = True
    if keep:
        fmt.keep_with_next = fmt.keep_together = True
    for border in style.element.xpath('./w:pPr/w:pBdr/w:bottom'):
        border.set(qn('w:val'), 'nil')
    return style


def configure_document(document, *, layout='standard', page_numbers=True, header=''):
    """Only for new documents. Never replace the styles of an uploaded template."""
    resume = layout == 'resume'
    report = layout == 'report'
    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Mm(18 if report else 19 if resume else 22)
    section.top_margin = section.bottom_margin = Mm(18 if report or resume else 20)
    section.header_distance = section.footer_distance = Mm(8)
    document.core_properties.author = 'aiagent'
    face = 'Times New Roman' if report else 'Arial'
    body = 12 if report else 10.5 if resume else 11
    ink = '000000' if report else '202631'
    normal = _style(document, 'Normal', face, body, ink, after=3 if resume else 6)
    normal.paragraph_format.line_spacing = 1.03 if resume else 1.1
    _style(document, 'Title', face, 25 if resume else 18 if report else 20, '101318',
           bold=True, after=4 if resume else 10, keep=True)
    for level in range(1, 7):
        size = (13 if level == 1 else 11) if resume else (15 if level == 1 else 13 if level == 2 else 12)
        _style(document, f'Heading {level}', face, size, '101318' if not report else '000000',
               bold=True, before=(8 if level == 1 else 5) if resume else 12,
               after=(5 if level == 1 else 2) if resume else 6, keep=True)
    subtitle = _style(document, 'Subtitle', face, 11.5 if resume else 12, '455C76', after=4, keep=True)
    for spacing in subtitle.element.xpath('./w:rPr/w:spacing'):
        spacing.set(qn('w:val'), '0')
    _style(document, 'Contact', face, 10.5, '374B65', after=2)
    _style(document, 'Role', face, body, ink, bold=True, after=1, keep=True)
    _style(document, 'Period', face, 10, '516780', after=3, keep=True)
    _style(document, 'Caption', face, 9.5 if resume else 10, '455C76', after=3)
    _style(document, 'Footer', face, 9, '465971')
    _style(document, 'Header', face, 8, '687B95')
    if header:
        section.different_first_page_header_footer = True
        section.header.paragraphs[0].add_run(header)
    if page_numbers:
        footers = [section.footer]
        if header:
            footers.append(section.first_page_footer)
        for footer in footers:
            p = footer.paragraphs[0]
            p.alignment = Align.RIGHT
            field = OxmlElement('w:fldSimple')
            field.set(qn('w:instr'), 'PAGE')
            p._p.append(field)


def format_table(table, *, header=True):
    """Fit the text area, giving descriptive columns more space than short codes."""
    columns = list(table.columns)
    total = sum(col.width for col in columns)
    weights = [6] * len(columns)
    table.style = 'Table Grid'
    for i, row in enumerate(table.rows):
        is_header = header and i == 0
        props = row._tr.get_or_add_trPr()
        cells = row.cells
        lengths = [len(c.text) for c in cells]
        if max(lengths) <= 500:
            props.append(OxmlElement('w:cantSplit'))
        if is_header:
            props.append(OxmlElement('w:tblHeader'))
        for j, cell in enumerate(cells):
            weights[j] = max(weights[j], min(45, lengths[j]))
            if is_header:
                shading = OxmlElement('w:shd')
                shading.set(qn('w:fill'), 'E8EEF4')
                cell._tc.get_or_add_tcPr().append(shading)
            for p in cell.paragraphs:
                fmt = p.paragraph_format
                fmt.space_before = fmt.space_after = Pt(3)
                fmt.line_spacing = 1.0
                if is_header:
                    fmt.keep_with_next = True
                    for run in p.runs:
                        run.bold = True
    # Allocate half uniformly, so one long value cannot squeeze its neighbours to zero.
    weight = sum(weights)
    widths = [round(total * (1 / len(columns) + w / weight) / 2) for w in weights]
    for column, width in zip(columns, widths):
        column.width = width
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = width
