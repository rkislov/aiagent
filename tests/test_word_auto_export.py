"""Formatting of downloaded replies follows the original turn, even after later turns."""

import io
from urllib.parse import unquote

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from fastapi.testclient import TestClient

from superagent.integrations.word_report import report_bytes
from superagent.web.app import create_app
from test_runner import Scripted


CV = """# Анна Примерова

Инженер
[Почта](mailto:cv@example.org)

## **Ключевые компетенции**

- **Анализ** [данных](https://example.org/data).
  - Моделирование

## Профессиональный опыт

### Проект

**Архитектор**
*Январь 2020 — май 2023*
Подготовила **пять** моделей.

| Год | Проект |
| --- | --- |
| 2022 | [Сайт](https://example.org) |
"""


def test_legacy_cv_uses_visible_headings_and_preserves_inline_markdown():
    doc = Document(io.BytesIO(report_bytes(CV, layout=None)))
    assert doc.sections[0].header.paragraphs[0].text == 'Анна Примерова'
    assert all(p.alignment != Align.JUSTIFY and not p.text.startswith('\t') for p in doc.paragraphs)
    _, _, contact, _, first, _, _, _, _, date, details = doc.paragraphs
    assert [p.style.name for p in doc.paragraphs] == [
        'Title', 'Subtitle', 'Contact', 'Heading 1', 'List Bullet', 'List Bullet 2',
        'Heading 1', 'Heading 2', 'Role', 'Period', 'Normal',
    ]
    assert contact.hyperlinks[0].url == 'mailto:cv@example.org'
    assert first.hyperlinks[0].url == 'https://example.org/data'
    assert date.text == 'Январь 2020 — май 2023' and any(r.italic for r in date.runs)
    assert details.text == 'Подготовила пять моделей.' and any(r.bold for r in details.runs)
    assert doc.tables[0].cell(1, 1).paragraphs[0].hyperlinks[0].url == 'https://example.org'


def test_saved_layout_has_priority_and_is_scoped_to_the_assistant_message(platform):
    memory = platform.runner.conversation_memory()
    memory.ensure('export', '__conversation__', 'Проверка оформления')
    memory.ensure('other', '__conversation__', 'Другой диалог')

    def save(text, layout, **kwargs):
        return memory.append('export', {'role': 'assistant', 'content': text, '_word_layout': layout, **kwargs})

    # No CV sections in this answer. Its layout must survive the round trip from
    # the user's task through the saved reply, despite subsequent unrelated jobs.
    provider = Scripted([{'role': 'assistant', 'content': '# Кандидат\n\nРазработчик\n2020 — 2022'}])
    done = list(platform.runner.run_conversation(
        'Подготовь резюме на должность разработчика в Word.', 'demo:office',
        session_id='export', word_report=True, provider=provider,
    ))[-1]
    assert done['word_layout'] == 'resume' and done['word_report']
    cv = done['message_id']
    analysis = save(CV, 'report')
    business = save('Кому: директору\nОт: сотрудника\n\nПрошу утвердить план.', 'standard')
    old = memory.append('export', {'role': 'assistant', 'content': '**Опыт работы**\n\n**Образование**'})
    malformed = save('Нейтральный ответ.', ['resume'])
    user = save(CV, 'resume', role='user')
    calls = save(CV, 'resume', tool_calls=[{'name': 'office_create'}])
    assert memory.answer('export', '__conversation__', analysis) == CV
    assert memory.answer_for_export('export', 'other_agent', analysis) is None
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as web:
        def download(mid, session='export'):
            return web.get(f'/api/conversations/{session}/messages/{mid}/word')

        assert download(cv, 'other').status_code == 404
        assert download(user).status_code == download(calls).status_code == 404
        exported = download(cv)
        assert 'Резюме aiagent' in unquote(exported.headers['content-disposition'])
        resume = Document(io.BytesIO(exported.content))
        assert [p.style.name for p in resume.paragraphs] == ['Title', 'Role', 'Period']
        assert Document(io.BytesIO(download(analysis).content)).styles['Normal'].font.name == 'Times New Roman'
        exported = download(business)
        assert 'Документ aiagent' in unquote(exported.headers['content-disposition'])
        standard = Document(io.BytesIO(exported.content))
        assert standard.styles['Normal'].font.name == 'Arial'
        assert standard.paragraphs[0].style.name == 'Contact'
        assert standard.paragraphs[0].text == 'Кому: директору\nОт: сотрудника'
        assert standard.paragraphs[1].text == '\tПрошу утвердить план.'
        assert Document(io.BytesIO(download(old).content)).styles['Normal'].font.size.pt == 10.5
        assert Document(io.BytesIO(download(malformed).content)).styles['Normal'].font.name == 'Times New Roman'


def test_auto_business_layout_and_neutral_or_code_fallback():
    letter = Document(io.BytesIO(report_bytes('# Служебная записка\n\nПрошу утвердить график.', layout=None)))
    assert letter.styles['Normal'].font.name == 'Arial'
    assert letter.paragraphs[1].alignment == Align.JUSTIFY
    code = '```\n' + CV + '\n```'
    for data in (report_bytes(code, layout=None), report_bytes(CV, a4=True)):
        assert Document(io.BytesIO(data)).styles['Normal'].font.name == 'Times New Roman'
