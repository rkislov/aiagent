import io
import json
import time

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from fastapi.testclient import TestClient
from PIL import Image

from superagent.auth import Auth
from superagent.integrations.office import create_bytes
from superagent.integrations.office_files import MIME
from superagent.web.app import create_app
from test_user_admin_sharing import enroll


REPORT = '''# Анализ приложенного документа

## Выводы

В документе **два раздела**. См. [Источник](https://example.com/reference).

3. Проверить сроки.
4. Сопоставить основания.

| Вопрос | Вывод |
| --- | --- |
| Срок | Требует проверки |
'''


def test_attachment_answer_downloads_as_word_and_stays_private(platform, monkeypatch):
    auth = Auth(platform.root)
    _, owner_session, _ = enroll(auth, 'report_owner')
    _, other_session, _ = enroll(auth, 'report_other')
    original = create_bytes('docx', {'blocks': [{'type': 'paragraph', 'text': 'Тестовый источник'}]})

    class Provider:
        def chat(self, messages, tools):
            assert 'отдельным отчётом Word' in messages[0]['content']
            assert 'source.docx' in messages[-1]['content']
            return {'role': 'assistant', 'content': REPORT}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Provider())
    with TestClient(create_app(platform), base_url='https://localhost') as client:
        client.cookies.set('session', owner_session, domain='localhost.local')
        uploaded = client.post('/api/files', content=original, headers={
            'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'source.docx',
        })
        assert uploaded.is_success, uploaded.text
        file = uploaded.json()
        ran = client.post('/api/chat', json={
            'conversation': True, 'message': 'Подготовь аналитику', 'files': [file['id']], 'word_report': True,
        })
        done = [json.loads(line[6:]) for line in ran.text.splitlines() if line.startswith('data: ')][-1]
        assert done['content'] == REPORT and done['word_report'] is True
        path = f"/api/conversations/{done['session_id']}"
        history = client.get(path).json()
        assert history[-1]['_word_report'] is True
        assert client.get(path + '/messages/1/word').status_code == 404
        assert client.get(file['url']).content == original

        url = f"{path}/messages/{done['message_id']}/word"
        response = client.get(url)
        assert response.is_success and response.headers['content-type'] == MIME['docx']
        assert response.headers['content-disposition'].endswith('.docx')
        assert response.headers['cache-control'] == 'no-store'
        report = Document(io.BytesIO(response.content))
        assert report.paragraphs[0].text == 'Анализ приложенного документа'
        assert report.paragraphs[0].style.name == 'Title'
        assert report.paragraphs[1].style.name == 'Heading 2'
        assert all(paragraph.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY for paragraph in report.paragraphs[2:])
        assert report.paragraphs[2].runs[0]._r.xpath('./w:tab')
        assert not report.paragraphs[3]._p.xpath('./w:r/w:tab')
        assert report.paragraphs[2].hyperlinks[0].url == 'https://example.com/reference'
        assert any(run.bold and run.text == 'два раздела' for run in report.paragraphs[2].runs)
        assert report.paragraphs[3].style.name == 'List Number'
        assert report.part.numbering_part.element.xpath('.//w:startOverride')[-1].get(qn('w:val')) == '3'
        assert report.tables[0].cell(1, 1).text == 'Требует проверки'

        client.cookies.set('session', other_session, domain='localhost.local')
        assert client.get(url).status_code == 404
        client.cookies.clear()
        assert client.get(url).status_code == 401


def test_preexisting_agent_answer_can_be_downloaded(platform):
    agent = platform.registry.build('office_assistant')
    memory = platform.runner.memory(agent)
    memory.ensure('old', agent.name, 'Старая аналитика')
    message = memory.append('old', {'role': 'assistant', 'content': 'Ранее сохранённый ответ.'})
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        downloaded = client.get(f'/api/sessions/{agent.name}/old/messages/{message}/word')
        assert downloaded.is_success, downloaded.text
        assert Document(io.BytesIO(downloaded.content)).paragraphs[0].text == '\tРанее сохранённый ответ.'
        assert client.get(f'/api/sessions/{agent.name}/other/messages/{message}/word').status_code == 404


