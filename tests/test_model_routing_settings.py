import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.core.providers.pool import resolve_provider
from superagent.gateway.config import Config, ModelRoutingSettings, ProviderConfig, load_config
from superagent.gateway.model_lists import save_models, snapshot
from superagent.settings import public, update
from superagent.web.app import create_app
from superagent.web.routing import catalog
from test_user_admin_sharing import enroll


@pytest.mark.parametrize('bad', [
    {'input_usd': 0}, {'output_usd': 1}, {'input_usd': -1, 'output_usd': 0},
    {'input_usd': float('nan'), 'output_usd': 1}, {'input_usd': 1, 'output_usd': float('inf')},
    {'input_usd': True, 'output_usd': 0}, {'quality': 'fast'}, {'speed_ms': 0},
    {'speed_ms': 1.5}, {'speed_ms': 3_600_001}, {'speed_ms': True},
    {'vision': 'false'}, {'trusted': 'true'}, {'enabled': 1}, {'trust': True},
])
def test_bad_routing_settings(bad):
    with pytest.raises(ValueError):
        ModelRoutingSettings(**bad)


def test_routing_is_scoped_to_chat_model_in_connection():
    provider = ProviderConfig(models=['small'], privacy_model='small')
    assert provider.routing == {}
    assert ModelRoutingSettings().model_dump() == {
        'quality':'auto', 'enabled':True, 'input_usd':None, 'output_usd':None,
        'speed_ms':None, 'vision':None, 'trusted':False,
    }
    for model in ('SMALL', 'nonexistent', 'gpt-image-1', 'text-embedding-3-small', ''):
        with pytest.raises(ValueError):
            ProviderConfig(models=['small', 'gpt-image-1', 'text-embedding-3-small', ''],
                           routing={model: {'trusted': True}})
    with pytest.raises(ValueError):
        ProviderConfig(type='demo', models=['office'], routing={'office': {'trusted':True}})


def test_discovery_preserves_only_retained_ids(platform):
    config = {'models':['a','b'], 'routing':{'a':{'enabled':False}, 'b':{'trusted':True}}}
    update(platform, {'providers':{'custom':config}})
    for models in (['a', 'c'], ['a', 'b', 'c']):
        save_models(platform, 'custom', 'https://api.openai.com/v1', models, snapshot(platform.config,'custom'))
        saved = load_config(platform.root).providers['custom']
        assert saved.models == models
        assert saved.routing == {'a':ModelRoutingSettings(enabled=False)}


@pytest.mark.parametrize('changed', [{'base_url':'https://other.invalid'}, {'verify_tls':False}, {'type':'anthropic'}])
def test_cannot_inherit_trust_after_endpoint_change(platform, changed):
    update(platform, {'providers':{'example':{'models':['a'], 'routing':{'a':{'trusted':True}}}}})
    draft = public(platform.config)
    draft['providers']['example'].update(changed)
    with pytest.raises(ValueError, match='заново'):
        update(platform, draft)
    draft['providers']['example']['routing']['a']['trusted'] = False
    update(platform, draft)
    assert not load_config(platform.root).providers['example'].routing['a'].trusted


def test_admin_routing_roundtrip_and_pool_without_credentials(platform):
    auth = Auth(platform.root)
    _, owner, _ = enroll(auth, 'owner')
    member, token, _ = enroll(auth, 'member')
    rule = dict(quality='advanced', input_usd=0, output_usd=0.25, speed_ms=940, vision=True, trusted=True, enabled=True)
    provider = dict(type='openai', base_url='https://corp.invalid/v1', api_key='server-only',
                    models=['fine:tuned'], routing={'fine:tuned':rule})
    with TestClient(create_app(platform), base_url='http://localhost') as client:
        client.cookies.set('session', owner)
        response = client.put('/api/settings', json={'providers':{'corp':provider}})
        assert response.status_code == 200 and 'server-only' not in response.text
        result = client.get('/api/settings')
        assert result.json()['providers']['corp']['routing'] == provider['routing']
        assert 'server-only' not in result.text
        bad = result.json()
        bad['providers']['corp']['routing']['oops'] = {'trusted':True}
        error = client.put('/api/settings', json=bad)
        assert error.status_code == 400 and 'server-only' not in error.text
        client.cookies.set('session', token)
        assert client.put('/api/settings', json={'providers':{'corp':provider}}).status_code == 403
        assert 'server-only' not in client.get('/api/settings').text
        shared = resolve_provider(auth.service(member).config, 'corp')
        assert shared.routing['fine:tuned'].model_dump() == rule
        assert shared.privacy_model is None
        # A personal connection with the same alias must not inherit trust.
        personal = dict(provider, api_key='member-only', routing={})
        assert client.put('/api/settings', json={'providers':{'corp':personal}}).status_code == 200
        assert not resolve_provider(Auth(platform.root).service(member).config, 'corp').routing


def test_keyless_custom_servers_require_explicit_tuning():
    provider = ProviderConfig(base_url='http://localhost:9000/v1', api_key_env=None, models=['a','b','c'],
                              routing={'a':{}, 'b':{'enabled':False}})
    assert provider.keyless_routing('a')
    assert not provider.keyless_routing('b') and not provider.keyless_routing('c')
    options = catalog(Config(providers={'local':provider}), admin=True)
    assert [option['model'] for option in options] == ['local:a']
    for base in ('https://api.openai.com/v1', 'https://api.deepseek.com'):
        assert not ProviderConfig(base_url=base, models=['m'], routing={'m':{}}).keyless_routing('m')
    with pytest.raises(ValueError):
        ProviderConfig(base_url='http://localhost:9000/v1', models=['bge-small'], routing={'bge-small':{}})
