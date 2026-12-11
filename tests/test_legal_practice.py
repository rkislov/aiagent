import io
import json
from zipfile import ZipFile

from docx import Document
from fastapi.testclient import TestClient
import pytest

from superagent.integrations import legal_practice as practice
from superagent.integrations import legal_sources as sources
from superagent.integrations.hub import Hub
from superagent.integrations.web_read import WEB_USER_AGENT
from superagent.web.app import create_app


VS = 'https://vsrf.ru/lk/practice/stor_pdf_ec/1234'
KAD = ('https://kad.arbitr.ru/Document/Pdf/96b8e3b4-34a3-4ad0-91a6-66fa41b87923/'
       '1d2e35e4-5e55-4a2d-b7f0-d82433c26117/test.pdf')
SENTENCE = 'Суд установил, что ответчик нарушил срок поставки товара, предусмотренный договором поставки.'
QUERY = 'просрочка поставки'
FAKE = 'Фрагмент из поисковой выдачи, который не содержится в решении суда.'


def test_court_urls_are_exact_and_card_text_is_never_used_for_quotes(monkeypatch):
    assert sources.court_url(VS + '?extra=a#page=5') == (VS, 'vsrf', 'pdf')
    for url in ('https://vsrf.ru.example/lk/practice/stor_pdf/1234', 'https://vsrf.ru:8080/lk/practice/stor_pdf/1234',
                'https://vsrf.ru@www.vsrf.ru/lk/practice/stor_pdf/1234', 'https://vsrf.ru/contact',
                KAD.replace('test.pdf', 'test%0a.pdf')):
        with pytest.raises(ValueError):
            sources.court_url(url)
    card = 'https://kad.arbitr.ru/Card/96b8e3b4-34a3-4ad0-91a6-66fa41b87923'
    monkeypatch.setattr(sources, 'fetch', lambda url: (url, 'text/html', f'<article>{SENTENCE}<a href="{KAD}">Акт</a></article>'.encode(), 'utf-8'))
    assert sources.read_court_url(card) == (card, [], [KAD])
    monkeypatch.setattr(sources, 'fetch', lambda url: (url, 'text/html', b'<script src="captcha"></script>', 'utf-8'))
    with pytest.raises(ValueError, match='проверку браузера'):
        sources.read_court_url(KAD)


def test_quote_must_match_document_text_preserving_wording():
    pages = [(2, SENTENCE.replace('нарушил срок', 'нарушил\n   срок'))]
    found = practice.evidence(VS, pages, QUERY, SENTENCE)
    assert found.quote == SENTENCE and found.page == 2
    assert practice.evidence(VS, pages, QUERY, FAKE) is None
    assert practice.evidence(VS, pages, QUERY, SENTENCE.lower()) is None
    assert practice.evidence(VS, pages, QUERY, '').quote == SENTENCE


def test_legal_report_is_private_and_keeps_real_links(platform, monkeypatch):
    platform.config.connections.search.enabled = True
    sent = []

    def search(self, config, payload):
        domain = payload['query'].split()[0]
        sent.append(payload['query'])
        found = {'site:vsrf.ru': VS, 'site:kad.arbitr.ru': KAD}.get(domain)
        return {'results': [{'url': found, 'content': FAKE}] if found else []}

    def read(url):
        if url == KAD:
            raise ValueError('КАД запросил проверку браузера')
        return url, [(2, SENTENCE)], []

    monkeypatch.setattr(Hub, 'web_search', search)
    monkeypatch.setattr(practice, 'read_court_url', read)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        assert 'lawyer_rf' in client.get('/api/workspace').json()['legal_agents']
        body = {'agent': 'lawyer_rf', 'conversation': True, 'message': QUERY, 'legal_practice': {'query': QUERY, 'quote': SENTENCE}}
        response = client.post('/api/chat', json=body)
        assert response.is_success
        events = [json.loads(line.removeprefix('data: ')) for line in response.text.splitlines() if line.startswith('data: ')]
        assert [event['phase'] for event in events if event['type'] == 'phase'] == ['legal_search', 'legal_verify', 'legal_word']
        assert sorted(sent) == ['site:kad.arbitr.ru ' + QUERY, 'site:ras.arbitr.ru ' + QUERY, 'site:vsrf.ru ' + QUERY]
        done = events[-1]
        assert done['type'] == 'done' and 'проверку браузера' in done['content'] and FAKE not in done['content']
        assert '[Текст акта](' + VS + '#page=2)' in done['content']
        history = client.get('/api/conversations/' + done['session_id']).json()
        assert history[-1]['_files'][0]['id'] == done['files'][0]['id']
        downloaded = client.get(done['files'][0]['url'])
        assert downloaded.is_success and 'attachment' in downloaded.headers['Content-Disposition']
        document = Document(io.BytesIO(downloaded.content))
        assert any(p.text == SENTENCE for p in document.paragraphs)
        with ZipFile(io.BytesIO(downloaded.content)) as archive:
            relations = archive.read('word/_rels/document.xml.rels').decode()
        assert VS + '#page=2' in relations and KAD in relations
        rejected = client.post('/api/chat', json={**body, 'agent': 'office_assistant'})
        assert rejected.status_code == 400
        assert 'Chrome/' in WEB_USER_AGENT


