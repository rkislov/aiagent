"""PowerPoint guidance shared by chat and agent runs."""

import re
from functools import lru_cache

_SLIDES = re.compile(
    r'\b(?:презентаци\w*|слайд\w*|кадр(?:а|е|у|ом|ы|ов)?|заметки (?:для )?(?:докладчика|выступающего)|пауэрпо[ий]нт\w*|пптх?|power\s*point|pptx?|presentations?|slides?(?:hows?)?|(?:pitch\s*)?decks?)\b',
    re.I,
)
_WORD = re.compile(r'\b(?:docx?|word|ворд\w*|(?:и|отдельно) (?:отдельный )?отч[её]т)\b', re.I)
_WORD_SOURCE = re.compile(r'\b(?:из|по|на основе|from) (?:файл[ау] |документ[ау] )?(?:docx?|word|ворд\w*)\b', re.I)

_SLIDE_PATCH = (
    'Можно изменить оформление одного кадра внутри готового PPTX. Используй presentation_create '
    'с design.source_file_id исходника, design.replace_slide (номер с 1) и ровно одним новым слайдом в design.slides. '
    'Сохраняется копия всей презентации, остальные слайды остаются прежними. '
    'Если нужно оформить колонки по образцу, укажи design.style_from_slide (номер другого слайда), '
    'макет columns или compare и в каждом points раздели заголовок и текст переносом строки. '
    'Пример для трёх сотрудников — три пункта «Фамилия И.О.\\nДостижения», сохрани все факты. '
)


_ORDINALS = ('первый', 'второй', 'третий', 'четвертый', 'пятый', 'шестой', 'седьмой', 'восьмой', 'девятый', 'десятый')
_ONLY_SLIDE = re.compile(
    r'(?<!не )\b(?:только|лишь)\s+(?:(один|\d{1,3}|'
    + '|'.join(_ORDINALS) + r')(?:-?й)?\s+)?(?:кадр|слайд)\b(?:\s*(?:№|номер|#)?\s*(\d{1,3})\b)?'
)


def check_slide_scope(task, skill, payload):
    """Prevent an explicit single-slide edit from turning into a full rebuild."""
    request = task.partition('\n\nПрикреплённые файлы')[0].lower().replace('ё', 'е')
    match = _ONLY_SLIDE.search(request)
    if not match or re.match(r'\s*(?:и|,|[–—-])\s*\d+', request[match.end():]):
        return
    value = match[1] or match[2] or ''
    number = _ORDINALS.index(value)+1 if value in _ORDINALS else int(value) if value.isdecimal() else None
    if skill == 'presentation_create':
        given = [payload['design'].get('replace_slide')]
    elif skill == 'office_edit' and payload['name'].lower().endswith('.pptx'):
        changes = payload['changes']
        given = [item.get('slide') for key in ('replace', 'notes')
                 for item in (changes.get(key) or []) if isinstance(item, dict)]
        if changes.get('append_slides'):
            given = []
    elif skill == 'office_create' and payload['format'] == 'pptx':
        given = []
    else:
        return
    if (not given or not all(type(n) is int and n == given[0] for n in given)
            or (number is not None and number != given[0])):
        raise ValueError('Пользователь просил изменить только один слайд. Задайте его номер в design.replace_slide '
                         'и передайте только этот слайд либо укажите slide в каждой правке office_edit.')


def refused_slide_edit(answer):
    """Only revisit an unsupported-capability claim, never a denied action."""
    return bool(isinstance(answer, str) and re.search(r'слайд|кадр|powerpoint|pptx', answer, re.I)
                and re.search(r'не (?:поддержива|позволя|могу|уме|получится)|невозможн|нельзя|недоступн', answer, re.I)
                and re.search(r'редактор|инструмент|макет|оформлен|пересбор|графическ|дизайн', answer, re.I))


def slide_edit_reminder():
    return (_SLIDE_PATCH + 'Проверь задачу по прочитанному файлу. Если пользователь попросил такую правку, '
            'сделай её и верни ссылку. При неоднозначности уточни слайд или исходник. Не меняй другие слайды.')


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


