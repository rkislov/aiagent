"""Compatibility with DOCX metadata some models place next to the title."""
from copy import deepcopy
from io import BytesIO

import pytest
from docx import Document

from superagent.integrations.office import create_bytes


def test_resume_intro_is_normalized_before_word_layout():
    content = {
        'layout': 'resume', 'title': 'Алексей Примеров', 'subtitle': 'Инженер', 'contact': 'cv@example.org',
        'header': 'Резюме', 'page_numbers': True,
        'blocks': [{'type': 'heading', 'text': 'Опыт работы', 'page_break_before': True},
                   {'type': 'paragraph', 'text': 'Описание проекта.'}],
    }
    original = deepcopy(content)
    doc = Document(BytesIO(create_bytes('docx', content)))
    assert content == original
    title, subtitle, contact, heading, body = doc.paragraphs
    assert [(p.style.name, p.text) for p in (title, subtitle, contact)] == [
        ('Title', content['title']), ('Subtitle', content['subtitle']), ('Contact', content['contact']),
    ]
    assert contact.hyperlinks[0].url == 'mailto:cv@example.org'
    assert heading.paragraph_format.page_break_before and body.text == 'Описание проекта.'
    assert doc.sections[0].header.paragraphs[0].text == content['header']


@pytest.mark.parametrize('existing', [
    [{'type': 'subtitle', 'text': 'Аналитик'}],
    [{'type': 'contact', 'text': 'Москва'}],
    [{'type': 'subtitle', 'text': 'Аналитик'}, {'type': 'contact', 'text': 'Москва'}],
    [{'type': 'paragraph', 'text': 'Аналитик'}, {'type': 'paragraph', 'text': 'Москва'}],
])
def test_intro_mixed_with_explicit_blocks_preserves_order_and_flags(existing):
    content = {'subtitle': ' Аналитик ', 'contact': 'Москва', 'blocks': [
        *existing, {'type': 'heading', 'text': 'Опыт'},
    ]}
    existing[0]['keep_with_next'] = True
    original = deepcopy(content)
    doc = Document(BytesIO(create_bytes('docx', content)))
    assert content == original
    assert [p.style.name for p in doc.paragraphs] == ['Subtitle', 'Contact', 'Heading 1']
    assert next(p for p in doc.paragraphs if p.text == existing[0]['text']).paragraph_format.keep_with_next


@pytest.mark.parametrize('payload, error', [
    ({'contact': ['Москва']}, r'content\.contact'),
    ({'subtitle': None}, r'content\.subtitle'),
    ({'subtitle': 'X' * 20001}, r'content\.subtitle'),
    ({'title': 'Заголовок', 'contacts': 'Москва'}, r'content: contacts$'),
    ({'contact': 'Москва', 'blocks': [{'type': 'contact', 'text': 'Москва', 'colour': 'red'}]},
     r'blocks\[0\]: colour$'),
    ({'subtitle': 'Инженер', 'blocks': [{'type': 'paragraph'}] * 500}, '500 блоков'),
    ({'contact': 'Москва', 'blocks': [{'type': 'paragraph', 'text': '\n' * 19999}]}, 'Слишком много строк'),
])
def test_shortcuts_do_not_relax_validation(payload, error):
    with pytest.raises(ValueError, match=error):
        create_bytes('docx', payload)
