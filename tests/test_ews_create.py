"""EWS CreateItem requests with a simulated HTTP server. No mailbox is used."""

from xml.etree import ElementTree

import pytest
import requests

from superagent.gateway.config import ExchangeServerConfig
from superagent.integrations import exchange_ews as ews

DRAFT = {'to': ['one@example.invalid', 'two@example.invalid'], 'cc': ['copy@example.invalid'],
         'subject': 'Смета <Q4> & расходы', 'body': 'Проверить <сумму> & срок.\nСпасибо!'}
EVENT = {'calendar': '', 'subject': 'План', 'body': 'Обсуждение', 'start': '2026-12-19T00:15:00+03:00',
         'end': '2026-12-19T01:00:00+03:00', 'location': 'Зал 2'}
CONFIG = ExchangeServerConfig(enabled=True, username='example', password='sample', url='https://exchange.invalid')


def response(kind='Message', code='NoError', result='Success', item_id='Example+/='):
    return f'''<s:Envelope xmlns:s="{ews.SOAP}" xmlns:t="{ews.TYPES}" xmlns:m="{ews.MSG}">
      <s:Body><m:CreateItemResponse><m:ResponseMessages><m:CreateItemResponseMessage ResponseClass="{result}">
        <m:MessageText>internal details</m:MessageText><m:ResponseCode>{code}</m:ResponseCode>
        <m:Items><t:{kind}><t:ItemId Id="{item_id}"/></t:{kind}></m:Items>
      </m:CreateItemResponseMessage></m:ResponseMessages></m:CreateItemResponse></s:Body>
    </s:Envelope>'''


def mock_exchange(monkeypatch, xml, status=200):
    queries = []

    def post(session, url, *, data, headers, stream, allow_redirects, timeout):
        assert url == 'https://exchange.invalid/EWS/Exchange.asmx'
        assert session.verify and not session.trust_env and not allow_redirects and stream
        reply = requests.Response()
        reply._content_consumed = True
        if not data:
            assert session.auth is None and not queries
            reply.status_code = 401
            reply.headers['WWW-Authenticate'] = 'Basic, NTLM'
            return reply
        assert isinstance(session.auth, ews.HttpNtlmAuth)
        assert headers['SOAPAction'] == f'"{ews.MSG}/CreateItem"'
        envelope = ElementTree.fromstring(data)
        query, = envelope.find('s:Body', ews.NS)
        assert query.tag == f'{{{ews.MSG}}}CreateItem'
        queries.append(query)
        if isinstance(xml, Exception):
            raise xml
        reply.status_code = status
        reply._content = xml.encode()
        return reply

    monkeypatch.setattr(requests.Session, 'post', post)
    return queries


def test_draft_save_only_in_drafts(monkeypatch):
    queries = mock_exchange(monkeypatch, response())
    assert ews.create_ews_item(CONFIG, 'create_draft', DRAFT) == 'Example+/='
    query, = queries
    assert query.attrib == {'MessageDisposition': 'SaveOnly'}
    assert query.find('m:SavedItemFolderId/t:DistinguishedFolderId', ews.NS).get('Id') == 'drafts'
    message = query.find('m:Items/t:Message', ews.NS)
    assert message.findtext('t:Subject', namespaces=ews.NS) == DRAFT['subject']
    body = message.find('t:Body', ews.NS)
    assert body.get('BodyType') == 'Text' and body.text == DRAFT['body']
    for key, tag in [('to', 'ToRecipients'), ('cc', 'CcRecipients')]:
        nodes = message.findall(f't:{tag}/t:Mailbox/t:EmailAddress', ews.NS)
        assert [node.text for node in nodes] == DRAFT[key]


def test_empty_draft_recipients_omitted(monkeypatch):
    queries = mock_exchange(monkeypatch, response())
    ews.create_ews_item(CONFIG, 'create_draft', dict(DRAFT, to=[], cc=[]))
    message = queries[0].find('m:Items/t:Message', ews.NS)
    assert [node.tag for node in message] == [f'{{{ews.TYPES}}}Subject', f'{{{ews.TYPES}}}Body']


@pytest.mark.parametrize('calendar', ['', 'Calendar+/='])
def test_appointment_utc_no_invitations(monkeypatch, calendar):
    queries = mock_exchange(monkeypatch, response('CalendarItem'))
    assert ews.create_ews_item(CONFIG, 'create_event', dict(EVENT, calendar=calendar)) == 'Example+/='
    query, = queries
    assert query.attrib == {'SendMeetingInvitations': 'SendToNone'}
    folder, = query.find('m:SavedItemFolderId', ews.NS)
    tag = 'FolderId' if calendar else 'DistinguishedFolderId'
    assert folder.tag == f'{{{ews.TYPES}}}{tag}' and folder.get('Id') == (calendar or 'calendar')
    item = query.find('m:Items/t:CalendarItem', ews.NS)
    assert [node.tag.rsplit('}', 1)[-1] for node in item] == ['Subject', 'Body', 'Start', 'End', 'Location']
    assert item.findtext('t:Start', namespaces=ews.NS) == '2026-12-18T21:15:00Z'
    assert item.findtext('t:End', namespaces=ews.NS) == '2026-12-18T22:00:00Z'
    assert item.findtext('t:Location', namespaces=ews.NS) == EVENT['location']


@pytest.mark.parametrize('xml,status,reason', [
    (response(item_id=''), 200, 'не подтвердил'),
    (response(item_id='invalid id'), 200, 'не подтвердил'),
    (response().replace('</t:Message>', '<t:IsDraft>false</t:IsDraft></t:Message>'), 200, 'не подтвердил'),
    (response(kind='CalendarItem'), 200, 'не подтвердил'),
    (response(code='ErrorAccessDenied', result='Error'), 200, 'запретил доступ'),
    (response(code='ErrorInvalidRecipients'), 200, 'не подтвердил'),
    (response(), 500, 'HTTP 500'),
    ('<html>internal details', 502, 'HTTP 502'),
    (f'<s:Envelope xmlns:s="{ews.SOAP}" xmlns:e="{ews.NS["e"]}"><s:Body><s:Fault><detail>'
     '<e:ResponseCode>ErrorQuotaExceeded</e:ResponseCode></detail></s:Fault></s:Body></s:Envelope>', 500, 'недостаточно места'),
    (requests.Timeout('internal details'), 200, 'не ответил вовремя'),
])
def test_unconfirmed_writes_do_not_retry_or_expose_raw_response(monkeypatch, xml, status, reason):
    queries = mock_exchange(monkeypatch, xml, status)
    with pytest.raises(ValueError, match=reason) as error:
        ews.create_ews_item(CONFIG, 'create_draft', DRAFT)
    assert len(queries) == 1
    assert 'internal details' not in str(error.value)
    assert 'Перед повтором' in str(error.value)


def test_create_is_separate_from_read(monkeypatch):
    queries = mock_exchange(monkeypatch, response())
    with ews.ews_session(CONFIG) as read:
        with pytest.raises(ValueError, match='операция чтения'):
            read('create_draft', DRAFT)
    with pytest.raises(ValueError, match='операция записи'):
        ews.create_ews_item(CONFIG, 'send_message', DRAFT)
    with pytest.raises(ValueError, match='идентификатор'):
        ews.create_ews_item(CONFIG, 'create_event', dict(EVENT, calendar='../invalid'))
    assert not queries