def prepare_presentations(tools, config, task, attachments, history, *, profile_id=None):
    # Keep the compact catalog entry for unrelated turns. Prompt detection never grants permissions.
    relevant = (_SLIDES.search(task) or 'pptx' in attachments.values()
                or any(m.get('role') == 'tool' and m.get('name') == 'presentation_create' for m in history[-4:]))
    if not relevant and not profile_id:
        return ''

    fn = next((t['function'] for t in tools if t['function']['name'] == 'presentation_create'), None)
    if not fn:
        return ''
    from superagent.core.presentation_profiles import PROFILES, profile_for
    from superagent.integrations.presentation_design import illustrations_available
    selected = next((p for p in PROFILES if p['id'] == profile_id), None)
    if not relevant and selected is None:
        return ''
    profile = selected or profile_for(task)
    params = fn['parameters'] = _inline(_plan_schema())
    slide = params['properties']['design']['properties']['slides']['items']['properties']
    if illustrations_available(config):
        scene = profile.get('scene', 'Покажи конкретный объект или действие из материала.')
        images = ('Для cover и split подбери до пяти содержательных иллюстраций в едином стиле. '
                  f'{scene} Сначала проверь подходящие фотографии в исходном PPTX. '
                  'Если важен подлинный вид объекта, используй source_slide. Сгенерированную сцену не выдавай за документальный кадр. '
                  'Для новой иллюстрации задай в illustration объект, действие, обстановку, точку съёмки и свет. '
                  'На обложке нужен вертикальный кадр, внутри квадратный. Избегай отвлечённых стоковых фото. '
                  'Не включай надписи и конфиденциальные данные. Если изображение не помогает понять вывод, пропусти его. '
                  'Навык сам запросит согласие на генерацию. При отказе не повторяй запрос.')
    else:
        slide.pop('illustration', None)
        images = ('Генерация изображений недоступна. Собери файл без новых иллюстраций. '
                  'Если их просили, укажи это ограничение.')
    fn['description'] = (
        'Создаёт новый редактируемый .pptx или перерабатывает исходную презентацию в отдельную копию. '
        'Для source_file_id дождись результата office_read по этому ID в текущем запросе, даже при повторной правке. '
        'Замена одного слайда в полной копии — design.replace_slide и единственный объект в slides. '
        'Для переноса стиля колонок укажи design.style_from_slide. В notes пиши речь докладчика. '
        'В chart задай по одному числу на категорию в каждом ряду. Для 42% укажи 42 и unit="%". '
        'В table для каждой строки заполни по одной ячейке на заголовок. '
        'Оба макета исключают points и изображения. Для compare передай ровно 2 альтернативы в points, '
        'для timeline от 2 до 5 этапов по порядку. Каждый пункт пиши как «Вариант — описание» '
        'или «Срок — результат». Для нескольких фактов в compare и columns разделяй название и факты переносами строк '
        'внутри пункта, в соседних колонках сохраняй один порядок критериев. '
        'В metric первый пункт — одно число с единицей и оговорками, второй — что измерено, '
        'ещё 1–2 пункта по необходимости для контекста. В остальных макетах до 4 пунктов. '
        'source_slide — номер с 1 для главного рисунка из '
        'design.source_file_id на cover или split вместо генерации.'
    )
    return (
        '\nЕсли просят создать или переработать презентацию, вызови presentation_create и верни ссылку из file.url. '
        'Для простого файла на 21–50 слайдов доступен office_create. '
        + _SLIDE_PATCH +
        'Уточнения пользователя важнее общего сценария. Найди нужный слайд по номеру или уникальному заголовку '
        'в office_read. Если подходит несколько файлов или слайдов, уточни выбор. Не пересобирай все слайды для одной правки. '
        'При смене макета заново задай всё нужное содержимое этого слайда. Сохрани прежние заметки, опустив notes, '
        'если задача касается только оформления. Укажи номер изменённого слайда в ответе. '
        'Для замены текста с сохранением вёрстки используй office_edit, указывай номер slide с 1 для каждого изменения. '
        'Если просят только аннотации в готовой презентации, используй office_edit с changes.notes=[{slide, text}]. '
        'Для работы по документу сначала прочитай его через office_read, продолжай по next_offset. '
        'При доработке файла из истории прочитай его заново в текущем запросе. '
        'Вызывай presentation_create отдельным шагом после чтения, не одновременно с ним. '
        'При переработке PPTX укажи его точный ID в design.source_file_id. Переноси подходящие иллюстрации '
        'через source_slide только со слайдов, где office_read вернул slide/N/images. Сохрани значимые факты, '
        'единицы измерения и выводы. Не придумывай цифры и источники. '
        f'\nРекомендуемый сценарий «{profile["label"]}». {profile["direction"]} '
        f'Ориентиры для design — theme={profile["theme"]}, accent={profile["accent"]}, '
        f'secondary={profile["secondary"]}. Приоритет у пожеланий пользователя и фирменного стиля. '
        'Опиши выбранное визуальное решение в style. Служебные названия сценариев на слайды не выноси. '
        'Свяжи слайды в рассказ. Первый слайд объясняет тему, последующие раскрывают вопрос аудитории, '
        'последний даёт конкретное следствие или следующий шаг. Заголовки должны передавать логику рассказа даже без тезисов. '
        'При повторной доработке сохраняй уже согласованные факты, порядок и удачные части. '
        'Меняй композицию по смыслу. Перед выдачей проверь соседние слайды. '
        'Если подряд идут однотипные таблицы, по возможности вынеси главное различие в сравнение, '
        'динамику в диаграмму, а один значимый показатель в metric с периодом и базой сравнения. '
        'Не теряй значения и единицы, сохраняй таблицы, которые пользователь просил оставить. '
        'Два подхода по общему критерию сопоставь в compare, '
        'этапы покажи в timeline. В columns с несколькими показателями начинай каждый тезис с числа и единицы. '
        'Ключевой вывод выдели на statement. Один слайд раскрывает одну мысль. '
        'Обложка содержит короткое название. Далее формулируй вывод в заголовке, подкрепляй его '
        'диаграммой, таблицей или короткими тезисами. Старайся уложить один тезис в 90 знаков. '
        'Убери общие фразы и повторы. Не подменяй факты предположениями. Подробности и источники перенеси в notes. '
        'Для каждого нового слайда, включая первый и последний, заполняй notes. Напиши 2–4 естественные фразы, '
        'которые докладчик может произнести вслух. Раскрой значение факта для аудитории, поясни сравнение '
        'или цифры по исходнику и свяжи со следующим вопросом. На последнем слайде сформулируй итог. '
        'Не дублируй список тезисов, не выноси речь на слайд и не придумывай факты. '
        + images + ' Проверь missing_images и сообщи номера слайдов с пропущенными рисунками.'
    )
