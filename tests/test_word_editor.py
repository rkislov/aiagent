import io

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.integrations.office import create_bytes
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.result_preview import _word
from superagent.web.app import create_app
from test_auth import login


def binary(document):
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def selection(path, old, new, start=0):
    return dict(path=path, old=old, new=new, start=start)


def text(row, exclude=None):
    return ''.join(value for tag, value in row['runs'] if tag != exclude)


def sample():
    doc = Document()
    doc.add_heading('Протокол', level=1)
    p = doc.add_paragraph('📄\t10 и ')
    quantity = p.add_run('10')
    quantity.bold = True
    p.add_run(' дней.')
    doc.add_comment(quantity, 'Уточнить срок.', author='Юлия')
    p = doc.add_paragraph('См. ')
    link = OxmlElement('w:hyperlink')
    link.set(qn('r:id'), p.part.relate_to('https://example.org/doc?id=7#p2', RT.HYPERLINK, is_external=True))
    link.append(p.add_run('описание')._r)
    p._p.append(link)
    p.add_run(' условий договора.\nСогласовать.')
    table = doc.add_table(rows=1, cols=1)
    cell = table.cell(0, 0)
    cell.text = 'Копия'
    cell.add_paragraph('Копия')
    return binary(doc)


@pytest.fixture
def client(platform, monkeypatch):
    monkeypatch.setattr('superagent.integrations.word_preflight._measure_and_fit', lambda doc, data, layout: data)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as c:
        yield c


def test_generated_docx_tab_stop_does_not_shift_preview_selection(platform, client):
    data = create_bytes('docx', {'blocks': [{'type': 'paragraph', 'text': 'Итоги года.'}]})
    file = OfficeFiles(platform.root).save('Итоги.docx', data)
    path = '/api/files/' + file['id']
    row, = client.get(path + '/result').json()['rows']
    assert text(row) == '\tИтоги года.'
    patch = selection(row['editorPath'], 'года', 'квартала', text(row).index('года'))
    response = client.post(path + '/editor/download', json={'edits': [patch]})
    assert response.status_code == 200
    result, = _word(io.BytesIO(response.content))['rows']
    assert text(result, 'del') == '\tИтоги квартала.'
    assert text(result, 'ins') == text(row)


def test_batch_in_both_endpoints_tracks_precise_offsets_and_round_trips(platform, client):
    data = sample()
    original = OfficeFiles(platform.root).save('Акт.docx', data)
    path = '/api/files/' + original['id']
    rows = client.get(path + '/result').json()['rows']
    edits = [
        selection('paragraph/2', '10', '25', 7),  # second occurrence after emoji and tab
        selection('paragraph/2', ' и ', ' или ', 4),
        selection('paragraph/2', '.', '', 14),
        selection('paragraph/3', text(rows[2]), 'См. обновлённое описание. Перечень условий договоров.\nСогласовать.'),
        selection(rows[4]['editorPath'], 'Копия', 'Оригинал'),
    ]
    assert rows[4]['editorPath'] != rows[3]['editorPath']
    expected = ['Протокол', '📄\t10 или 25 дней', 'См. обновлённое описание. Перечень условий договоров.\nСогласовать.',
                'Копия', 'Оригинал']
    download = client.post(path + '/editor/download', json={'edits': edits})
    assert download.status_code == 200 and 'no-store' in download.headers['cache-control']
    assert [text(row, 'del') for row in _word(io.BytesIO(download.content))['rows']] == expected
    assert len(client.get(path + '/versions').json()['versions']) == 1
    saved = client.post(path + '/editor/versions', json={'edits': edits})
    assert saved.status_code == 201 and 'no-store' in saved.headers['cache-control']
    copy = saved.json()['file']
    assert copy['manual'] and copy['original'] == original['id']
    assert client.get(path + '/download').content == data
    revised_path = '/api/files/' + copy['id']
    revised = client.get(revised_path + '/result').json()['rows']
    assert [text(row, 'del') for row in revised] == expected
    assert [text(row, 'ins') for row in revised] == [text(row) for row in rows]
    assert not revised[1]['editorPath'] and revised[3]['editorPath']
    assert ['ins', 'ов'] in revised[2]['runs']  # preserve common stem
    doc = Document(io.BytesIO(client.get(copy['url']).content))
    assert doc.settings.element.xpath('./w:trackRevisions')
    ids = [node.get(qn('w:id')) for node in doc.element.xpath('.//w:ins | .//w:del')]
    assert len(ids) == len(set(ids)) and len(ids) >= 5
    assert list(doc.comments)[0].text == 'Уточнить срок.'
    assert doc.paragraphs[1]._p.xpath('./w:ins/w:r/w:rPr/w:b')
    assert doc.paragraphs[2].hyperlinks[0].url == 'https://example.org/doc?id=7#p2'
    assert not doc.paragraphs[2].hyperlinks[0]._element.xpath('./w:ins')
    assert client.post(revised_path + '/editor/versions', json={'edits': [edits[0]]}).status_code == 400
    assert client.post(revised_path + '/editor/versions', json={
        'edits': [selection('paragraph/1', 'Протокол', 'Договор')]}).status_code == 201
    assert len(client.get(path + '/versions').json()['versions']) == 3


