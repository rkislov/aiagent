from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from test_auth import login


ENDPOINT = '/api/privacy/word-events'
REF = {'document': 'review', 'ref': 'beefdead1234'}
READY = {**REF, 'stage': 'ready', 'applied': 104, 'skipped': 2}


def test_word_metadata_scoped_and_filtered(platform):
    auth = Auth(platform.root)
    auth.create('admin', 'admin-long-password', bootstrap=True)
    auth.create('alice', 'alice-long-password')
    app = create_app(platform)
    path = '/api/audit/overview?agent=private_word'
    with TestClient(app, base_url='http://localhost') as admin, TestClient(app, base_url='http://localhost') as alice:
        assert alice.post(ENDPOINT, json=READY).status_code == 401
        login(alice, 'alice', 'alice-long-password')
        login(admin, 'admin', 'admin-long-password')
        for data in [{**REF, 'stage':'started'}, READY, {**REF, 'stage':'saved'}]:
            r = alice.post(ENDPOINT, json=data)
            assert r.status_code == 204 and r.headers['cache-control'] == 'no-store'
        assert admin.get(path).json()['events'] == []
        assert alice.get(path + '&scope=all').status_code == 403
        rows = alice.get(path).json()['events']
        assert all(r['input'] is None and r['user'] == 'alice' for r in rows)
        assert rows[1]['output'] == READY
        report = admin.get(path + '&scope=all&account=alice').json()['events']
        assert [r['word'] for r in report] == [r['output'] for r in rows]
        assert all('output' not in r and 'word_json' not in r for r in report)
        assert admin.get(path + '&scope=all&account=admin').json()['events'] == []


def test_word_events_reject_content_and_inconsistent_metadata(platform):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as client:
        for extra in ({'filename':'secret.docx'}, {'prompt':'secret'}, {'error':'secret'}, {'paragraph':1},
                      {'ref':'secret'}, {'user':'alice'}, {'applied':True}, {'skipped':-1}, {'applied':0},
                      {'document':'summary'}, {'stage':'saved'}, {'stage':'unknown'}, {'skipped':'123'}):
            reply = client.post(ENDPOINT, json={**READY, **extra})
            assert reply.status_code == 400 and not reply.content
        assert client.post(ENDPOINT, content=b'x' * 257, headers={'Content-Type':'application/json'}).status_code == 413
        assert platform.audit.query() == []
        assert 'secret' not in (platform.root / 'data/audit.log').read_text()
        events = [
            ({**REF, 'stage':'all_skipped', 'applied':0, 'skipped':8}, 'error'),
            ({**REF, 'stage':'no_edits', 'applied':0, 'skipped':0}, 'ok'),
            ({**REF, 'stage':'cancelled'}, 'cancelled'),
            ({**REF, 'stage':'analysis_error'}, 'error'),
            ({**REF, 'stage':'build_error'}, 'error'),
            ({**REF, 'document':'summary', 'stage':'ready'}, 'ok'),
            ({**REF, 'document':'summary', 'stage':'download_started'}, 'ok'),
            ({**REF, 'stage':'download_error'}, 'error'),
            ({**REF, 'stage':'download_cancelled'}, 'cancelled'),
        ]
        for data, _ in events:
            assert client.post(ENDPOINT, json=data).status_code == 204
        assert [(row['output'], row['status']) for row in reversed(platform.audit.query())] == events
