"""Private MCP connections and per-agent, approval-bound tool grants."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Annotated
from uuid import uuid4

from pydantic import Field, SecretStr, StringConstraints, field_validator

from superagent.gateway.markdown import read_agent
from superagent.gateway.models import StrictModel
from .mcp_transport import exchange, list_tools, mcp_url


ToolAlias = Annotated[str, Field(pattern=r'^mcp_[a-z0-9_]{1,61}$')]
ConnectionId = Annotated[str, Field(pattern=r'^[a-f0-9]{32}$')]


class Tool(StrictModel):
    alias: ToolAlias
    name: str
    description: str
    schema_: dict = Field(alias='schema', serialization_alias='schema')


class ConnectionDraft(StrictModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    url: str = Field(max_length=1000)
    token: SecretStr | None = Field(default=None, max_length=4096)
    enabled: bool = True
    clear_token: bool = False

    _url = field_validator('url')(mcp_url)

    @field_validator('token')
    @classmethod
    def token_header(cls, value):
        if value and not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', value.get_secret_value()):
            raise ValueError('Токен MCP должен быть одной строкой без пробелов')
        return value


class Connection(StrictModel):
    id: ConnectionId
    title: str
    url: str
    token: SecretStr | None = None
    enabled: bool
    revision: ConnectionId
    tools: list[Tool] = Field(default_factory=list)

    def secret(self):
        return self.token.get_secret_value() if self.token else ''

    def view(self):
        return {'id': self.id, 'title': self.title, 'url': self.url, 'enabled': self.enabled,
                'token_present': bool(self.token), 'revision': self.revision,
                'tools': [{'alias': tool.alias, 'name': tool.name, 'description': tool.description} for tool in self.tools]}


class MCPConnections:
    def __init__(self, root):
        self.path = root / 'data/mcp_connections.json'
        if self.path.is_symlink() or not self.path.resolve().is_relative_to(root / 'data'):
            raise ValueError('Недопустимое хранилище MCP')

    def list(self):
        try:
            rows = json.loads(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return []
        return [Connection.model_validate(item) for item in rows]

    def save(self, rows):
        from superagent.gateway.registry import atomic_write
        body = [{**item.model_dump(mode='json', by_alias=True), 'token': item.secret() or None} for item in rows]
        atomic_write(self.path, json.dumps(body, ensure_ascii=False, indent=2))


def _tool_alias(connection, name, schema):
    identity = json.dumps([connection.id, connection.url, name, schema], sort_keys=True, ensure_ascii=False)
    digest = sha256(identity.encode()).hexdigest()[:24]
    slug = re.sub(r'[^a-z0-9]+', '_', name.lower()).strip('_')[:24] or 'tool'
    return f'mcp_{slug}_{digest}'


def discover(connection, redact):
    tools = []
    seen = set()
    secret = connection.secret()
    for remote in exchange(connection.url, connection.secret(), list_tools):
        schema = remote.input_schema
        raw = json.dumps(schema, ensure_ascii=False)
        if (not remote.name or len(remote.name) > 128 or remote.name in seen
                or schema.get('type') != 'object' or len(raw.encode()) > 16_000
                or (secret and (secret in remote.name or secret in raw))):
            continue
        seen.add(remote.name)
        # Descriptions are supplied by the remote server.
        description = redact(remote.description or remote.name)[:1200]
        tools.append(Tool(alias=_tool_alias(connection, remote.name, schema), name=remote.name,
                          description=description, schema=schema))
    return tools


@dataclass(frozen=True)
class GrantedTool:
    connection: Connection
    tool: Tool

    def schema(self):
        return {'type': 'function', 'function': {
            'name': self.tool.alias, 'description': f'{self.connection.title} · {self.tool.description}',
            'parameters': self.tool.schema_,
        }}

    @property
    def title(self):
        return f'{self.connection.title} · {self.tool.name}'


def granted_tools(root, agent):
    if not agent.mcp_tools or agent.name.startswith('shared_'):
        return {}
    aliases = set(agent.mcp_tools)
    return {tool.alias: GrantedTool(connection, tool) for connection in MCPConnections(root).list() if connection.enabled
            for tool in connection.tools if tool.alias in aliases}


def current_grants(registry, agent, snapshot):
    """Keep revocations and changed connections out of subsequent model requests."""
    path = registry.path('agents', agent.name)
    if path.is_symlink() or not path.is_file():
        return {}
    current_agent = read_agent(path)
    if current_agent.name != agent.name:
        return {}
    current = granted_tools(registry.root, current_agent)
    return {alias: grant for alias, grant in snapshot.items()
            if alias in current and current[alias].connection.revision == grant.connection.revision}


def _check_grant(registry, agent, grant):
    if not current_grants(registry, agent, {grant.tool.alias: grant}):
        raise PermissionError('Подключение или доступ агента изменились. Запустите запрос заново.')


def execute_tool(registry, agent, grant, call, confirm, stopped, redact):
    from urllib.parse import urlsplit

    secret = grant.connection.secret()

    def clean(value):
        return redact(value.replace(secret, '[REDACTED]') if secret else value)

    payload = None
    try:
        if stopped():
            raise PermissionError('Запуск остановлен')
        arguments = call.get('arguments', '{}')
        if len(arguments.encode()) > 32_000:
            raise ValueError('Аргументы MCP превышают 32 КБ')
        payload = json.loads(arguments)
        if not isinstance(payload, dict):
            raise ValueError('Аргументы MCP должны быть JSON-объектом')
        _check_grant(registry, agent, grant)
        event = {
            'type': 'confirmation', 'id': uuid4().hex, 'skill': grant.tool.alias, 'tool_title': grant.title,
            'input': payload, 'permissions': {'network': [urlsplit(grant.connection.url).netloc]},
            'preview': {'endpoint': urlsplit(grant.connection.url).netloc, 'input': payload,
                        'notice': 'Эти параметры будут переданы внешнему серверу MCP. Инструмент может изменить данные.'},
        }
        yield event
        if not confirm or confirm(event) is not True or stopped():
            raise PermissionError('Вызов инструмента MCP требует подтверждения')
        _check_grant(registry, agent, grant)
        yield {'type': 'skill_start', 'skill': grant.tool.alias, 'tool_title': grant.title, 'input': payload}
        if stopped():
            raise PermissionError('Запуск остановлен')
        _check_grant(registry, agent, grant)

        async def invoke(session):
            return await session.call_tool(grant.tool.name, arguments=payload)

        result = exchange(grant.connection.url, secret, invoke)
        text = clean('\n'.join(item.text for item in result.content if item.type == 'text'))
        output = {'text': text[:24_000], 'untrusted': True}
        if len(text) > 24_000:
            output['truncated'] = True
        if result.structured_content is not None:
            data = clean(json.dumps(result.structured_content, ensure_ascii=False))
            if len(data) <= 24_000:
                output['structured'] = json.loads(data)
            else:
                output['truncated'] = True
        if result.is_error:
            output['error'] = 'Сервер MCP сообщил об ошибке инструмента'
        return payload, output, 'error' if result.is_error else 'ok'
    except PermissionError as exc:
        return payload, {'error': clean(str(exc))}, 'denied'
    except Exception as exc:
        return payload, {'error': clean(str(exc))}, 'error'
