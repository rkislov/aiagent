import io
import json

from docx import Document
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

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
        assert Document(io.BytesIO(downloaded.content)).paragraphs[0].text == 'Ранее сохранённый ответ.'
        assert client.get(f'/api/sessions/{agent.name}/other/messages/{message}/word').status_code == 404
