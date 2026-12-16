"""Recognise the requested Word output, without sending the task to another model."""
import re

EXPERIENCE = {'опыт работы', 'профессиональный опыт', 'трудовой опыт', 'опыт', 'work experience',
              'professional experience', 'employment history', 'experience'}
EDUCATION = {'образование', 'образование и квалификация', 'education'}
_PROFILE = EDUCATION | {'профессиональный профиль', 'ключевые компетенции', 'ключевые навыки',
                        'компетенции', 'навыки', 'обо мне', 'skills', 'profile'}
_PERIOD = re.compile(
    r'^(?:(?:[а-яёa-z]+ |\d{1,2}[./])?(?:19|20)\d\d\s*[-–—]\s*\S'
    r'|[а-яёa-z]+\s+[-–—]\s+[а-яёa-z]+ (?:19|20)\d\d$)', re.I)

# Match output nouns in order. "Отчёт по договору" and "письмо по отчёту"
# describe different deliverables even though both mention a report.
_KIND = re.compile(
    r'\b(?:(?P<report>отчет(?:ы|а|у|ом|е)?|аналитик[ауи]|анализ(?:а|ом)?|аналитическ\w* (?:записк|справк)\w*|'
    r'(?:экспертное|юридическое|правовое) заключение|сводк[ауи]|доклад(?:а)?|report|analysis|executive summary)'
    r'|(?P<resume>резюме|cv|curriculum vitae|resume|résumé|профиль кандидата)'
    r'|(?P<standard>(?:сопроводительн\w* |делов\w* |гарантийн\w* )?письм[оауе]|'
    r'(?:служебн|докладн|объяснительн)\w* записк\w*|заявлени[ея]|ходатайств[оа]|'
    r'претензи[юяи]|жалоб[ау]|возражени[ея]|договор(?:а|у|ом|ы|е)?|соглашени[ея]|'
    r'доверенность|приказ(?:а)?|протокол(?:а)?|акт(?:а)?|уведомлени[ея]|отзыв на иск\w*|'
    r'делово\w* документ\w*|cover letter|letter|contract))\b')
_SUMMARY = re.compile(r'\bрезюме (?:по )?(?:для руководства|стать\w*|текст\w*|встреч\w*|документ\w*|'
                      r'обсуждени\w*|книг\w*|совещани\w*|отчет\w*|диалог\w*|договор\w*|'
                      r'переписк\w*|разговор\w*|проект\w*|итогам|материалам совещания)\b')
_ABSTRACT = re.compile(r'\b(?:краткое|короткое|сжатое) резюме\b')
_APPLICANT = re.compile(r'\b(?:ваканси|должност|работ|кандидат|соискател|карьер|трудоустройств|опыт)\w*')
_WORD = re.compile(r'\b(?:docx?|word|ворд(?:а|е|ом|овск\w*)?)\b')
_MAKE = re.compile(r'\b(?:подготов|сдела|состав|созда|сгенерир|сформир|оформ|собер|сохран|выгруз|'
                   r'экспортир|перенес|напиш|напечат|передела|сверста|выда[йт]|'
                   r'prepare|create|make|write|export)\w*\b')
_WANT = re.compile(r'\b(?:нужен|нужна|нужно|нужны|хочу|давай)\b')
_ANALYSE = re.compile(r'\b(?:проанализир|сравн|сопостав|разбер|оцени|провер[ья]|выдели риски|найди риски|разбор)\w*')
_FOLLOWUP = re.compile(r'\b(?:итогов|финальн|чистов)\w* (?:документ|бумаг|верси|вариант|файл|редакци)\w*\b')
_SKIP = re.compile(
    r'\b(?:без (?:файл\w*|word|ворд\w*|docx)|не (?:нуж\w*|создава\w*|дела\w*|оформля\w*|надо|в) '
    r'(?:файл\w*|документ\w*|(?:в )?(?:word|ворд\w*|docx))|(?:только|просто) (?:текстом|в чате)|'
    r'рецензир\w*|track changes|внес\w* (?:\w+ )?(?:правк|изменени)\w*|исправ\w* ошибк\w*|'
    r'сравни версии|не (?:сохраняй|создавай|делай) (?:отдельный )?файл)\b')
_OTHER_FORMAT = re.compile(r'\b(?:pdf|пдф|xlsx|excel|pptx|powerpoint|презентаци\w*)\b')
_FORMAT = re.compile(r'\b(?:в формате|в виде|как|в стиле|по шаблону|с оформлением) (?:делов\w* )?')
_LAYOUT = re.compile(r'\blayout\s*[:=]\s*(resume|report|standard)\b')


def is_period(text):
    return len(text) <= 90 and bool(_PERIOD.match(text.strip()))


def _clean(text):
    return ' '.join(text.casefold().replace('ё', 'е').replace('_', ' ').split()).strip(' .:#*')


def _kind(value):
    match = _KIND.search(value)
    if not match:
        return None
    if match.lastgroup == 'resume' and (_SUMMARY.match(value, match.start())
                                        or (_ABSTRACT.search(value) and not _APPLICANT.search(value))):
        return 'report'
    return match.lastgroup


