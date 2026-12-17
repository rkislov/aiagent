from fastapi.testclient import TestClient
from superagent.web.app import create_app


def test_temporary_chat_saves_only_metadata(platform,monkeypatch):
    marker = 'TEMPORARY_SECRET_89713'

    class Model:
        def chat(self,messages,tools):
            assert not tools
            assert [r['role'] for r in messages]==['system','user','assistant','user']
            assert messages[-1]['content']==marker
            return {'content':marker+'-reply'}

    monkeypatch.setattr('superagent.web.temporary.make_provider',lambda *_:Model())
    with TestClient(create_app(platform,authentication=False),base_url='http://localhost') as client:
        path = '/api/temporary-chat'
        draft = dict(model='demo:office',messages=['Привет','Здравствуйте',marker])
        assert client.post(path,json=dict(draft,agent='office_assistant')).status_code==422
        assert client.post(path,json=dict(draft,messages=['one','two'])).status_code==422
        assert client.post(path,json=dict(draft,model='demo:unknown')).status_code==400
        response = client.post(path,json=draft)
        assert response.is_success,response.text
        assert response.headers['cache-control']=='no-store'
        assert response.json()['text']==marker+'-reply'
        assert client.get('/api/conversations').json()==[]
        assert client.get('/api/file-library').json()==[]
        assert 'temporary_chat' in client.get('/api/audit').text
        def fail(*args):
            raise ValueError(marker)
        monkeypatch.setattr('superagent.web.temporary.make_provider',fail)
        failed = client.post(path,json=draft)
        assert failed.status_code==502 and marker not in failed.text
        for file in (platform.root/'data').rglob('*'):
            if file.is_file():
                assert marker.encode() not in file.read_bytes(),file.name


def test_temporary_masked_chat_keeps_tokens_without_tools(platform, monkeypatch):
    marker = '[[AIA-0123456789AB-PERSON-1]]'

    class Model:
        def chat(self, messages, tools):
            assert not tools
            assert '[[AIA-' in messages[0]['content']
            assert messages[-1]['content'] == marker
            return {'content': marker}

    monkeypatch.setattr('superagent.web.temporary.make_provider',lambda *_:Model())
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        response = client.post('/api/temporary-chat', json=dict(
            model='demo:office', messages=[marker], masked=True))
        assert response.status_code == 200 and response.json()['text'] == marker
        assert marker not in client.get('/api/audit').text
