"""Editable layout of saved Markdown answers exported to Word or PDF."""

import io

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml.ns import qn

from superagent.integrations.word_report import report_bytes


def render(markdown, **options):
    return Document(io.BytesIO(report_bytes(markdown, **options)))


def test_report_uses_same_a4_page_and_repeating_table_for_word_and_pdf():
    source = '''# План

**Таблица 1. Вопросы**

| Тема | Срок | Сумма |
| :--- | :---: | ---: |
| [Переговоры](https://example.org/1) | Май | **123** |
'''
    for opts in ({}, {'a4': True}):
        document = render(source, **opts)
        section = document.sections[0]
        assert (round(section.page_width.mm), round(section.page_height.mm)) == (210, 297)
        assert round(section.left_margin.mm + section.right_margin.mm) == 36
        assert 'PAGE' in section.footer._element.xml
        title, caption = document.paragraphs
        assert title.style.paragraph_format.keep_with_next and title.style.paragraph_format.keep_together
        assert caption.style.name == 'Caption' and caption.paragraph_format.keep_with_next
        assert caption.text == 'Таблица 1. Вопросы'
        table, = document.tables
        assert len(table.rows[0]._tr.xpath('./w:trPr/w:tblHeader')) == 1
        assert table.rows[1]._tr.xpath('./w:trPr/w:cantSplit')
        row = [cell.paragraphs[0] for cell in table.rows[1].cells]
        assert [p.alignment for p in row] == [Align.LEFT, Align.CENTER, Align.RIGHT]
        assert row[0].hyperlinks[0].url == 'https://example.org/1'
        assert any(r.bold and r.text == '123' for r in row[2].runs)


def test_line_breaks_and_nested_list_keep_their_structure():
    report = render('''## План работ

Обычный
текст.

Должность\\
Апрель

Шаги:

3. Проверка
   - Сроки\\
     Апрель
   - Условия
4. Подписание

Снова с начала.

1. Повтор
''')
    heading, text, lines, lead, start, first, second, end, _, restart = report.paragraphs
    assert heading.style.paragraph_format.keep_with_next
    assert text.text == '\tОбычный текст.' and text.alignment == Align.JUSTIFY
    assert lines.text == '\tДолжность\nАпрель' and lines.alignment == Align.LEFT
    assert lead.paragraph_format.keep_with_next and start.paragraph_format.keep_with_next
    assert first.text == 'Сроки\nАпрель' and first.alignment == Align.LEFT
    assert second.style.name == first.style.name == 'List Bullet 2'
    assert end.style.name == start.style.name == 'List Number'
    assert start._p.pPr.numPr.numId.val == end._p.pPr.numPr.numId.val != restart._p.pPr.numPr.numId.val
    starts = report.part.numbering_part.element.xpath('.//w:startOverride')
    assert [item.get(qn('w:val')) for item in starts[-2:]] == ['3', '1']


def test_repeated_unicode_bullets_become_editable_items_without_rewriting_code_or_prose():
    doc = render('''**Темы:**
• **Продажи** и развитие
• [План](https://example.org/plan)

• Фраза
с продолжением.

```
• Строка
• Ещё строка
```
''')
    intro, first, second, plain, code = doc.paragraphs
    assert intro.text == '\tТемы:' and intro.paragraph_format.keep_with_next
    assert first.style.name == second.style.name == 'List Bullet'
    assert first.text == 'Продажи и развитие'
    assert any(r.bold and r.text == 'Продажи' for r in first.runs)
    assert second.hyperlinks[0].url == 'https://example.org/plan'
    assert plain.text == '\t• Фраза с продолжением.'
    assert code.text == '• Строка\n• Ещё строка'
