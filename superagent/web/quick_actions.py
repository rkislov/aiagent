from typing import Literal

from pydantic import Field, field_validator

from superagent.gateway.models import StrictModel
from superagent.gateway.registry import atomic_write


MAX_ACTIONS = 12


class QuickAction(StrictModel):
    title: str = Field(max_length=80)
    description: str = Field(default='', max_length=160)
    mode: Literal['prompt', 'inbox', 'draft'] = 'prompt'
    prompt: str = Field(max_length=4000)

    @field_validator('title', 'prompt')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Укажите название действия и текст запроса')
        return value.strip()


class QuickActions(StrictModel):
    actions: list[QuickAction] = Field(max_length=MAX_ACTIONS)


class StoredQuickActions(QuickActions):
    version: Literal[1, 2] = 1


DOCUMENT_ACTION = QuickAction(
    title='Проанализировать документ',
    description='Краткое содержание, ключевые факты и риски',
    mode='draft',
    prompt=('Проанализируй прикреплённый документ. Кратко изложи содержание, выдели ключевые факты, даты, суммы, '
            'обязательства и возможные риски, если они есть. Укажи источник существенных выводов: страницы, пункты или разделы. '
            'Для договора учти интересы указанной стороны. Если документ ещё не приложен, попроси прикрепить его '
            'или указать файл из подключённой умной папки.'),
)


DEFAULT_ACTIONS = QuickActions(actions=[
    QuickAction(title='Разобрать входящие', description='Прочитать свежие письма IMAP и выделить задачи', mode='inbox',
                prompt='Разбери входящие письма. По полученным письмам выдели срочные вопросы, задачи и сроки. Если писем нет или чтение не состоялось, скажи об этом.'),
    QuickAction(title='Сохранить результат', description='Подготовить документ Word',
                prompt='Подготовь документ Word по материалам диалога. Если материалов ещё нет, уточни, о чём должен быть документ.'),
    DOCUMENT_ACTION,
])


def register_quick_actions(app, service):
    @app.get('/api/quick-actions')
    def get_actions():
        path = service.root / 'data/quick_actions.json'
        try:
            saved = StoredQuickActions.model_validate_json(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return DEFAULT_ACTIONS
        actions = saved.actions
        if (saved.version == 1 and 0 < len(actions) < MAX_ACTIONS
                and all(action.title.casefold() != DOCUMENT_ACTION.title.casefold() for action in actions)):
            actions = [*actions, DOCUMENT_ACTION]
        return QuickActions(actions=actions)

    @app.put('/api/quick-actions')
    def save_actions(draft: QuickActions):
        saved = StoredQuickActions(actions=draft.actions, version=2)
        atomic_write(service.root / 'data/quick_actions.json', saved.model_dump_json(indent=2))
        return draft
