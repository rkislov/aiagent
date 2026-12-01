import io
from zipfile import ZipFile

import pytest
from docx import Document
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

from superagent.integrations.office import run_office
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app


def effective_text(paragraph, *, accept):
    discarded = qn('w:del' if accept else 'w:ins')
    return ''.join(node.text or '' for node in paragraph.iter(qn('w:t'), qn('w:delText'))
                   if all(parent.tag != discarded for parent in node.iterancestors()))


def test_native_word_revisions_and_comments_preserve_document(platform):
    source = Document()
    paragraph = source.add_paragraph('Срок: ', style='List Number')
    paragraph.add_run('десять').bold = True
    paragraph.add_run(' рабочих дней.')
    cell = source.add_table(rows=1, cols=1).cell(0, 0)
    cell.text = 'Оплата по счёту.'
    buffer = io.BytesIO()
    source.save(buffer)
    original = buffer.getvalue()
    files = OfficeFiles(platform.root)
    stored = files.save('Договор.docx', original)
    redlined = run_office(platform.root, 'office_redline', {
        'file_id': stored['id'], 'name': 'Договор с правками.docx', 'edits': [
            {'path': 'paragraph/1', 'old': 'десять рабочих', 'new': 'пятнадцать календарных',
             'comment': 'Уточнён порядок исчисления срока для покупателя.'},
            {'path': 'table/1/1/1', 'old': 'Оплата по счёту', 'new': 'Оплата по счёту после приёмки'},
        ],
    })['file']
    assert redlined['source'] == stored['id']
    assert files.read(stored['id'])[1] == original
    _, data = files.read(redlined['id'])
    document = Document(io.BytesIO(data))
    revised = document.paragraphs[0]
    assert revised.style.name == 'List Number'
    assert effective_text(revised._p, accept=True) == 'Срок: пятнадцать календарных дней.'
    assert effective_text(revised._p, accept=False) == 'Срок: десять рабочих дней.'
    assert revised._p.xpath('./w:ins/w:r/w:rPr/w:b')
    assert revised._p.xpath('./w:del/w:r/w:delText')
    assert effective_text(document.tables[0].cell(0, 0).paragraphs[0]._p, accept=True) == 'Оплата по счёту после приёмки.'
    identifiers = [node.get(qn('w:id')) for node in document.element.xpath('.//w:ins | .//w:del')]
    assert len(identifiers) == len(set(identifiers)) == 3
    assert document.settings.element.xpath('./w:trackRevisions')
    comments = list(document.comments)
    assert 'покупателя' in comments[0].text
    for marker in ('commentRangeStart', 'commentRangeEnd', 'commentReference'):
        assert revised._p.xpath(f'.//w:{marker}')[0].get(qn('w:id')) == str(comments[0].comment_id)
    with ZipFile(io.BytesIO(data)) as archive:
        assert 'word/comments.xml' in archive.namelist()
        assert b'/comments' in archive.read('word/_rels/document.xml.rels')
        assert b'/word/comments.xml' in archive.read('[Content_Types].xml')


def test_redline_rejects_ambiguous_edits_without_saving_and_lawyer_has_skill(platform):
    source = Document()
    source.add_paragraph('Условие')
    source.add_paragraph('Условие')
    buffer = io.BytesIO()
    source.save(buffer)
    files = OfficeFiles(platform.root)
    stored = files.save('Договор.docx', buffer.getvalue())
    with pytest.raises(ValueError, match='несколько раз'):
        run_office(platform.root, 'office_redline', {'file_id': stored['id'], 'name': 'Правки.docx',
            'edits': [{'old': 'Условие', 'new': 'Иное условие'}]})
    assert len(files.list()) == 1
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        template = client.get('/api/agent-templates/lawyer_rf').json()
        assert 'office_redline' in template['skills'] and 'office_redline' in template['confirmation_required']
        assert client.post('/api/connections/office_redline/test', json={}).status_code == 400