def test_uploaded_copy_is_labeled_and_never_reported_as_official_text(monkeypatch):
    class Store:
        def open(self, file_id):
            from contextlib import nullcontext
            return nullcontext(({'extension': 'pdf', 'size': 100}, io.BytesIO(b'%PDF-1.6')))
    monkeypatch.setattr(practice, 'pdf_pages', lambda raw: [(3, SENTENCE)])
    draft = practice.PracticeRequest(query=QUERY, quote=SENTENCE, uploaded_copy={'file_id': 'a' * 32, 'url': KAD})
    hit, error = practice.check_copy(Store(), draft)
    assert not error and hit.copy
    candidates = {key: ([], 'Нет ссылок в выдаче.') for key in sources.SOURCES}
    report = practice.report(draft, candidates, [hit], {})
    assert 'в загруженной копии' in report and 'Сверено по загруженной копии' in report
    assert KAD in report and KAD + '#page=' not in report


def test_report_from_a_specific_chrome_act_does_not_send_the_prompt_to_search(platform, monkeypatch):
    platform.config.connections.search.enabled = True

    def unexpected(*args):
        pytest.fail('A selected browser act should be read without contacting external services')

    monkeypatch.setattr(Hub, 'web_search', unexpected)
    monkeypatch.setattr(practice, 'read_court_url', unexpected)
    monkeypatch.setattr(practice, 'pdf_pages', lambda raw: [(3, SENTENCE)])
    assert practice.PracticeRequest(query=QUERY).specific_act is False
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        upload = client.post('/api/files', content=b'%PDF-1.6 test', headers={
            'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'act.pdf',
        })
        assert upload.is_success
        file_id = upload.json()['id']
        body = {'agent': 'lawyer_rf', 'conversation': True, 'message': QUERY,
                'legal_practice': {'query': QUERY, 'quote': SENTENCE, 'specific_act': True,
                                   'uploaded_copy': {'file_id': file_id, 'url': KAD}}}
        response = client.post('/api/chat', json=body)
        assert response.is_success
        events = [json.loads(line.removeprefix('data: ')) for line in response.text.splitlines() if line.startswith('data: ')]
        done = events[-1]
        assert done['type'] == 'done' and 'Сверено по загруженной копии' in done['content']
        assert [event['phase'] for event in events if event['type'] == 'phase'] == ['legal_verify', 'legal_word']
        word = client.get(done['files'][0]['url'])
        assert word.is_success
        document = Document(io.BytesIO(word.content))
        assert any(p.text == SENTENCE for p in document.paragraphs)


def test_browser_text_produces_word_in_the_current_dialog_without_upload(platform, monkeypatch):
    def unexpected(*args):
        pytest.fail('A selected browser text must not fetch the source or parse a PDF')

    monkeypatch.setattr(Hub, 'web_search', unexpected)
    monkeypatch.setattr(practice, 'read_court_url', unexpected)
    monkeypatch.setattr(practice, 'pdf_pages', unexpected)
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        body = {'agent': 'lawyer_rf', 'conversation': True, 'message': QUERY,
                'legal_practice': {'query': QUERY, 'quote': SENTENCE, 'specific_act': True,
                                   'browser_text': {'url': KAD, 'text': 'Дело № А50-12345/2025\n' + SENTENCE}}}
        response = client.post('/api/chat', json=body)
        assert response.is_success
        events = [json.loads(line.removeprefix('data: ')) for line in response.text.splitlines() if line.startswith('data: ')]
        done = events[-1]
        assert done['type'] == 'done' and 'Сверено по переданному тексту из Chrome' in done['content']
        assert 'стр.' not in done['content']
        word = client.get(done['files'][0]['url'])
        assert word.is_success
        assert any(p.text == SENTENCE for p in Document(io.BytesIO(word.content)).paragraphs)
        with ZipFile(io.BytesIO(word.content)) as archive:
            assert KAD in archive.read('word/_rels/document.xml.rels').decode()
        body['legal_practice']['browser_text']['pages'] = 2
        automatic = client.post('/api/chat', json=body)
        assert automatic.is_success
        assert 'Обработано страниц — 2' in automatic.text
        body['legal_practice']['browser_text']['url'] = VS
        assert client.post('/api/chat', json=body).status_code == 422
