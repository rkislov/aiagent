import json
from random import Random

import pytest

from superagent.integrations import document_diff
from superagent.integrations.document_diff import compare_documents
from superagent.integrations.office import create_bytes
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.result_preview import revise_copy


@pytest.fixture
def store(tmp_path):
    return OfficeFiles(tmp_path)


def text(store, body):
    return store.save('Контракт.txt', body.encode())['id']


def restore(result, side):
    skip = 'ins' if side == 'before' else 'del'
    lines = []
    for row in result['rows']:
        if row[side] is not None:
            assert row[side] == len(lines) + 1
            lines.append(''.join(value for kind, value in row['runs'] if kind != skip))
    return lines


def test_word_table_and_final_text_without_double_counting_revisions(store):
    data = create_bytes('docx', {'blocks': [
        {'type': 'paragraph', 'text': 'Условия'},
        {'type': 'table', 'rows': [['Срок 10 дней']]},
        {'type': 'paragraph', 'text': 'Подписи'},
    ]}, body_tabs=False)
    first = store.save('Договор.docx', data)['id']
    final = revise_copy(store, first, 'table/1/1/1', '10', '20')
    second = store.save('Правка.docx', final, first)['id']
    diff = compare_documents(store, first, second)
    assert diff['tracked'] is True
    assert diff['counts'] == {'insert': 0, 'delete': 0, 'replace': 1}
    assert diff['rows'][1] == {'kind': 'replace', 'before': 2, 'after': 2,
                               'runs': [['text', 'Срок '], ['del', '10'], ['ins', '20'], ['text', ' дней']]}
    assert restore(diff, 'before') == ['Условия', 'Срок 10 дней', 'Подписи']
    assert restore(diff, 'after') == ['Условия', 'Срок 20 дней', 'Подписи']
    assert store.read(first)[1] == data
    assert store.read(second)[1] == final
    assert len(store.list()) == 2
    other = text(store, 'Условия\nСрок 20 дней\nПодписи')
    reversed_result = compare_documents(store, second, other)
    assert reversed_result['tracked'] is True
    assert not any(reversed_result['counts'].values())
    assert 'tracked' not in compare_documents(store, first, other)


def test_changes_align_with_repeated_clauses_and_restore_both_sides(store):
    before = ['Условия', 'Старый пункт', 'Оплата', 'Срок 10 дней', 'Оплата', 'Итог']
    after = ['Условия', 'Оплата', 'Срок 20 дней', 'Оплата', 'Новый пункт', 'Итог']
    result = compare_documents(store, text(store, '\n'.join(before)), text(store, '\n'.join(after)))
    assert result['counts'] == dict(insert=1, delete=1, replace=1)
    assert restore(result, 'before') == before
    assert restore(result, 'after') == after
    assert json.loads(json.dumps(result)) == result


def test_repetition_and_punctuation_are_lossless():
    rng = Random(21)
    blocks = ['Права сторон', 'Права стороны', '1.2.', 'руб.', 'руб', '🔥', 'Срок 10 дней', 'A\nB', 'A\tB']
    for _ in range(150):
        before, after = [rng.choices(blocks, k=rng.randrange(1, 25)) for _ in range(2)]
        result = document_diff._diff(before, after, set())
        assert restore(result, 'before') == before
        assert restore(result, 'after') == after


def test_pdf_reads_all_pages_without_ocr_and_marks_missing_pages(store, monkeypatch):
    def run(tool, args, work, timeout):
        if tool == 'pdfinfo':
            return 'Pages: 3'
        assert tool == 'pdftotext'
        return '  Раздел 1\nДоговор\f\fРаздел 3\f'

    monkeypatch.setattr(document_diff, '_run', run)
    pdf = store.save('Файл.pdf', b'%PDF-1.6\n%%EOF')['id']
    result = compare_documents(store, pdf, text(store, 'Раздел 1\nДоговор\nРаздел 3'))
    assert not any(result['counts'].values())
    assert any('страницы без текста' in item for item in result['warnings'])
    monkeypatch.setattr(document_diff, '_run', lambda tool, *_: 'Pages: 1' if tool == 'pdfinfo' else '\f')
    with pytest.raises(ValueError, match='нет текстового слоя'):
        compare_documents(store, pdf, text(store, 'Пометка'))


@pytest.mark.parametrize('ext,content,expected', [
    ('xlsx', {'sheets': [{'name': 'План', 'rows': [['Число', 0]]}]}, 'ячейка B1 · 0'),
    ('pptx', {'slides': [{'title': 'Тема', 'notes': 'Пример'}]}, 'заметки · Пример'),
    ('csv', None, 'столбец 2 · срок'),
])
def test_location_of_cells_and_slides(store, ext, content, expected):
    data = create_bytes(ext, content) if content else 'сумма,срок\n'.encode()
    file = store.save('Пример.' + ext, data)['id']
    diff = compare_documents(store, text(store, 'Заголовок'), file)
    assert any(expected in value for value in restore(diff, 'after'))


def test_unauthorized_deleted_and_empty_inputs_fail_before_results(store, tmp_path, monkeypatch):
    first = text(store, 'Срок 10 дней')
    second = text(store, 'Срок 20 дней')
    with pytest.raises(ValueError, match='разных'):
        compare_documents(store, first, first)
    with pytest.raises(ValueError, match='нет доступного текста'):
        compare_documents(store, first, text(store, '  \n\t '))
    foreign = text(OfficeFiles(tmp_path / 'other'), 'Нельзя показывать')
    with pytest.raises(ValueError, match='не найден'):
        compare_documents(store, first, foreign)
    original = document_diff._diff

    def trash(*args):
        with store.connect() as db:
            db.execute("INSERT INTO file_trash VALUES (?,1,'[]')", (first,))
        return original(*args)

    monkeypatch.setattr(document_diff, '_diff', trash)
    with pytest.raises(ValueError, match='не найден'):
        compare_documents(store, first, second)


def test_comparison_limits_do_not_silently_truncate(store):
    left = text(store, 'данные')
    with pytest.raises(ValueError, match='20 ?000'):
        compare_documents(store, left, text(store, 'x\n' * 20_001))
    shared = ['Повтор'] * 10_000
    result = document_diff._diff([*shared, 'До'], [*shared, 'После'], set())
    assert result['counts'] == dict(insert=0, delete=0, replace=1)
    with pytest.raises(ValueError, match='повторяющихся'):
        document_diff._diff(['A', *shared, 'Б'], ['В', *shared, 'Г'], set())
    old, new = 'да ' * 2000, 'нет ' * 2000
    diff = compare_documents(store, text(store, old), text(store, new))
    assert diff['warnings']
    assert restore(diff, 'before') == [old]
    assert restore(diff, 'after') == [new]


def test_neighbouring_insertion_does_not_hide_word_level_edits(store):
    left = text(store, 'Платёж 100 рублей\nНДС 20%')
    right = text(store, 'Вводная часть\nПлатёж 500 рублей\nНДС 15%')
    changed = compare_documents(store, left, right)['rows']
    assert [row['kind'] for row in changed] == ['insert', 'replace', 'replace']
    assert ['ins', '500'] in changed[1]['runs']
    reverse = compare_documents(store, right, left)['rows']
    assert [row['kind'] for row in reverse] == ['delete', 'replace', 'replace']
    assert ['del', '500'] in reverse[1]['runs']