def infer_document_layout(*, title='', headings=(), lines=(), filename=''):
    """Infer a layout from output structure, never treating quoted prose as commands."""
    sections = {_clean(h) for h in headings}
    if sections & EXPERIENCE and sections & _PROFILE:
        return 'resume'
    if sections & {'выводы', 'рекомендации', 'основные выводы'} and sections & {
            'анализ', 'риски', 'результаты анализа', 'методология', 'наблюдения'}:
        return 'report'
    for label in (title, filename):
        kind = _kind(_clean(label[:250]))
        if kind:
            return kind
    first = []
    for line in lines:
        if line.strip():
            first.append(_clean(line[:220]))
        if len(first) == 8:
            break
    if first and _KIND.match(first[0]):
        return _kind(first[0])
    if any(re.match(r'^(?:уважаем\w* |кому:|от кого:|dear )', s) for s in first):
        return 'standard'
    if sections & (EXPERIENCE | _PROFILE) and any(is_period(s) for s in first):
        return 'resume'
    return None


def infer_block_layout(content, filename=''):
    blocks = content.get('blocks')
    if not isinstance(blocks, list):
        return None
    headings, lines = [], []
    for block in blocks:
        if isinstance(block, dict) and isinstance(block.get('text'), str):
            if block.get('type') == 'heading':
                headings.append(block['text'])
            if len(lines) < 8:
                lines.extend(block['text'][:600].splitlines()[:8])
    title = content.get('title')
    return infer_document_layout(title=title if isinstance(title, str) else '',
                                 filename=filename, headings=headings, lines=lines)


def _previous_layout(history):
    # Only for a follow-up like "давай итоговую бумагу". Never look through tool
    # responses, attached document bodies, other chats or more than two user turns.
    turns = 0
    for message in reversed(history):
        if message.get('role') not in ('assistant', 'user') or message.get('tool_calls'):
            continue
        value = message.get('content')
        if not isinstance(value, str):
            continue
        if message['role'] == 'assistant':
            layout = message.get('_word_layout')
            if layout in ('resume', 'report', 'standard'):
                return layout
            headings = [s for s in value[:16000].splitlines() if s.startswith(('#', '**'))]
            layout = infer_document_layout(headings=headings, title=headings[0] if headings else '')
            # A consultation about a CV can end in prose, without a draft or any headings.
            if not layout:
                context = _clean(value[:4000])
                if _kind(context[:350]) == 'resume' and _APPLICANT.search(context):
                    layout = 'resume'
        else:
            turns += 1
            layout = _kind(_clean(value.partition('\n\nПрикреплённые файлы')[0][:500]))
        if layout or turns == 2:
            return layout
    return None


def requested_layout(text, *, word_report=False, filenames=(), history=()):
    """Choose one starter for a new deliverable, not for reading or editing its sources."""
    task = _clean(text.partition('\n\nПрикреплённые файлы')[0][:2000])
    if _SKIP.search(task) or re.match(r'^(?:как (?:мне |можно )?|что нужно |почему |объясни )', task):
        return None
    word = _WORD.search(task)
    if not word and _OTHER_FORMAT.search(task):
        return None
    explicit = _LAYOUT.search(task)
    if explicit:
        return explicit[1]
    make = _MAKE.search(task)
    want = _WANT.search(task)
    followup = _FOLLOWUP.search(task)
    if not (make or want or followup or word or word_report):
        return None
    verb = make or want
    target = task[verb.end():].strip() if verb else task
    if not make and re.match(r'^(?:найти|найди|прочит|прочт|посмотри|покажи|открой|открыть|отредактир)', target):
        return None
    if not verb and re.match(r'^(?:кто|что|где|когда|сколько|како\w*|каки\w*|зачем|есть ли)\b', task):
        return None
    if word and not verb and not word_report and not followup:
        if not re.search(r'\b(?:в |в формате |как )(?:word|ворд\w*|docx)\b', task) and not _KIND.match(task):
            return None
    for phrase in _FORMAT.finditer(target):
        match = _KIND.match(target, phrase.end())
        if match:
            return _kind(target[phrase.end():])
    # Separate outputs (CV and cover letter) need separate layouts at creation time.
    nouns = list(_KIND.finditer(target))
    for left, right in zip(nouns, nouns[1:]):
        if left.lastgroup != right.lastgroup and re.fullmatch(
                r'\s*(?:,? и|, а также|\+) (?:отдельно )?\s*', target[left.end():right.start()]):
            return None
    if re.match(r'^(?:на (?:основе|основании)|из|по) ', target):
        # "Составь на основании договора отчёт" names the source first.
        if len(nouns) > 1:
            target = target[nouns[-1].start():]
    if _SUMMARY.search(target) or (_ABSTRACT.search(target) and not _APPLICANT.search(target)):
        return 'report' if word or word_report else None
    if (word or word_report) and _ANALYSE.search(task) and (not make or _ANALYSE.search(target) or not _KIND.search(target)):
        return 'report'
    kind = _kind(target)
    if kind:
        if not word and not word_report and not followup:
            # An ordinary analysis request or e-mail draft is not a request for a file.
            if not re.search(r'\b(?:резюме|cv|отчет|документ|файл|служебн\w* записк\w*|договор|заявление|'
                             r'соглашение|протокол|доверенность|аналитическ\w* (?:справк\w*|записк\w*))\b', target):
                return None
        return kind
    if followup or word or word_report:
        types = {infer_document_layout(filename=f) for f in filenames} - {None}
        if filenames:
            return next(iter(types)) if len(types) == 1 else None
        if followup or word:
            return _previous_layout(history)
    return None
