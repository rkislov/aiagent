"""Verify the document a user can reopen, including native Word layout controls."""
import io

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.shared import Mm

from superagent.integrations.office import create_bytes, edit_bytes, extract


def _format(paragraph, name):
    """Word inherits paragraph settings from its style and the parent styles."""
    setting = getattr(paragraph.paragraph_format, name)
    style = paragraph.style
    while setting is None and style is not None:
        setting = getattr(style.paragraph_format, name)
        style = style.base_style
    return setting


def _page_fields(footer):
    return footer._element.xpath(
        './/w:fldSimple[contains(@w:instr,"PAGE")] | .//w:instrText[contains(.,"PAGE")]'
    )


def _list_format(paragraph):
    path = './w:pPr/w:numPr/w:numId/@w:val'
    num, = paragraph._p.xpath(path) or paragraph.style.element.xpath(path)
    numbering = paragraph.part.numbering_part.element
    abstract = numbering.num_having_numId(int(num)).abstractNumId.val
    return numbering.xpath(f'./w:abstractNum[@w:abstractNumId="{abstract}"]/w:lvl/w:numFmt/@w:val')[0]


def test_word_defaults_and_page_breaks_work_after_reopening():
    raw = create_bytes('docx', {'title': 'План', 'header': 'Проект', 'blocks': [
        {'type': 'heading', 'level': 1, 'text': 'Задачи', 'page_break_before': True},
        {'type': 'paragraph', 'text': 'Срок **три дня**.', 'keep_with_next': True},
        {'type': 'paragraph', 'text': 'Назначить исполнителя.'},
    ]})
    doc = Document(io.BytesIO(raw))
    section = doc.sections[0]
    assert (round(section.page_width.mm), round(section.page_height.mm)) == (210, 297)
    assert 'Проект' in section.header.paragraphs[0].text
    assert section.different_first_page_header_footer
    assert not section.first_page_header.paragraphs[0].text
    assert _page_fields(section.first_page_footer) and _page_fields(section.footer)
    title, heading, body, following = doc.paragraphs
    assert title.style.name == 'Title' and heading.style.name == 'Heading 1'
    assert _format(heading, 'page_break_before') and _format(heading, 'keep_with_next')
    assert _format(body, 'keep_with_next') and _format(following, 'widow_control')
    assert body.alignment == Align.JUSTIFY and body.text == '\tСрок три дня.'
    assert any(run.bold and run.text == 'три дня' for run in body.runs)
    assert extract('docx', raw)[2]['value'] == 'Срок три дня.'


def test_legacy_resume_separates_dates_roles_and_competencies():
    raw = create_bytes('docx', {'title': 'Специалист', 'blocks': [
        {'type': 'heading', 'text': 'Ключевые компетенции'},
        {'type': 'paragraph', 'text': '• Анализ: показатели\n• Учёт: расходы'},
        {'type': 'heading', 'text': 'Профессиональный опыт'},
        {'type': 'heading', 'level': 2, 'text': 'Компания | Аналитик'},
        {'type': 'paragraph', 'text': 'Январь 2020 — май 2023\nОписание опыта'},
    ]})
    paragraphs = Document(io.BytesIO(raw)).paragraphs
    assert [p.text for p in paragraphs[2:]] == [
        'Анализ: показатели', 'Учёт: расходы', 'Профессиональный опыт',
        'Компания', 'Аналитик', 'Январь 2020 — май 2023', 'Описание опыта',
    ]
    assert all(_list_format(p) == 'bullet' for p in paragraphs[2:4])
    assert all(_format(p, 'alignment') != Align.JUSTIFY for p in paragraphs)
    assert all(_format(p, 'keep_with_next') for p in paragraphs[-4:-1])


