from hashlib import sha256
from typing import Literal
from unicodedata import normalize

from fastapi import HTTPException
from pydantic import Field, field_validator

from superagent.gateway.models import StrictModel
from superagent.gateway.registry import atomic_write


MAX_ACTIONS = 100
MAX_PINNED = 6


class QuickAction(StrictModel):
    title: str = Field(max_length=80)
    description: str = Field(default='', max_length=160)
    mode: Literal['prompt', 'inbox', 'draft'] = 'prompt'
    prompt: str = Field(max_length=4000)
    pinned: bool = False
    category: str = Field(default='', max_length=50)

    @field_validator('title', 'prompt')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Укажите название действия и текст запроса')
        return value.strip()

    @field_validator('category', mode='before')
    @classmethod
    def clean_category(cls, value):
        return normalize('NFC', ' '.join(value.split())) if isinstance(value, str) else value


class QuickActions(StrictModel):
    actions: list[QuickAction] = Field(max_length=MAX_ACTIONS)

    @field_validator('actions')
    @classmethod
    def canonical_categories(cls, actions):
        categories = {}
        for index, action in enumerate(actions):
            name = categories.setdefault(action.category.casefold(), action.category)
            if name != action.category:
                actions[index] = action.model_copy(update={'category': name})
        return actions


class QuickActionsUpdate(QuickActions):
    revision: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


class StoredQuickActions(QuickActions):
    version: Literal[1, 2, 3] = 1


DOCUMENT_ACTION = QuickAction(
    title='Проанализировать документ',
    description='Краткое содержание, ключевые факты и риски',
    mode='draft',
    pinned=True,
    category='Документы',
    prompt=('Проанализируй прикреплённый документ. Кратко изложи содержание, выдели ключевые факты, даты, суммы, '
            'обязательства и возможные риски, если они есть. Укажи источник существенных выводов: страницы, пункты или разделы. '
            'Для договора учти интересы указанной стороны. Если документ ещё не приложен, попроси прикрепить его '
            'или указать файл из подключённой умной папки.'),
)


DEFAULT_ACTIONS = QuickActions(actions=[
    QuickAction(title='Разобрать входящие', description='Прочитать свежие письма IMAP и выделить задачи', mode='inbox', pinned=True, category='Почта',
                prompt='Разбери входящие письма. По полученным письмам выдели срочные вопросы, задачи и сроки. Если писем нет или чтение не состоялось, скажи об этом.'),
    QuickAction(title='Сохранить результат', description='Подготовить документ Word', pinned=True, category='Документы',
                prompt='Подготовь документ Word по материалам диалога. Если материалов ещё нет, уточни, о чём должен быть документ.'),
    DOCUMENT_ACTION,
])


def _read_actions(path):
    try:
        saved = StoredQuickActions.model_validate_json(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return DEFAULT_ACTIONS
    actions = saved.actions
    if (saved.version == 1 and 0 < len(actions) < MAX_ACTIONS
            and all(action.title.casefold() != DOCUMENT_ACTION.title.casefold() for action in actions)):
        actions = [*actions, DOCUMENT_ACTION]
    if saved.version < 3:
        actions = [action.model_copy(update={'pinned': index < 3}) for index, action in enumerate(actions)]
    return QuickActions(actions=actions)


def _snapshot(data):
    return {'actions': data.actions, 'revision': sha256(data.model_dump_json().encode()).hexdigest()}


def register_quick_actions(app, service, lock):
    @app.get('/api/quick-actions')
    def get_actions():
        return _snapshot(_read_actions(service.root / 'data/quick_actions.json'))

    @app.put('/api/quick-actions')
    def save_actions(draft: QuickActionsUpdate):
        if sum(action.pinned for action in draft.actions) > MAX_PINNED:
            raise ValueError(f'На стартовом экране можно закрепить до {MAX_PINNED} действий')
        path = service.root / 'data/quick_actions.json'
        with lock:
            if draft.revision and _snapshot(_read_actions(path))['revision'] != draft.revision:
                raise HTTPException(409, 'Действия изменились в другой вкладке. Обновите список перед сохранением.')
            saved = StoredQuickActions(actions=draft.actions, version=3)
            atomic_write(path, saved.model_dump_json(indent=2))
        return _snapshot(QuickActions(actions=draft.actions))
