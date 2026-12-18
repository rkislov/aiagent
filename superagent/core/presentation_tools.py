"""PowerPoint guidance shared by chat and agent runs."""

import re
from functools import lru_cache

_SLIDES = re.compile(
    r'\b(?:презентаци\w*|слайд\w*|пауэрпо[ий]нт\w*|пптх?|power\s*point|pptx?|presentations?|slides?(?:hows?)?|(?:pitch\s*)?decks?)\b',
    re.I,
)
_WORD = re.compile(r'\b(?:docx?|word|ворд\w*|(?:и|отдельно) (?:отдельный )?отч[её]т)\b', re.I)
_WORD_SOURCE = re.compile(r'\b(?:из|по|на основе|from) (?:файл[ау] |документ[ау] )?(?:docx?|word|ворд\w*)\b', re.I)


def wants_word_copy(task):
    # The attachment list often contains a DOCX filename, which isn't an output request.
    request = task.partition('\n\nПрикреплённые файлы')[0]
    return bool(_WORD.search(_WORD_SOURCE.sub('', request)))


@lru_cache(maxsize=1)
def _plan_schema():
    from superagent.integrations.presentation_design import PresentationPlan
    return PresentationPlan.model_json_schema()


def _inline(schema):
    """Keep the plan's bounds, omit model metadata and inline non-recursive local references."""
    if '$ref' in schema:
        return _inline(_plan_schema()['$defs'][schema['$ref'].split('/')[-1]])
    if 'anyOf' in schema:
        # Optional object/number fields may be omitted. Don't encourage explicit nulls.
        options = [_inline(item) for item in schema['anyOf'] if item.get('type') != 'null']
        return options[0] if len(options) == 1 else {'anyOf': options}
    result = {k: v for k, v in schema.items() if k not in ('$defs', 'title', 'default')}
    if 'properties' in schema:
        result['properties'] = {name: _inline(field) for name, field in schema['properties'].items()}
    if 'items' in schema:
        result['items'] = _inline(schema['items'])
    return result


def prepare_presentations(tools, config, task, attachments, history):
    # Keep the compact catalog entry for unrelated turns. Prompt detection never grants permissions.
    relevant = (_SLIDES.search(task) or 'pptx' in attachments.values()
                or any(m.get('role') == 'tool' and m.get('name') == 'presentation_create' for m in history[-4:]))
    if not relevant:
        return ''

    from superagent.integrations.presentation_design import illustrations_available
    fn = next(t['function'] for t in tools if t['function']['name'] == 'presentation_create')
    params = fn['parameters'] = _inline(_plan_schema())
    slide = params['properties']['design']['properties']['slides']['items']['properties']
    if illustrations_available(config):
        images = ('Для cover и split подбери до пяти уместных иллюстраций в едином стиле, если они нужны. '
                  'В illustration опиши сюжет без надписей и конфиденциальных данных. '
                  'Навык сам запросит согласие на генерацию. При отказе не повторяй запрос.')
    else:
        slide.pop('illustration', None)
        images = ('Генерация изображений недоступна. Собери файл без новых иллюстраций. '
                  'Если их просили, укажи это ограничение.')
    fn['description'] = (
        'Создаёт новый редактируемый .pptx или перерабатывает исходную презентацию в отдельную копию. '
        'В chart задай по одному числу на категорию в каждом ряду. Для 42% укажи 42 и unit="%". '
        'В table для каждой строки заполни по одной ячейке на заголовок. '
        'Оба макета исключают points и изображения. source_slide — номер с 1 для главного рисунка из '
        'design.source_file_id на cover или split вместо генерации.'
    )
    return (
        '\nЕсли просят создать или переработать презентацию, вызови presentation_create и верни ссылку из file.url. '
        'Для простого файла на 21–50 слайдов доступен office_create. '
        'Для точечных замен с сохранением исходной вёрстки используй office_edit, указывай номер slide с 1 для каждого изменения. '
        'Для работы по документу сначала прочитай его через office_read, продолжай по next_offset. '
        'При переработке PPTX укажи его точный ID в design.source_file_id. Переноси подходящие иллюстрации '
        'через source_slide только со слайдов, где office_read вернул slide/N/images. Сохрани значимые факты, '
        'единицы измерения и выводы. Не придумывай цифры и источники. '
        'Подбери выразительную палитру и стиль под тему и аудиторию. Один слайд раскрывает одну мысль. '
        'Обложка содержит короткое название. Далее формулируй вывод в заголовке, подкрепляй его '
        'диаграммой, таблицей или короткими тезисами. Убери общие фразы и повторы. Не подменяй факты предположениями. Подробности и источники перенеси в notes. '
        + images + ' Проверь missing_images и сообщи номера слайдов с пропущенными рисунками.'
    )
