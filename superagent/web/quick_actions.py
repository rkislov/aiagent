from typing import Literal

from pydantic import Field, field_validator

from superagent.gateway.models import StrictModel
from superagent.gateway.registry import atomic_write


class QuickAction(StrictModel):
    title: str = Field(max_length=80)
    description: str = Field(default='', max_length=160)
    mode: Literal['prompt', 'inbox'] = 'prompt'
    prompt: str = Field(max_length=4000)

    @field_validator('title', 'prompt')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Укажите название действия и текст запроса')
        return value.strip()


class QuickActions(StrictModel):
    actions: list[QuickAction] = Field(max_length=12)


DEFAULT_ACTIONS = QuickActions(actions=[
    QuickAction(title='Разобрать входящие', description='Прочитать свежие письма IMAP и выделить задачи', mode='inbox',
                prompt='Разбери входящие письма. По полученным письмам выдели срочные вопросы, задачи и сроки. Если писем нет или чтение не состоялось, скажи об этом.'),
    QuickAction(title='Сохранить результат', description='Подготовить документ Word',
                prompt='Подготовь документ Word по материалам диалога. Если материалов ещё нет, уточни, о чём должен быть документ.'),
])


def register_quick_actions(app, service):
    @app.get('/api/quick-actions')
    def get_actions():
        path = service.root / 'data/quick_actions.json'
        try:
            return QuickActions.model_validate_json(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return DEFAULT_ACTIONS

    @app.put('/api/quick-actions')
    def save_actions(draft: QuickActions):
        atomic_write(service.root / 'data/quick_actions.json', draft.model_dump_json(indent=2))
        return draft