def test_explicit_resume_and_native_lists():
    blocks = [{'type': kind, 'text': text} for kind, text in [
        ('subtitle', 'Разработка'), ('contact', 'example@example.org'), ('role', 'Инженер'),
        ('date', '2022 — 2024'), ('caption', 'Этапы работы'),
    ]]
    raw = create_bytes('docx', {'layout': 'resume', 'page_numbers': False, 'blocks': [
        *blocks, {'type': 'bullets', 'items': ['Макет', 'Схема']},
        {'type': 'numbered', 'items': ['Проверить', 'Утвердить']},
    ]})
    doc = Document(io.BytesIO(raw))
    assert not _page_fields(doc.sections[0].footer)
    assert [p.text for p in doc.paragraphs] == [b['text'] for b in blocks] + [
        'Макет', 'Схема', 'Проверить', 'Утвердить',
    ]
    assert [_list_format(p) for p in doc.paragraphs[-4:]] == ['bullet', 'bullet', 'decimal', 'decimal']


def test_report_repeats_only_headers_and_keeps_short_rows_intact():
    table = {'type': 'table', 'rows': [['Этап', 'Дни'], ['Проверка комплектации', 3], ['Детали ' * 200, 1]]}
    raw = create_bytes('docx', {'layout': 'report', 'blocks': [table, {**table, 'header': False}]})
    first, second = Document(io.BytesIO(raw)).tables
    assert first.rows[0]._tr.xpath('./w:trPr/w:tblHeader')
    assert not first.rows[1]._tr.xpath('./w:trPr/w:tblHeader')
    assert not second.rows[0]._tr.xpath('./w:trPr/w:tblHeader')
    assert first.rows[1]._tr.xpath('./w:trPr/w:cantSplit')
    assert not first.rows[2]._tr.xpath('./w:trPr/w:cantSplit')
    assert first.columns[0].width > first.columns[1].width
    assert second.cell(1, 1).text == '3'


def test_word_selection_keeps_literal_text_and_paragraph_boundaries():
    text = '• Один\n• **Два**'
    raw = create_bytes('docx', {'blocks': [{'type': 'paragraph', 'text': text}]}, body_tabs=False)
    doc = Document(io.BytesIO(raw))
    assert [p.text for p in doc.paragraphs] == [text]
    assert not _page_fields(doc.sections[0].footer)


def test_edit_keeps_existing_template_and_page_size():
    source = Document()
    source.sections[0].page_width = Mm(148)
    source.styles['Normal'].font.name = 'Georgia'
    source.add_paragraph('Текст').alignment = Align.RIGHT
    stream = io.BytesIO()
    source.save(stream)
    raw = edit_bytes('docx', stream.getvalue(), {'append_blocks': [{'type': 'paragraph', 'text': 'Ещё'}]})
    doc = Document(io.BytesIO(raw))
    assert round(doc.sections[0].page_width.mm) == 148
    assert doc.styles['Normal'].font.name == 'Georgia'
    assert doc.paragraphs[0].alignment == Align.RIGHT
    assert doc.paragraphs[-1].text == 'Ещё'
    assert not _page_fields(doc.sections[0].footer)


@pytest.mark.parametrize('content', [
    {'layout': 'unknown'}, {'page_numbers': 'false'},
    {'blocks': [{'type': 'heading', 'level': 4, 'text': 'Раздел'}]},
    {'blocks': [{'type': 'bullets', 'items': 'не список'}]},
    {'blocks': [{'type': 'numbered', 'items': [42]}]},
    {'blocks': [{'type': 'paragraph', 'text': 'Пример', 'keep_with_next': 'no'}]},
])
def test_invalid_layout_is_rejected(content):
    with pytest.raises(ValueError):
        create_bytes('docx', content)


def test_resume_preserves_contact_links_and_edit_offsets():
    text = 'info@example.org | www.example.org | отдел 12'
    raw = create_bytes('docx', {'layout': 'resume', 'blocks': [
        {'type': 'contact', 'text': text},
        {'type': 'paragraph', 'text': 'Март — май 2023\nЗадачи отдела'},
    ]})
    edited = edit_bytes('docx', raw, {'replace': [{'old': 'отдел 12', 'new': 'проект 35'}]})
    contact, period, body = Document(io.BytesIO(edited)).paragraphs
    assert contact.text == text.replace('отдел 12', 'проект 35')
    assert [link.url for link in contact.hyperlinks] == ['mailto:info@example.org', 'https://www.example.org']
    assert period.style.name == 'Period' and _format(period, 'keep_with_next')
    assert body.text == 'Задачи отдела'
