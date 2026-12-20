import base64
import os
from contextlib import closing

from test_admin_confirmation import admin, approve, challenge, use_session

PATH = '/api/model-center/ner/vault'


def blob(length):
    return base64.b64encode(os.urandom(length)).decode('ascii')


def test_vault_is_personal_conflict_safe_and_removal_requires_approval(admin):
    c, uid, signer, _, member, auth = admin
    initial = c.get(PATH)
    assert initial.headers['cache-control'] == 'no-store'
    owner = initial.json()['owner']
    draft = dict(owner=owner, revision='1'*32, previous=None, salt=blob(16), iv=blob(12), ciphertext=blob(90))
    assert c.put(PATH, json={**draft, 'owner': uid}).status_code == 409
    for changes in [dict(text='CONTROL_EXAMPLE'), dict(iv='+'*15), dict(ciphertext='?'*64), dict(salt='0'*24)]:
        response = c.put(PATH, json={**draft, **changes})
        assert response.status_code == 422
        assert 'CONTROL_EXAMPLE' not in response.text
    assert c.put(PATH, json=draft).is_success
    assert c.put(PATH, json=draft).status_code == 409
    assert 'ciphertext' not in c.get(PATH).json()
    assert c.get(PATH+'?data=true').json()['ciphertext'] == draft['ciphertext']
    nxt = {**draft, 'previous': draft['revision'], 'revision':'2'*32, 'iv':blob(12), 'ciphertext':blob(92)}
    assert c.put(PATH, json=nxt).is_success
    assert c.put(PATH, json={**nxt, 'revision':'3'*32}).status_code == 409
    remove = PATH+'/remove'
    target = {'revision':nxt['revision']}
    proof = approve(c, signer, challenge(c.post(remove, json=target)))
    assert c.post(remove, json=target, headers=proof).is_success
    assert c.get(PATH).json()['revision'] is None
    assert c.put(PATH, json=nxt).status_code == 409
    assert c.put(PATH, json=draft).is_success
    use_session(c, member)
    assert c.get(PATH+'?data=true').status_code == 403
    assert c.put(PATH, json=draft).status_code == 403
    assert c.post(remove,json=target).status_code == 403
    with closing(auth.connect()) as db, db:
        db.execute('UPDATE users SET admin=1 WHERE id=?',(uid,))
    assert c.get(PATH+'?data=true').json()['revision'] is None
    assert c.put(PATH, json=draft).status_code == 409
    assert c.put(PATH, json={**draft,'owner':uid,'ciphertext':blob(93)}).is_success
    with closing(auth.connect()) as db:
        assert db.execute('SELECT COUNT(*) FROM ner_vaults').fetchone()[0] == 2
