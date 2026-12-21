import base64
import hashlib
import time
from urllib.parse import urlsplit, parse_qs

import jwt
import pyotp
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.directory_auth import Directory
from superagent.identity import Keycloak
from superagent.web.app import create_app
from test_admin_password_key import use_session
from test_passkeys_api import ORIGIN, registration, authentication
from test_user_admin_sharing import enroll


ROOT = '/api/admin/identity'
SECRET = 'test-secret-only'
ISSUER = 'https://sso.example.org/realms/staff'
LDAP = dict(type='ad', url='ldaps://dc.example.org', bind_dn='cn=reader,dc=example',
            base_dn='dc=example', enabled=True, secret=SECRET)
OIDC = dict(issuer=ISSUER,client_id='aiagent',group='/staff',enabled=True,secret=SECRET)


def approved(client, path, body, code, method='PUT'):
    result = client.request(method, path, json=body)
    assert result.status_code == 428, result.text
    proof = dict(binding=result.json()['confirmation']['binding'],password='very-long-password',code=code)
    ticket = client.post('/api/admin/confirm', json=proof)
    assert ticket.is_success, ticket.text
    return client.request(method,path,json=body,headers={'X-Aiagent-Admin-Ticket':ticket.json()['ticket']})


def test_web_directory(platform,monkeypatch):
    auth = Auth(platform.root)
    _,session,codes = enroll(auth,'admin')
    _,member,_ = enroll(auth,'member')
    calls=[]
    monkeypatch.setattr(Directory,'check',lambda self: calls.append(self.service_password()))
    with TestClient(create_app(platform),base_url=ORIGIN) as c:
        assert c.get(ROOT).status_code==401
        use_session(c,member)
        assert c.get(ROOT).status_code==403
        assert c.put(ROOT+'/ldap',json=LDAP).status_code==403
        use_session(c,session)
        assert approved(c,ROOT+'/ldap/test',LDAP,codes[0],'POST').is_success
        assert not c.get('/api/auth/state').json()['directory_enabled']
        result=approved(c,ROOT+'/ldap',LDAP,codes[1])
        assert result.is_success and SECRET not in result.text
        assert SECRET not in c.get(ROOT).text
        with auth.connect() as db:
            raw, = db.execute("SELECT config FROM identity_settings WHERE kind='ldap'").fetchone()
            assert SECRET not in raw and LDAP['url'] not in raw
        assert Auth(platform.root).directory.service_password()==SECRET
        assert c.get('/api/auth/state').json()['directory_enabled']
        assert approved(c,ROOT+'/ldap',dict(LDAP,secret='',url='ldaps://other.example.org'),codes[2]).status_code==400
        assert calls==[SECRET,SECRET]
        assert approved(c,ROOT+'/ldap',dict(LDAP,secret='',enabled=False),codes[3]).is_success
        assert not c.get('/api/auth/state').json()['directory_enabled']
        assert Auth(platform.root).directory is None
        key = auth.db.with_name('identity.key')
        key.rename(key.with_suffix('.backup'))
        assert not Auth(platform.root).identity.settings['ldap'].secret.get_secret_value()
        assert not key.exists()


def test_file_config_takes_precedence(platform,monkeypatch):
    monkeypatch.setenv('AIAGENT_LDAP_CONFIG',str(platform.root/'missing.yml'))
    auth=Auth(platform.root)
    user,_,_=enroll(auth,'admin')
    with pytest.raises(ValueError,match='AIAGENT_LDAP_CONFIG'):
        auth.identity.update('ldap',LDAP,user['id'])
    assert auth.directory is None


