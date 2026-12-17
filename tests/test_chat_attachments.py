import json
from contextlib import closing

import pytest

from superagent.integrations.office_files import OfficeFiles
from test_background_jobs import result, web
from test_word_redline import OfficeSequence, read_call


@pytest.mark.parametrize('transport', ['stream', 'poll'])
def test_chat_accepts_many_same_named_documents_and_repeated_library_ids(platform, monkeypatch, transport):
    store = OfficeFiles(platform.root)
    keys = [store.save('test.txt', f'version {n}'.encode())['id'] for n in range(14)]
    submitted = [*keys[:8], keys[0], *keys[8:], keys[-1]]
    provider = OfficeSequence(read_call(keys[-1]))
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: provider)
    platform.config.confirmation_timeout = .05
    with web(platform) as client:
        draft = dict(conversation=True, message='Прочитай последний файл', transport=transport, files=submitted)
        response = client.post('/api/chat', json=draft)
        assert response.is_success, response.text
        if transport == 'poll':
            events = result(client, response.json())['events']
        else:
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
        assert events[-1]['type'] == 'done', events
        assert not any(event['type'] == 'confirmation' for event in events)
        read, = provider.outputs
        assert read['auto_approved'] and read['entries'][0]['value'] == 'version 13'
        history = client.get('/api/conversations/' + events[-1]['session_id']).json()
        attachments = json.loads(history[0]['content'].rsplit('\n', 1)[-1])
        assert attachments == [{'file_id': key, 'name': 'test.txt'} for key in keys]
        with closing(platform.operations.connect()) as db:
            inputs, = db.execute('SELECT files FROM run_inputs').fetchone()
            assert json.loads(inputs) == keys

        # A missing or trashed item late in the selection must reject the entire turn.
        assert client.put('/api/file-library/' + keys[-1], json={'trashed': True}).is_success
        assert client.post('/api/chat', json=draft).status_code == 400
