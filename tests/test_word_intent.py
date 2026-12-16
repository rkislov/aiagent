import json

import pytest

from superagent.core.word_guides import choose_word_plan
from superagent.integrations.word_intent import infer_document_layout, requested_layout


@pytest.mark.parametrize('request_text, expected', [
    ('Сделай мне резюме по моим данным в ворд', 'resume'),
    ('Подготовь CV в DOCX', 'resume'),
    ('Сделай краткое резюме статьи', None),
    ('Составь краткое резюме', None),
    ('Составь краткое резюме на вакансию аналитика', 'resume'),
    ('Сделай краткое резюме статьи в Word', 'report'),
    ('Оформи на основе договора аналитический отчёт в Word', 'report'),
    ('Проанализируй договор и выдай результат в Word', 'report'),
    ('По приложенному резюме составь сопроводительное письмо в Word', 'standard'),
    ('Подготовь соглашение в DOCX', 'standard'),
    ('Подготовь заявление', 'standard'),
    ('Сформируй служебную записку', 'standard'),
    ('Сделай резюме в Word, layout=standard', 'standard'),
    ('Сделай резюме и сопроводительное письмо в Word', None),
    ('Подготовь отчёт, только текстом', None),
    ('Внеси изменения в договор Word', None),
    ('В режиме рецензирования подготовь правки к договору в Word', None),
    ('Как создать резюме в Word?', None),
    ('Мне нужно найти договор', None),
    ('Подготовь резюме в PDF', None),
])
def test_requested_document_not_a_source(request_text, expected):
    assert requested_layout(request_text) == expected


def test_only_use_filename_as_a_hint_for_attached_documents():
    task = 'Оформи в Word\n\nПрикреплённые файлы (для чтения используй office_read):\n'
    attached = task + json.dumps([{'file_id': 'f', 'name': 'Резюме_менеджера.docx'}], ensure_ascii=False)
    assert choose_word_plan(attached, (), [], {}, False).layout is None
    assert choose_word_plan(attached, (), [], {'f': 'docx'}, True).layout == 'resume'
    assert choose_word_plan('Проанализируй договор', (), [], {}, True).layout == 'report'
    assert choose_word_plan('Прочитай договор', (), [], {}, True).layout is None
    assert requested_layout('Кто подписал договор?', word_report=True, filenames=['Договор.docx']) is None


def test_followup_prefers_current_task_and_does_not_consume_tool_results():
    history = [
        {'role': 'user', 'content': 'Составь резюме на вакансию аналитика'},
        {'role': 'tool', 'content': 'Подготовь соглашение'},
        {'role': 'assistant', 'content': 'Данные собраны.'},
    ]
    assert requested_layout('давай итоговую бумагу', history=history) == 'resume'
    assert requested_layout('А теперь напиши письмо в Word', history=history) == 'standard'
    assert requested_layout('Продолжай', history=history) is None
    assert requested_layout('Оформи в Word', history=history[1:]) is None


def test_generation_can_fall_back_to_the_document_structure():
    assert infer_document_layout(title='Резюме встречи') == 'report'
    assert infer_document_layout(title='Краткое резюме') == 'report'
    assert infer_document_layout(filename='Кандидат_CV_2026.docx') == 'resume'
    assert infer_document_layout(title='Отчёт по договорам') == 'report'
    assert infer_document_layout(headings=['Образование', 'Опыт работы']) == 'resume'
    assert infer_document_layout(lines=['Кому: директору']) == 'standard'
    assert infer_document_layout(title='Материалы') is None


def test_final_version_after_discussion_of_a_cv_without_headings():
    history = [
        {'role': 'user', 'content': 'Можно ещё улучшить?'},
        {'role': 'assistant', 'content': 'В резюме я бы подробнее описал опыт работы и целевую должность.'},
    ]
    assert requested_layout('давай итоговую бумагу', history=history) == 'resume'
    history[-1]['content'] = 'В резюме встречи я бы подробнее описал опыт поставщика.'
    assert requested_layout('давай итоговую бумагу', history=history) != 'resume'
