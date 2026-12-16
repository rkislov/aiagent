"""Reopen the Word package and inspect visible captions and actual relationships."""
from io import BytesIO

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor

from superagent.integrations.office import create_bytes, edit_bytes
from superagent.integrations.word_links import polish_links
from superagent.integrations.word_preflight import Page
from superagent.integrations.word_report import report_bytes


LAW = 'https://www.consultant.ru/document/cons_doc_LAW_140175/abc123/?k=1&n=2#p21'
PDF = 'http://static.government.ru/media/files/1234567890_test.pdf#page=3'


def _result(document):
    polish_links(document)
    stream = BytesIO()
    document.save(stream)
    return Document(stream)


def _hyperlink(paragraph, target, label):
    link = OxmlElement('w:hyperlink')
    link.set(qn('r:id'), paragraph.part.relate_to(target, RT.HYPERLINK, is_external=True))
    run = paragraph.add_run(label)
    run.italic = True
    link.append(run._r)
    paragraph._p.append(link)


def test_visible_labels_keep_exact_http_targets_and_original_inline_emphasis():
    doc = Document()
    p = doc.add_paragraph()
    p.add_run('\t')
    p.add_run(f'См. ст. 21 ({LAW}), {PDF}.').bold = True
    row = doc.add_table(rows=1, cols=2).rows[0]
    row.cells[0].text = LAW
    row.cells[1].text = LAW.replace('abc123', 'abc456')
    ready = _result(doc)
    body, = ready.paragraphs
    assert body.text == '\tСм. ст. 21 (КонсультантПлюс), Правительство России (PDF).'
    assert [h.url for h in body.hyperlinks] == [LAW, PDF]
    caption = body.hyperlinks[0].runs[0]
    assert caption.bold and caption.underline and caption.font.color.rgb == RGBColor.from_string('214F76')
    assert body.runs[-1].bold and body.runs[-1].text == '.'
    first, second = ready.tables[0].rows[0].cells
    assert (first.text, second.text) == ('КонсультантПлюс', 'КонсультантПлюс (2)')
    assert second.paragraphs[0].hyperlinks[0].url == LAW.replace('abc123', 'abc456')


def test_preserve_markdown_captions_and_linked_email_without_nested_links():
    doc = Document()
    p = doc.add_paragraph()
    _hyperlink(p, LAW, 'Статья 9, часть 2')
    _hyperlink(p, PDF, PDF)
    _hyperlink(p, 'mailto:info@example.org', 'Почта')
    _hyperlink(p, 'https://example.org/?source=123&fragment=25', 'Исходник.docx, абзац 25')
    doc.add_paragraph('См. [Приложение 1](https://court.sudrf.ru/act_(1)?n=2#a).')
    # Repeated passes must not renumber links or create nested cross-references.
    polish_links(doc)
    a, b = _result(doc).paragraphs
    assert [h.text for h in a.hyperlinks] == [
        'Статья 9, часть 2', 'Правительство России (PDF)', 'Почта', 'Исходник.docx, абзац 25',
    ]
    assert a.hyperlinks[0].runs[0].italic and a.hyperlinks[1].runs[0].italic
    assert a.hyperlinks[1].url == PDF and a.hyperlinks[2].url == 'mailto:info@example.org'
    assert b.text == 'См. Приложение 1.'
    assert b.hyperlinks[0].url == 'https://court.sudrf.ru/act_(1)?n=2#a'
    assert not b._p.xpath('.//w:hyperlink//w:hyperlink')


def test_contacts_balanced_parentheses_and_host_boundaries():
    doc = Document()
    doc.add_paragraph('Контакты: info+gr@example.org, www.example.org. См. (https://example.org/test(123)).')
    doc.add_paragraph('https://court.sudrf.ru/long/decision?num=123')
    doc.add_paragraph('https://consultant.ru.fake.example/document/1234567890')
    doc.add_paragraph('https://www.consultant.ru@evil.example/doc/1234567890')
    contacts, court, fake, credentials = _result(doc).paragraphs
    assert contacts.text == 'Контакты: info+gr@example.org, www.example.org. См. (https://example.org/test(123)).'
    assert [h.url for h in contacts.hyperlinks] == [
        'mailto:info+gr@example.org', 'https://www.example.org', 'https://example.org/test(123)',
    ]
    assert court.text == 'ГАС «Правосудие»'
    assert fake.text == 'consultant.ru.fake.example'
    assert not credentials.hyperlinks


def test_template_mode_touches_only_new_paragraphs():
    doc = Document()
    existing = doc.add_paragraph(LAW)
    added = doc.add_paragraph(LAW)
    polish_links(doc, paragraphs=[added._p])
    polish_links(doc, paragraphs=[])
    assert existing.text == LAW and not existing.hyperlinks
    assert added.text == 'КонсультантПлюс' and added.hyperlinks[0].url == LAW


def test_split_autolink_and_mailto_keep_fragment_query_and_encoding():
    doc = Document()
    p = doc.add_paragraph()
    target = 'https://example.net/archive/documents/%D1%8F.pdf#page=5'
    _hyperlink(p, target, 'https://example.net/archive/')
    part = p.add_run('documents/я.pdf#page=5')
    p._p.xpath('./w:hyperlink')[0].append(part._r)
    email = 'mailto:info@example.org?subject=Query&cc=cc@example.org'
    p.add_run(' ' + email)
    ready, = _result(doc).paragraphs
    assert ready.hyperlinks[0].text == 'example.net (PDF)'
    assert [h.url for h in ready.hyperlinks] == [target, email]


def test_leave_fields_code_revisions_and_unsupported_addresses_alone():
    doc = Document()
    doc.add_paragraph(LAW)._p.append(OxmlElement('w:fldSimple'))
    doc.add_paragraph(LAW)._p.append(OxmlElement('w:del'))
    doc.add_paragraph().add_run(LAW).font.name = 'Courier New'
    doc.add_paragraph(f'`{LAW}`')
    doc.add_paragraph('[Файл](file:///a) [Текст](javascript:alert(0)) https://[broken')
    inserted = OxmlElement('w:ins')
    nested = doc.add_paragraph(LAW)._p
    nested.addprevious(inserted)
    inserted.append(nested)
    expected = [p.text for p in doc.paragraphs]
    ready = _result(doc)
    assert [p.text for p in ready.paragraphs] == expected
    assert all(not p.hyperlinks for p in ready.paragraphs)
    assert not ready.element.body.xpath('.//w:ins//w:hyperlink')


def test_structured_word_markdown_export_and_template_extension(monkeypatch):
    monkeypatch.setattr('superagent.integrations.word_preflight._pages', lambda *_: [Page(4, .14)])
    text = f'Источник: {LAW}. См. [Документ 3]({PDF}).'
    fresh = create_bytes('docx', {'layout': 'resume', 'blocks': [{'type': 'paragraph', 'text': text}]})
    report = report_bytes(text)
    template = Document()
    template.add_paragraph(LAW)
    stream = BytesIO()
    template.save(stream)
    edited = edit_bytes('docx', stream.getvalue(), {'append_blocks': [{'type': 'paragraph', 'text': text}]})
    for data in (fresh, report, edited):
        body = Document(BytesIO(data)).paragraphs[-1]
        assert body.text.strip() == 'Источник: КонсультантПлюс. См. Документ 3.'
        assert [link.url for link in body.hyperlinks] == [LAW, PDF]
    assert Document(BytesIO(edited)).paragraphs[0].text == LAW
