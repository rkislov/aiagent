from hashlib import sha256
from typing import Annotated, Literal
from unicodedata import normalize

from fastapi import HTTPException
from pydantic import BeforeValidator, Field, field_validator, model_validator

from superagent.gateway.models import NAME, StrictModel
from superagent.gateway.registry import atomic_write


MAX_ACTIONS = 100
MAX_PINNED = 6


def _clean_category(value):
    return normalize('NFC', ' '.join(value.split())) if isinstance(value, str) else value


CategoryName = Annotated[str, BeforeValidator(_clean_category), Field(max_length=50)]
Revision = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


class QuickAction(StrictModel):
    title: str = Field(max_length=80)
    description: str = Field(default='', max_length=160)
    mode: Literal['prompt', 'inbox', 'draft'] = 'prompt'
    prompt: str = Field(max_length=4000)
    pinned: bool = False
    category: CategoryName = ''
    agent: str | None = Field(default=None, pattern=NAME)

    @model_validator(mode='after')
    def agent_requires_draft(self):
        if self.agent and self.mode != 'draft':
            raise ValueError('Действие с агентом должно готовить запрос в поле ввода')
        return self

    @field_validator('title', 'prompt')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Укажите название действия и текст запроса')
        return value.strip()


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
    revision: Revision | None = None


class CategoryUpdate(StrictModel):
    category: CategoryName
    name: CategoryName | None
    revision: Revision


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


def _require_revision(data, revision):
    if _snapshot(data)['revision'] != revision:
        raise HTTPException(409, 'Действия изменились в другой вкладке. Обновите список перед сохранением.')


def _write_actions(path, actions):
    saved = StoredQuickActions(actions=actions, version=3)
    atomic_write(path, saved.model_dump_json(indent=2))
    return _snapshot(QuickActions(actions=saved.actions))


def register_quick_actions(app, service, lock):
    @app.get('/api/quick-actions')
    def get_actions():
        return _snapshot(_read_actions(service.root / 'data/quick_actions.json'))

    @app.post('/api/quick-actions', status_code=201)
    def add_action(draft: QuickAction):
        path = service.root / 'data/quick_actions.json'
        with lock:
            current = _read_actions(path)
            if len(current.actions) >= MAX_ACTIONS:
                raise HTTPException(409, f'В каталоге уже {MAX_ACTIONS} действий')
            if draft.pinned and sum(action.pinned for action in current.actions) >= MAX_PINNED:
                raise HTTPException(409, f'На стартовом экране уже закреплено {MAX_PINNED} действий')
            if draft.agent:
                service.registry.build(draft.agent)
            return _write_actions(path, [*current.actions, draft])

    @app.put('/api/quick-actions')
    def save_actions(draft: QuickActionsUpdate):
        if sum(action.pinned for action in draft.actions) > MAX_PINNED:
            raise ValueError(f'На стартовом экране можно закрепить до {MAX_PINNED} действий')
        path = service.root / 'data/quick_actions.json'
        with lock:
            if draft.revision:
                _require_revision(_read_actions(path), draft.revision)
            return _write_actions(path, draft.actions)

    @app.put('/api/quick-actions/category')
    def update_category(draft: CategoryUpdate):
        if not draft.category or draft.name == '':
            raise ValueError('Укажите название категории')
        path = service.root / 'data/quick_actions.json'
        with lock:
            current = _read_actions(path)
            _require_revision(current, draft.revision)
            names = {action.category.casefold() for action in current.actions}
            old_key = draft.category.casefold()
            if old_key not in names:
                raise HTTPException(404, 'Категория не найдена')
            name = draft.name or ''
            if name.casefold() in names - {old_key, ''}:
                raise ValueError('Категория с таким названием уже есть')
            actions = [action.model_copy(update={'category': name}) if action.category.casefold() == old_key else action
                       for action in current.actions]
            return {**_write_actions(path, actions), 'category': name}
