from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.web.app import create_app
from test_auth import login


def test_single_source_save_and_check_keep_tenants_and_secrets_separate(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    app = create_app(platform)
    calls = []

    def imap_read(self, config, payload):
        calls.append((config.host, payload))
        assert config.key() == 'personal-test-password'
        if config.host == 'wrong.example':
            raise ValueError('IMAP отклонил вход')
        return {'messages': [{'subject': 'Личное письмо', 'body': 'private_sample'}]}

    monkeypatch.setattr('superagent.integrations.hub.Hub.imap_read', imap_read)
    path = '/api/connections/settings'
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        assert member.put(path + '/caldav', json={'url': 'https://calendar.example'}).is_success
        assert member.post(path + '/imap/check', json={}).status_code == 400
        assert member.put(path + '/invalid', json={}).status_code == 404
        saved = member.put(path + '/imap', json={
            'enabled': True, 'host': 'mail.example', 'username': 'member@example',
            'password': 'personal-test-password', 'folders': ['Work'],
        })
        assert saved.is_success
        assert saved.json()['password_present']
        assert 'personal-test-password' not in saved.text
        assert member.get(path).json()['connections']['caldav']['url'] == 'https://calendar.example'
        assert not owner.get(path).json()['connections']['imap']['enabled']
        assert member.post(path + '/imap/check', json={}).json() == {'ok': True, 'sample_count': 1}
        assert calls == [('mail.example', {'folder': 'Work', 'query': 'ALL', 'limit': 1})]
        bad = member.put(path + '/imap', json={'host': '', 'password': 'unsaved-test-secret'})
        assert bad.status_code == 400
        assert 'unsaved-test-secret' not in bad.text
        assert member.put(path + '/imap', json={'host': 'wrong.example'}).is_success
        rejected = member.post(path + '/imap/check', json={})
        assert rejected.status_code == 400 and rejected.json()['detail'] == 'IMAP отклонил вход'
        audit = member.get('/api/audit/overview').text
        assert 'IMAP отклонил вход' in audit
        assert 'private_sample' not in audit and 'personal-test-password' not in audit