def test_keycloak_code_flow(platform,monkeypatch):
    auth=Auth(platform.root)
    admin,session,codes=enroll(auth,'admin')
    signer=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    key=jwt.algorithms.RSAAlgorithm.to_jwk(signer.public_key(),as_dict=True)
    state={}
    def request(self,path,data=None):
        if 'well-known' in path:
            prefix=ISSUER+'/protocol/openid-connect/'
            return dict(issuer=ISSUER,authorization_endpoint=prefix+'auth',token_endpoint=prefix+'token',jwks_uri=prefix+'certs')
        if path.endswith('/certs'):
            return {'keys':[dict(key,kid='one')]}
        assert data['client_secret']==SECRET and data['redirect_uri']==ORIGIN+'/auth/keycloak/callback'
        assert base64.urlsafe_b64encode(hashlib.sha256(data['code_verifier'].encode()).digest()).decode().strip('=')==state['code_challenge']
        claims=dict(sub='321',preferred_username='admin',aud='aiagent',iss=ISSUER,azp='aiagent',
                    nonce=state['nonce'],groups=['/staff'],iat=int(time.time()),exp=int(time.time())+120)
        if data['code']=='denied': claims['groups']=[]
        if data['code']=='wrong': claims['nonce']='different'
        if data['code']=='invalid': claims['iss']='https://somewhere-else.example'
        return {'id_token':jwt.encode(claims,signer,algorithm='RS256',headers={'kid':'one'})}
    monkeypatch.setattr(Keycloak,'_request',request)
    with TestClient(create_app(platform),base_url=ORIGIN) as c:
        use_session(c,session)
        assert approved(c,ROOT+'/keycloak',OIDC,codes[0]).is_success
        c.cookies.clear()
        assert c.get('/api/auth/state').json()['keycloak_enabled']
        for code,status in [('denied',403),('wrong',400),('invalid',400),('ok',200)]:
            url=c.post('/api/auth/keycloak/start',json={}).json()['url']
            assert SECRET not in url
            state.update({k:v[0] for k,v in parse_qs(urlsplit(url).query).items()})
            assert state['code_challenge_method']=='S256'
            body={'state':state['state'],'code':code}
            response=c.post('/api/auth/keycloak/finish',json=body)
            assert response.status_code==status,response.text
            assert c.post('/api/auth/keycloak/finish',json=body).status_code==400
        assert not c.get('/api/auth/state').json()['authenticated']
        challenge=response.json()
        assert c.post('/api/auth/verify',json={'challenge':challenge['challenge'],
                    'code':pyotp.TOTP(challenge['secret']).now()}).is_success
        user=c.get('/api/auth/state').json()['user']
        assert not user['admin'] and user['id']!=admin['id'] and user['username']=='keycloak:admin'
        token=c.cookies.get('session')
        assert Auth(platform.root).user(token)['id']==user['id']
        c.cookies.clear()
        use_session(c,session)
        assert approved(c,ROOT+'/keycloak',dict(OIDC,enabled=False,secret=''),codes[1]).is_success
        assert not Auth(platform.root).user(token)


def test_mobile_unlock(platform):
    auth=Auth(platform.root)
    auth.create('mobile','device-test-password')
    signer=ec.generate_private_key(ec.SECP256R1())
    with TestClient(create_app(platform),base_url=ORIGIN) as c:
        assert c.get('/static/manifest.webmanifest').json()['display']=='standalone'
        assert c.get('/sw.js').status_code==200
        challenge=c.post('/api/auth/login',json={'username':'mobile','password':'device-test-password'}).json()
        result=c.post('/api/auth/verify',json=dict(challenge=challenge['challenge'],
                      code=pyotp.TOTP(challenge['secret']).now(), mobile=True)).json()
        opts=result['registration']
        assert opts['authenticatorSelection']['authenticatorAttachment']=='platform'
        assert opts['authenticatorSelection']['userVerification']=='required'
        assert c.post('/api/passkeys/verify',json={'credential':registration(signer,opts)}).is_success
        for verified in (False,True):
            options=c.post('/api/passkeys/unlock/options',json={}).json()
            assert options['userVerification']=='required'
            proof={'credential':authentication(signer,options,None,verified=verified)}
            assert c.post('/api/passkeys/unlock/verify',json=proof).is_success==verified
            assert c.post('/api/passkeys/unlock/verify',json=proof).status_code==403