def test_answer_pdf_preserves_a4_table_links_and_workspace_image(platform, monkeypatch):
    image_id = 'a' * 32
    directory = platform.root / 'data' / 'images'
    directory.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (160, 90), 'white').save(directory / f'{image_id}.png')

    def convert(extension, source):
        assert extension == 'docx'
        document = Document(source)
        section = document.sections[0]
        assert round(section.page_width.mm) == 210
        assert round(section.page_height.mm) == 297
        assert document.tables[0].cell(1, 1).text == 'Требует проверки'
        assert document.paragraphs[2].hyperlinks[0].url == 'https://example.com/reference'
        assert len(document.inline_shapes) == 1
        assert document.inline_shapes[0]._inline.docPr.get('descr') == 'Чертёж'
        return b'%PDF-1.4\n%%EOF'

    monkeypatch.setattr('superagent.integrations.pdf_report.export_pdf', convert)
    memory = platform.runner.conversation_memory()
    memory.ensure('pdf-report', '__conversation__', 'Отчёт PDF')
    message = memory.append('pdf-report', {
        'role': 'assistant',
        'content': REPORT + f'\n![Чертёж](/api/images/{image_id})\n',
    })
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as client:
        path = f'/api/conversations/pdf-report/messages/{message}/pdf'
        response = client.get(path)
        assert response.is_success and response.content.startswith(b'%PDF')
        assert response.headers['content-type'] == 'application/pdf'
        assert response.headers['content-disposition'].endswith('.pdf')
        assert response.headers['cache-control'] == 'no-store'
        assert client.get(path.replace('pdf-report', 'wrong-dialog')).status_code == 404


def test_document_citation_opens_exact_private_fragment_from_chat_and_word(platform, monkeypatch):
    auth = Auth(platform.root)
    _, owner_session, _ = enroll(auth, 'citation_owner')
    _, other_session, _ = enroll(auth, 'citation_other')
    original = create_bytes('docx', {'blocks': [
        {'type': 'paragraph', 'text': 'Первый абзац'},
        {'type': 'paragraph', 'text': 'Срок ответа — 10 рабочих дней.'},
    ]})

    class Provider:
        def chat(self, messages, tools):
            readings = [m for m in messages if m.get('role') == 'tool' and m.get('name') == 'office_read']
            if readings:
                entry = json.loads(readings[-1]['content'])['entries'][0]
                assert entry['value'] == 'Срок ответа — 10 рабочих дней.'
                return {'role': 'assistant', 'content': f"Цитата «{entry['value']}» {entry['citation']}. [[D999]]"}
            attached = json.loads(messages[-1]['content'].split('\n')[-1])[0]
            return {'role': 'assistant', 'content': None, 'tool_calls': [{
                'id': 'read', 'type': 'function', 'function': {'name': 'office_read', 'arguments': json.dumps({
                    'file_id': attached['file_id'], 'offset': 1, 'limit': 1,
                })},
            }]}

    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: Provider())
    with TestClient(create_app(platform), base_url='https://localhost') as client:
        client.cookies.set('session', owner_session, domain='localhost.local')
        uploaded = client.post('/api/files', content=original, headers={
            'Content-Type': 'application/octet-stream', 'X-Office-Filename': 'source%5B1%5D.docx',
        }).json()
        run = client.post('/api/chat', json={
            'conversation': True, 'transport': 'poll', 'message': 'Подготовь аналитику',
            'files': [uploaded['id']], 'word_report': True,
        }).json()
        events = []
        for _ in range(100):
            update = client.get('/api/chat/runs/' + run['run_id']).json()
            events.extend(update['events'])
            assert not any(event['type'] == 'confirmation' for event in update['events'])
            if update['done']:
                break
            time.sleep(.015)
        read, = [event for event in events if event['type'] == 'skill_result' and event['skill'] == 'office_read']
        assert read['status'] == 'ok' and read['output']['file']['id'] == uploaded['id']
        done = next(event for event in events if event['type'] == 'done')
        source = f"/?source={uploaded['id']}&fragment=2"
        assert rf'[source\[1\].docx, абзац 2]({source})' in done['content']
        assert 'ссылка на фрагмент не подтверждена' in done['content'] and '[[D999]]' not in done['content']

        path = f"/api/files/{uploaded['id']}/fragments/2"
        fragment = client.get(path).json()
        assert fragment['location'] == 'абзац 2'
        assert fragment['text'] == 'Срок ответа — 10 рабочих дней.'
        assert fragment['download'] == uploaded['url']
        url = f"/api/conversations/{done['session_id']}/messages/{done['message_id']}/word"
        document = Document(io.BytesIO(client.get(url).content))
        assert document.paragraphs[0].hyperlinks[0].url == 'https://localhost' + source
        assert document.paragraphs[0].hyperlinks[0].text == 'source[1].docx, абзац 2'

        follow_up = client.post('/api/chat', json={
            'conversation': True, 'session_id': done['session_id'], 'message': 'Уточни срок из того же абзаца',
        })
        repeated = [json.loads(line[6:]) for line in follow_up.text.splitlines() if line.startswith('data: ')][-1]
        assert repeated['type'] == 'done' and source in repeated['content']

        client.cookies.set('session', other_session, domain='localhost.local')
        assert client.get(path).status_code == 404
        client.cookies.clear()
        assert client.get(path).status_code == 401
