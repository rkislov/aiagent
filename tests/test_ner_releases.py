from test_admin_confirmation import admin, approve, challenge, use_session, HEADER, CONFIRM, OLD_PASSWORD

URL = '/api/model-center/ner'
CURRENT = '/api/privacy/ner'


def sample():
    return dict(format=1, revision=0, weights=[12]*798, reviewed=3, expected=8, hits=7,
                extra=0, previous_hits=6, previous_extra=1)


def test_ner_publication_requires_admin_review_and_allows_rollback(admin):
    c, _, signer, codes, member, _ = admin
    backup = iter(codes[1:])

    def fallback(item):
        result = c.post(CONFIRM, json={'binding':item['binding'], 'password':OLD_PASSWORD, 'code':next(backup)})
        assert result.is_success
        return {HEADER:result.json()['ticket']}

    initial = c.get(CURRENT).json()
    assert initial == dict(format=1, revision=0, weights=None)
    draft = sample()
    proof = approve(c, signer, challenge(c.post(URL, json=draft)))
    assert c.get(CURRENT).json() == initial
    published = c.post(URL, json=draft, headers=proof)
    assert published.is_success
    assert c.post(URL, json=draft, headers=proof).status_code == 403
    rev = published.json()['revision']
    state = c.get(URL).json()
    assert state['history'][0]['reviewed'] == 3
    assert 'weights' not in state['history'][0]
    assert c.get(CURRENT).json() == dict(format=1, revision=rev, weights=draft['weights'])
    stale = fallback(challenge(c.post(URL, json=draft)))
    assert c.post(URL, json=draft, headers=stale).status_code == 409

    def restore(previous, target):
        body = dict(revision=previous, version=target)
        path = URL + '/restore'
        ticket = fallback(challenge(c.post(path, json=body)))
        result = c.post(path, json=body, headers=ticket)
        assert result.is_success
        return result.json()['revision']

    restored = restore(rev, 0)
    assert c.get(CURRENT).json()['weights'] is None
    latest = restore(restored, rev)
    use_session(c, member)
    assert c.get(URL).status_code == 403
    assert c.post(URL, json=draft).status_code == 403
    assert c.post(URL+'/restore', json=dict(revision=latest, version=0)).status_code == 403
    assert c.get(CURRENT).json() == dict(format=1, revision=latest, weights=draft['weights'])


def test_ner_publication_refuses_text_wrong_shape_and_regressions(admin):
    c, *_ = admin
    for changes in [dict(text='CONTROL_EXAMPLE'), dict(weights=['CONTROL_EXAMPLE']*798),
                    dict(weights=[0]), dict(weights=[1000001]*798), dict(reviewed=0),
                    dict(extra=2), dict(hits=5), dict(hits=9), dict(format=2)]:
        response = c.post(URL, json={**sample(), **changes})
        assert response.status_code == 422
        assert 'CONTROL_EXAMPLE' not in response.text
    assert not c.get(URL).json()['history']
