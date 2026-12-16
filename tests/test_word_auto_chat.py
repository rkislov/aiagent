"""Word skills are chosen per request, before the model runs and when writing the file."""
import io

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from fastapi.testclient import TestClient

from superagent.gateway.chat_guides import STARTERS
from superagent.integrations.office_files import OfficeFiles
from superagent.web.app import create_app
from test_conversations_poll import Recorder
from test_runner import Scripted, call


WORD_GUIDES = {name for name in STARTERS if name.startswith('starter:word-')}
RESUME = 'Составь резюме на должность аналитика и сохрани в Word.'


def _active(messages):
    instructions = '\n'.join(m['content'] for m in messages if m['role'] == 'system')
    return {name for name in WORD_GUIDES if name in instructions or STARTERS[name].instructions in instructions}


@pytest.mark.parametrize('message, expected', [
    (RESUME, 'starter:word-resume'),
    ('Подготовь аналитический отчёт по расходам в DOCX.', 'starter:word-report'),
    ('Составь деловое письмо поставщику в Word.', 'starter:word-business'),
], ids=['resume', 'report', 'business'])
def test_auto_guide_applies_only_to_the_requested_turn(platform, message, expected):
    recorder = Recorder()
    for text in (message, 'Сколько минут в одном часе?'):
        list(platform.runner.run_conversation(text, 'demo:office', session_id='same', provider=recorder))
    (first, tools), (following, default_tools) = recorder.calls
    assert _active(first) == {expected}
    assert first[-1]['content'] == message
    assert not _active(following)
    assert {t['function']['name'] for t in tools} == {t['function']['name'] for t in default_tools}
    assert not OfficeFiles(platform.root).list()


@pytest.mark.parametrize('message', [
    'Составь краткое резюме статьи.',
    'Прочитай договор и укажи срок оплаты.',
    'Подготовь аналитический отчёт здесь в чате, не создавай Word.',
], ids=['article-summary', 'read-only', 'opt-out'])
def test_summary_reading_and_opt_out_do_not_request_docx(platform, message):
    recorder = Recorder()
    list(platform.runner.run_conversation(message, 'demo:office', provider=recorder))
    assert not _active(recorder.calls[0][0])


def test_explicit_word_guide_wins_in_attached_agent(platform):
    recorder = Recorder()
    list(platform.runner.run_conversation(
        RESUME, 'demo:office', attached_agent='office_assistant', provider=recorder,
        selected_guides=['starter:word-business'],
    ))
    messages, _ = recorder.calls[0]
    assert _active(messages) == {'starter:word-business'}
    assert messages[0]['content'].count(STARTERS['starter:word-business'].instructions) == 1


def test_word_add_in_keeps_its_review_only_tools(platform):
    recorder = Recorder()
    list(platform.runner.run_conversation(
        RESUME, 'demo:office', word_file='a' * 32, source='word', provider=recorder,
    ))
    messages, tools = recorder.calls[0]
    assert {tool['function']['name'] for tool in tools} == {'office_read', 'office_redline'}
    assert not _active(messages)


def test_auto_guide_and_selected_guide_are_both_recorded(platform, monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: recorder)
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as web:
        result = web.post('/api/chat', json={
            'conversation': True, 'session_id': 'auto', 'message': 'Сделай отчёт по договору в Word',
            'selected_guides': ['starter:summary'], 'word_report': True,
        })
        assert result.is_success, result.text
        run, = web.get('/api/operations/runs').json()['runs']
        assert run['versions']['guides'] == {
            key: STARTERS[key].version for key in ('starter:summary', 'starter:word-report')
        }
        answer = web.get('/api/conversations/auto').json()[-1]
        assert answer['_word_layout'] == 'report'
        assert answer['_word_guide_title'] == STARTERS['starter:word-report'].title
        assert len(recorder.calls) == 1


@pytest.mark.parametrize('layout', [None, 'standard'])
def test_resume_layout_reaches_downloadable_docx_without_model_hint(platform, layout):
    # Deliberately omit the usual resume headings and any hint in the file name.
    content = {'blocks': [
        {'type': 'heading', 'level': 2, 'text': 'Компания | Аналитик'},
        {'type': 'paragraph', 'text': 'Январь 2020 — май 2023\nОтвечал за подготовку отчётов.'},
    ]}
    if layout is not None:
        content['layout'] = layout
    provider = Scripted([
        call('office_create', {'format': 'docx', 'name': 'Итог.docx', 'content': content}),
        {'role': 'assistant', 'content': 'Готово.'},
    ])
    events = list(platform.runner.run_conversation(RESUME, 'demo:office', provider=provider))
    result, = [e for e in events if e['type'] == 'skill_result']
    assert result['status'] == 'ok', result
    _, raw = OfficeFiles(platform.root).read(result['output']['file']['id'])
    document = Document(io.BytesIO(raw))
    section = document.sections[0]
    assert (round(section.page_width.mm), round(section.page_height.mm)) == (210, 297)
    assert [p.text for p in document.paragraphs] == [
        'Компания', 'Аналитик', 'Январь 2020 — май 2023', 'Отвечал за подготовку отчётов.',
    ]
    assert [p.style.name for p in document.paragraphs[1:3]] == ['Role', 'Period']
    assert all(p.alignment != Align.JUSTIFY for p in document.paragraphs)
