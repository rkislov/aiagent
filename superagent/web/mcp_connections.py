from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from superagent.integrations.external_mcp import Connection, ConnectionDraft, ConnectionId, MCPConnections, discover


def register_mcp_connections(app, service, lock):
    def store():
        return MCPConnections(service.root)

    def find(rows, connection_id):
        for index, row in enumerate(rows):
            if row.id == connection_id:
                return index, row
        raise HTTPException(404, 'Подключение MCP не найдено')

    def upsert(draft, previous=None):
        changed_url = previous is not None and previous.url != draft.url
        token = draft.token
        if not token and previous and not changed_url and not draft.clear_token:
            token = previous.token
        return Connection(id=previous.id if previous else uuid4().hex, title=draft.title,
                          url=draft.url, token=token, enabled=draft.enabled, revision=uuid4().hex,
                          tools=previous.tools if previous and not changed_url else [])

    def validate(draft):
        try:
            return ConnectionDraft.model_validate(draft)
        except ValidationError as exc:
            messages = [row['msg'].removeprefix('Value error, ') for row in exc.errors(include_input=False)]
            raise ValueError('\n'.join(messages)) from None

    @app.get('/api/mcp-connections')
    def get_connections():
        return [row.view() for row in store().list()]

    @app.post('/api/mcp-connections', status_code=201)
    def create_connection(draft: dict):
        draft = validate(draft)
        with lock:
            storage = store()
            rows = storage.list()
            if len(rows) >= 25:
                raise HTTPException(409, 'Достигнут предел в 25 MCP-подключений')
            created = upsert(draft)
            storage.save([*rows, created])
            return created.view()

    @app.put('/api/mcp-connections/{connection_id}')
    def update_connection(connection_id: ConnectionId, draft: dict):
        draft = validate(draft)
        with lock:
            storage = store()
            rows = storage.list()
            index, previous = find(rows, connection_id)
            rows[index] = upsert(draft, previous)
            storage.save(rows)
            return rows[index].view()

    @app.post('/api/mcp-connections/{connection_id}/discover')
    def refresh_connection(connection_id: ConnectionId):
        storage = store()
        _, before = find(storage.list(), connection_id)
        if not before.enabled:
            raise ValueError('Включите подключение MCP перед обновлением инструментов')
        secret = before.secret()
        tools = discover(before, lambda text: service.audit.redact(text.replace(secret, '[REDACTED]') if secret else text))
        with lock:
            rows = storage.list()
            index, current = find(rows, connection_id)
            if current.revision != before.revision:
                raise HTTPException(409, 'Подключение изменилось. Повторите проверку.')
            rows[index] = current.model_copy(update={'tools': tools, 'revision': uuid4().hex})
            storage.save(rows)
            return rows[index].view()

    @app.delete('/api/mcp-connections/{connection_id}', status_code=204)
    def delete_connection(connection_id: ConnectionId):
        with lock:
            storage = store()
            rows = storage.list()
            index, _ = find(rows, connection_id)
            storage.save(rows[:index] + rows[index + 1:])
