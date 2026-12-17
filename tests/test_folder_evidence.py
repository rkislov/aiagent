from threading import Event

import pytest

from superagent.core.folder_context import execute_index
from superagent.core.folder_questions import collect_evidence
from superagent.core.model_policy import model_scope
from superagent.integrations import folder_index
from superagent.integrations.smart_folders import SmartFolders
from superagent.web.file_library import _move


def _add(folders, folder, name, text):
    key = folders.store.save(name + '.txt', text.encode())['id']
    folders.add(folder, [key])
    return key


def test_folder_evidence_scope_and_readability(platform):
    folders = SmartFolders(platform.root)
    target = folders.save('Поставки')['id']
    _add(folders, folders.save('Другое')['id'], 'чужой', 'Срок поставки — март')

    def ask():
        return collect_evidence(folders, target, platform.config, 'Срок поставки?', Event())

    with pytest.raises(ValueError, match='нет документов'):
        ask()
    trashed = _add(folders, target, 'старый', 'Срок поставки — апрель')
    _move(platform.root, trashed, True)
    damaged = _add(folders, target, 'повреждённый', 'исходник')
    folders.store.path(damaged).write_bytes(b'different')
    with pytest.raises(ValueError, match='прочитать'):
        ask()
    key = _add(folders, target, 'договор', 'Срок поставки — май.\nТолько при предоплате.')
    result = ask()
    assert result['total'] == 2 and result['partial'] and not result['semantic']
    assert [s['file_id'] for s in result['sources']] == [key]
    source = result['sources'][0]
    assert (source['fragment'], source['end']) == (1, 2) and source['name'] == 'договор.txt'
    assert 'май' in source['text'] and 'при предоплате' in source['text']


def test_folder_evidence_late_match_and_neighbouring_text(platform):
    folders = SmartFolders(platform.root)
    folder = folders.save('Договор')['id']
    text = ('Положение ' * 168 + '\n') * 22 + 'Особая неустойка за просрочку поставки.\n'
    _add(folders, folder, 'условия', text)
    _add(folders, folder, 'дополнение', 'Не применяется с марта.')
    result = collect_evidence(folders, folder, platform.config, 'Неустойка за просрочку?', Event())
    assert result['partial'] and not result['semantic']
    first, second = result['sources'][:2]
    assert 'Особая неустойка' in first['text'] and first['fragment'] > 15
    assert second['fragment'] == first['fragment'] - 1
    assert any('марта' in s['text'] for s in result['sources'])
    assert sum(len(s['text']) for s in result['sources']) <= 20_000


def test_folder_evidence_mixed_index_outage_and_privacy(platform, monkeypatch):
    folders = SmartFolders(platform.root)
    folder = folders.save('Акты')['id']
    key = _add(folders, folder, 'первый', 'Дата приёмки 17 мая.')
    config = platform.config
    config.embeddings.enabled = True
    seen = []

    def embed(config, chunks, **kwargs):
        seen.extend(chunks)
        return [[1., 0.] for _ in chunks]

    monkeypatch.setattr(folder_index, 'embed', embed)
    question = 'Когда подписали?'

    def ask():
        return collect_evidence(folders, folder, config, question, Event())

    assert not ask()['semantic'] and not seen
    folders.configure_index(folder, config, True)
    assert execute_index(platform, Event())
    pending = _add(folders, folder, 'второй', 'Подпись Петрова.')
    original = folders.store.extract

    def extract(row, stream):
        assert row['id'] != key, 'indexed text was already extracted'
        return original(row, stream)

    monkeypatch.setattr(folders.store, 'extract', extract)
    seen.clear()
    result = ask()
    assert result['semantic'] and not result['partial'] and seen == [question]
    assert [s['file_id'] for s in result['sources']] == [key, pending]
    seen.clear()
    with model_scope(mode='local'):
        assert not ask()['semantic'] and not seen

    def outage(*args, **kwargs):
        raise ValueError('timeout')

    monkeypatch.setattr(folder_index, 'embed', outage)
    result = ask()
    assert not result['semantic'] and not result['partial']
    assert {s['file_id'] for s in result['sources']} == {key, pending}


def test_folder_evidence_stops_on_cancellation(platform, monkeypatch):
    folders = SmartFolders(platform.root)
    folder = folders.save('Архив')['id']
    for i in range(2):
        _add(folders, folder, str(i), 'Материалы')
    stop = Event()

    def extract(*args):
        assert not stop.is_set()
        stop.set()
        return []

    monkeypatch.setattr(folders.store, 'extract', extract)
    with pytest.raises(InterruptedError):
        collect_evidence(folders, folder, platform.config, 'Что это?', stop)


def test_folder_evidence_keeps_semantic_hit_beyond_file_limit(platform, monkeypatch):
    folders = SmartFolders(platform.root)
    folder = folders.save('Архив')['id']
    first = _add(folders, folder, 'первый', 'Дата подписания договора — 2 марта.')
    config = platform.config
    config.embeddings.enabled = True
    monkeypatch.setattr(folder_index, 'embed', lambda config, texts, **kwargs: [[1.0] for _ in texts])
    folders.configure_index(folder, config, True)
    assert execute_index(platform, Event())
    for i in range(25):
        _add(folders, folder, str(i), 'Стандартная форма.')
    result = collect_evidence(folders, folder, config, 'Когда согласовали?', Event())
    assert result['total'] == 26 and result['partial'] and result['semantic']
    assert result['sources'][0]['file_id'] == first
    assert len(result['sources']) == 24
