"""Reopen the delivered bytes, including retries, template edits and fallback."""
import io
from time import monotonic

import pytest
from docx import Document
from docx.shared import Mm

from superagent.integrations import word_preflight as check
from superagent.integrations.office import create_bytes, edit_bytes
from superagent.integrations.word_preflight import Page
from superagent.integrations.word_redline import save_redline
from superagent.integrations.word_report import report_bytes

URL = 'https://www.consultant.ru/document/cons_doc_LAW_123456/section?revision=7#p2'
NORMAL = Page(38, .82)
TAIL = Page(3, .11)


def preview(monkeypatch, *results):
    seen = []

    def inspect(data, deadline):
        assert deadline > monotonic()
        result = results[len(seen)]
        seen.append(data)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(check, '_pages', inspect)
    return seen


def test_sandbox_preview_uses_the_export_and_ignores_header_and_page_number(monkeypatch):
    def convert(kind, stream, *, timeout):
        assert kind == 'docx' and stream.read() == b'word'
        assert 0 < timeout <= 16
        return b'%PDF-test'

    def read(tool, args, work, timeout):
        assert tool == 'pdftotext' and '-bbox-layout' in args
        assert (work / 'layout.pdf').read_bytes() == b'%PDF-test'
        return '''<html xmlns="http://www.w3.org/1999/xhtml"><body>
          <page height="800">
            <line yMax="700">Слева</line><line yMax="700">Справа</line>
            <line yMax="780"><word>1</word></line>
          </page>
          <page height="800">
            <line yMax="27">Колонтитул</line><line yMax="80">Подпись</line>
            <line yMax="780"><word>2</word></line>
          </page></body></html>'''

    monkeypatch.setattr(check.document_import, 'export_pdf', convert)
    monkeypatch.setattr(check.document_import, '_run', read)
    assert check._pages(b'word', monotonic() + 16) == [Page(1, .875), Page(1, .1)]


def test_retries_preserve_text_font_breaks_and_targets(monkeypatch):
    seen = preview(monkeypatch, [NORMAL, TAIL, NORMAL], [NORMAL, TAIL, NORMAL], [NORMAL, NORMAL])
    data = create_bytes('docx', {'title': 'Пример', 'layout': 'resume', 'blocks': [
        {'type': 'heading', 'level': 2, 'text': 'Компания'},
        {'type': 'role', 'text': 'Аналитик'},
        {'type': 'date', 'text': '2020 — 2022'},
        {'type': 'paragraph', 'text': 'Сопровождение проектов.'},
        {'type': 'paragraph', 'text': 'Результат: завершено три проекта.'},
        {'type': 'heading', 'text': 'Образование', 'page_break_before': True},
        {'type': 'bullets', 'items': ['Вуз', 'Дополнительная подготовка']},
        {'type': 'caption', 'text': 'Источник: ' + URL},
    ]})
    assert len(seen) == 3 and data == seen[-1]
    initial, final = (Document(io.BytesIO(raw)) for raw in (seen[0], data))
    assert final.sections[0].left_margin < initial.sections[0].left_margin
    assert final.styles['Normal'].font.size == initial.styles['Normal'].font.size
    assert [p.text for p in final.paragraphs] == [p.text for p in initial.paragraphs]
    ps = final.paragraphs
    assert all(p.paragraph_format.keep_with_next for p in ps[1:5])
    assert ps[6].paragraph_format.page_break_before and ps[7].paragraph_format.keep_with_next
    assert ps[-1].hyperlinks[0].url == URL and 'КонсультантПлюс' in ps[-1].text


def test_reserve_space_for_a_different_font_renderer(monkeypatch):
    seen = preview(monkeypatch, [NORMAL, Page(50, .924)], [NORMAL, Page(50, .87)])
    data = report_bytes('# Отчёт\n\nТекст.\n\nС уважением,\n\nАвтор')
    assert len(seen) == 2 and data == seen[1]
    doc = Document(io.BytesIO(data))
    assert round(doc.sections[0].left_margin.mm) == 18
    assert doc.paragraphs[1].paragraph_format.keep_with_next
    assert doc.paragraphs[2].paragraph_format.keep_with_next


def test_group_tail_if_it_will_not_fit(monkeypatch):
    seen = preview(monkeypatch, [NORMAL, TAIL], [NORMAL, TAIL], [NORMAL, TAIL], [NORMAL, Page(14, .32)])
    data = report_bytes('# План\n\n## Сроки\n\nСогласовать.\n\nПодписать.')
    assert len(seen) == 4 and data == seen[3]
    assert Document(io.BytesIO(data)).paragraphs[-2].paragraph_format.keep_with_next


@pytest.mark.parametrize('trial', [ValueError('busy'), OSError('timeout'), [Page(0, 0)]])
def test_unverified_or_worse_candidate_is_never_delivered(monkeypatch, trial):
    seen = preview(monkeypatch, [NORMAL, TAIL], trial, trial, trial)
    data = report_bytes('## Выводы\n\nПодписать.\n\nОтправить.')
    assert data == seen[0]


def test_short_document_and_missing_converter_keep_local_hints(monkeypatch):
    seen = preview(monkeypatch, ValueError('no soffice'), [TAIL])
    for i in range(2):
        data = create_bytes('docx', {'blocks': [
            {'type': 'heading', 'text': 'План'},
            {'type': 'paragraph', 'text': 'Согласовать:', 'keep_with_next': False},
            {'type': 'paragraph', 'text': URL},
        ]})
        assert data == seen[i]
        h, a, b = Document(io.BytesIO(data)).paragraphs
        assert h.paragraph_format.keep_with_next and a.paragraph_format.keep_with_next is False
        assert b.paragraph_format.widow_control and b.hyperlinks[0].url == URL


def test_template_and_redline_only_check_pages_do_not_reflow_source(monkeypatch):
    seen = preview(monkeypatch, [NORMAL, TAIL], [NORMAL, TAIL])
    doc = Document()
    doc.sections[0].left_margin = Mm(37)
    doc.add_paragraph(URL)
    before = save_redline(doc)
    after = edit_bytes('docx', before, {'append_blocks': [{'type': 'paragraph', 'text': URL}]})
    assert seen == [before, after]
    final = Document(io.BytesIO(after))
    assert round(final.sections[0].left_margin.mm) == 37
    assert final.settings.element.xpath('w:trackRevisions')
    assert final.paragraphs[0].text == URL and not final.paragraphs[0].hyperlinks
    assert final.paragraphs[1].hyperlinks[0].url == URL


def test_literal_inputs_and_invalid_append_are_not_rewritten(monkeypatch):
    seen = preview(monkeypatch)
    original = create_bytes('docx', {'blocks': [{'type': 'paragraph', 'text': URL}]}, body_tabs=False)
    assert Document(io.BytesIO(original)).paragraphs[0].text == URL
    for invalid in (None, {}, ''):
        with pytest.raises(ValueError):
            edit_bytes('docx', original, {'append_blocks': invalid})
    assert not seen
