from pathlib import Path

from fastapi.testclient import TestClient

from superagent.integrations.document_sources import DocumentCitations
from superagent.integrations.knowledge import Knowledge
from superagent.integrations.office import run_office
from superagent.web.app import create_app


def test_pdf_upload_ocr_citations_and_knowledge_share_page_results(platform, monkeypatch):
    calls = []

    def run(tool, args, work, timeout):
        calls.append(tool)
        if tool == 'pdfinfo':
            return 'Pages: 2\n'
        if tool == 'pdftotext':
            return 'Текстовый слой договора: поставка по утверждённому графику.\f\f'
        if tool == 'pdftoppm':
            assert args[:4] == ['-f', '2', '-l', '2']
            return ''
        assert tool == 'tesseract' and Path(args[0]).suffix == '.png'
        assert args[-1] == 'rus+eng'
        return 'Сумма по скану: 15000 рублей.'

    monkeypatch.setattr('superagent.integrations.document_import._run', run)
    monkeypatch.setattr('superagent.integrations.knowledge.embed',
                        lambda config, texts: [[1.0, 0.0] for _ in texts])
    platform.config.embeddings.enabled = True
    content = b'%PDF-1.7\nSynthetic fixture\n%%EOF'
    headers = {'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'contract.pdf'}
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        uploaded = client.post('/api/files', content=content, headers=headers)
        assert uploaded.status_code == 200
        file = uploaded.json()
        downloaded = client.get(file['url'])
        assert downloaded.content == content
        assert downloaded.headers['content-type'] == 'application/pdf'
        result = run_office(platform.root, 'office_read', {'file_id': file['id'], 'offset': 1, 'limit': 1})
        entry, = result['entries']
        assert entry == {'path': 'page/2/1', 'value': 'Сумма по скану: 15000 рублей.', 'kind': 'pdf_ocr'}
        citations = DocumentCitations([])
        citations.add(result, 1)
        assert 'contract.pdf, страница 2' in citations.resolve(entry['citation'])
        fragment = client.get(f"/api/files/{file['id']}/fragments/2").json()
        assert fragment['location'] == 'страница 2' and '15000' in fragment['text']
        assert Knowledge(platform.root).index(platform.config.embeddings, file['id'])['indexed']
        assert calls == ['pdfinfo', 'pdftotext', 'pdftoppm', 'tesseract']


def test_tabular_attachment_accepts_cyrillic_csv_and_reports_locations(platform):
    content = 'Товар;Стоимость\r\n"Услуга; часть 1";15000'.encode('cp1251')
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        headers = {'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'prices.csv'}
        file = client.post('/api/files', content=content, headers=headers).json()
        source = client.get(f"/api/files/{file['id']}/fragments/4").json()
        assert source['location'] == 'строка 2, столбец 2'
        assert source['text'] == '15000'
