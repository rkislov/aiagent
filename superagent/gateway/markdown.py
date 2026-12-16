"""Portable agent definitions and instruction-only skills."""
import re
from pathlib import Path

import yaml
from pydantic import Field, ValidationError

from .models import Agent, StrictModel, GUIDE_NAME


class Guide(StrictModel):
    name: str = Field(pattern=GUIDE_NAME)
    description: str = Field(min_length=1, max_length=1024)
    always_apply: bool = Field(False, alias="always-apply")
    instructions: str = Field(min_length=1, max_length=100_000)


class HeaderError(ValueError):
    """A validation message safe to display without echoing the uploaded file."""


class HeaderLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        event = self.peek_event()
        if event.anchor or event.tag or self.depth > 5:
            raise HeaderError('В шапке не поддерживаются ссылки, теги и глубокая вложенность.')
        self.depth += 1
        node = super().compose_node(parent, index)
        self.depth -= 1
        return node

    depth = 0

    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value) or any(type(k) is not str for k in result):
            raise HeaderError('Названия полей в шапке должны быть строками без повторов.')
        return result


def split_markdown(text):
    text = text.removeprefix('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
    if len(text.encode()) > 512 * 1024 or '\x00' in text:
        raise ValueError('Нужен текстовый файл UTF-8 до 512 КиБ.')
    header = {}
    if re.match(r'^---[ \t]*(?:\n|$)', text):
        parts = re.split(r'^---[ \t]*(?:\n|$)', text, maxsplit=2, flags=re.M)
        if len(parts) != 3:
            raise ValueError('Завершите шапку отдельной строкой ---')
        _, raw, text = parts
        try:
            header = yaml.load(raw, Loader=HeaderLoader) if raw.strip() else {}
        except HeaderError:
            raise
        except (yaml.YAMLError, RecursionError, OverflowError, TypeError, ValueError):
            raise ValueError('Ошибка в YAML-шапке. Проверьте отступы и значения полей.') from None
        if not isinstance(header, dict) or 'instructions' in header:
            raise ValueError('В шапке укажите настройки, а инструкции напишите после строки ---')
    if not text.strip():
        raise ValueError('Добавьте инструкции в текст Markdown.')
    return header, text


def markdown_fields(text, *, guide=False, local=False):
    header, body = split_markdown(text)
    if guide:
        model = Guide
        defaults = {'name': 'draft', 'description': 'draft'}
    else:
        model = Agent
        defaults = {'name': 'draft', 'model': 'demo:office'}
        if not local and {'memory', 'template_id'} & header.keys():
            raise ValueError('Уберите memory и template_id. Эти параметры остаются в рабочем пространстве.')
    try:
        value = model.model_validate({**defaults, **header, 'instructions': body}, strict=True)
    except ValidationError as error:
        fields = ', '.join(dict.fromkeys(str(e['loc'][0]) for e in error.errors() if e['loc']))
        raise ValueError('Проверьте поля Markdown — ' + fields[:200]) from None
    if value.name.startswith('shared_') and not guide:
        raise ValueError('Префикс shared_ зарезервирован для общих агентов.')
    return value.model_dump(by_alias=True, include=value.model_fields_set - (defaults.keys() - header.keys()))


def as_markdown(value, *, local=False):
    fields = value.model_dump(by_alias=True, exclude_none=True)
    body = fields.pop('instructions')
    if not local:
        fields.pop('memory', None)
        fields.pop('template_id', None)
    if isinstance(value, Agent):
        for key in ('skills','guides','subagents','mcp_tools','confirmation_required','skill_models'):
            if not fields.get(key):
                fields.pop(key, None)
    return '---\n' + yaml.safe_dump(fields, allow_unicode=True, sort_keys=False) + '---\n' + body


def read_agent(path: Path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Агент должен быть обычным файлом.')
    text = path.read_text(encoding='utf-8-sig')
    if path.suffix.lower() == '.md':
        fields = markdown_fields(text, local=True)
        fields.setdefault('name', path.stem)
        if 'model' not in fields:
            raise ValueError('Укажите model в шапке Markdown или импортируйте файл через конструктор.')
        return Agent.model_validate(fields)
    return Agent.model_validate(yaml.safe_load(text))