def test_editor_atomic_validation_and_read_only_fields(platform, client, monkeypatch):
    store = OfficeFiles(platform.root)
    doc = Document(io.BytesIO(sample()))
    for boundary in ('begin', None, 'end', None):
        paragraph = doc.add_paragraph('Вставка')
        if boundary:
            node = OxmlElement('w:fldChar')
            node.set(qn('w:fldCharType'), boundary)
            paragraph.add_run()._r.append(node)
    path = '/api/files/' + store.save('Тест.docx', binary(doc))['id']
    rows = client.get(path + '/result').json()['rows']
    assert [row['editorPath'] for row in rows[-4:]] == ['', '', '', 'paragraph/7']
    valid = selection('paragraph/1', 'Протокол', 'Договор')
    for invalid in (
        selection('paragraph/2', '10', '20', 8),  # UTF-16 offset does not match
        selection('paragraph/1', 'рот', 'ряд', 1),  # overlap
        selection('paragraph/5', 'Вставка', 'Замена'),
        selection('paragraph/7', 'Вставка', 'Вставка'),
        selection('paragraph/3', 'См. описание', 'редакция'),
    ):
        response = client.post(path + '/editor/versions', json={'edits': [valid, invalid]})
        assert response.status_code == 400, response.text
    for invalid in ([], [{**valid, 'start': -1}], [{**valid, 'start': False}], [{**valid, 'new': 'x\x00'}],
                    [{**valid, 'new': 'x' * 20001}], [{**valid, 'id': 'spoofed'}]):
        assert client.post(path + '/editor/versions', json={'edits': invalid}).status_code == 422
    assert len(store.list()) == 1
    with monkeypatch.context() as patch:
        # A failed round-trip or exhausted quota cannot publish a partial version.
        patch.setattr('superagent.integrations.result_preview._runs', lambda p: [('text', 'ошибка')])
        assert client.post(path + '/editor/versions', json={'edits': [valid]}).status_code == 400
    with monkeypatch.context() as patch:
        patch.setattr('superagent.integrations.office_files.MAX_STORAGE_BYTES', 1)
        assert client.post(path + '/editor/versions', json={'edits': [valid]}).status_code == 400
    assert len(store.list()) == len(list(store.directory.glob('*.docx'))) == 1
    protected = OxmlElement('w:documentProtection')
    protected.set(qn('w:enforcement'), '1')
    doc.settings.element.append(protected)
    path = '/api/files/' + store.save('Закрыт.docx', binary(doc))['id']
    assert not any(row['editorPath'] for row in client.get(path + '/result').json()['rows'])
    assert client.post(path + '/editor/download', json={'edits': [valid]}).status_code == 400
    assert client.post(path + '/versions', json={k:v for k,v in valid.items() if k != 'start'}).status_code == 400
    txt = store.save('Текст.txt', b'abc')
    assert client.post('/api/files/' + txt['id'] + '/editor/versions',
                       json={'edits': [valid]}).status_code == 400


def test_editor_checks_access_before_and_after_render(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as a, TestClient(app, base_url='http://localhost') as b:
        login(a, 'owner', 'long-owner-password')
        login(b, 'member', 'long-member-password')
        source = b.post('/api/files', content=sample(), headers={
            'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'draft.docx'}).json()
        path = '/api/files/' + source['id'] + '/editor/'
        payload = {'edits': [selection('paragraph/1', 'Протокол', 'Договор')]}
        for endpoint in ('download', 'versions'):
            assert a.post(path + endpoint, json=payload).status_code == 404

        def trash(doc, data, layout):
            assert b.put('/api/file-library/' + source['id'], json={'trashed': True}).status_code == 204
            return data

        monkeypatch.setattr('superagent.integrations.word_preflight._measure_and_fit', trash)
        assert b.post(path + 'versions', json=payload).status_code == 404
        assert b.post(path + 'download', json=payload).status_code == 404
        only_source, = b.get('/api/file-library').json()
        assert only_source['id'] == source['id'] and only_source['trashed']
