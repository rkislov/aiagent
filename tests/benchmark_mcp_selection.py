"""Optional local comparison. Uses synthetic MCP schemas and never dispatches a tool."""
import json

import httpx

from superagent.integrations.external_mcp import Connection, GrantedTool, Tool, _tool_alias
from superagent.integrations.mcp_selection import (
    MCP_INSTRUCTIONS, SEARCH_INSTRUCTIONS, SEARCH_NAME, SEARCH_SCHEMA, rank_tools, search_result,
)


TOOLS = [
    ('find_contract', 'Найти договор по названию контрагента.', 'company'),
    ('contract_status', 'Проверить статус согласования договора по его номеру.', 'number'),
    ('contract_pdf', 'Скачать подписанный договор в PDF по номеру.', 'number'),
    ('contract_renewal', 'Узнать дату продления договора по номеру.', 'number'),
    ('find_invoice', 'Найти счета на оплату по названию контрагента.', 'company'),
    ('invoice_status', 'Проверить статус оплаты счёта по номеру.', 'number'),
    ('invoice_pdf', 'Скачать счёт в PDF по его номеру.', 'number'),
    ('invoice_due', 'Узнать срок оплаты счёта по номеру.', 'number'),
    ('search_contacts', 'Искать контакты сотрудников по фамилии.', 'surname'),
    ('department_staff', 'Список сотрудников по названию отдела.', 'department'),
    ('office_address', 'Показать адрес офиса в заданном городе.', 'city'),
    ('leave_balance', 'Остаток дней отпуска сотрудника по его фамилии.', 'surname'),
    ('find_rooms', 'Свободные переговорные на заданную дату.', 'date'),
    ('list_meetings', 'Показать встречи в календаре на заданную дату.', 'date'),
    ('meeting_minutes', 'Скачать протокол встречи по идентификатору.', 'meeting_id'),
    ('meeting_attendees', 'Показать участников встречи по идентификатору.', 'meeting_id'),
    ('find_ticket', 'Search support tickets by subject.', 'subject'),
    ('ticket_status', 'Check the current status of a support ticket.', 'ticket_id'),
    ('ticket_owner', 'Identify the assignee of a support ticket.', 'ticket_id'),
    ('ticket_history', 'List comments and changes for a support ticket.', 'ticket_id'),
    ('order_status', 'Check shipping status by order ID.', 'order_id'),
    ('order_items', 'List products purchased in an order.', 'order_id'),
    ('stock_level', 'Check warehouse inventory for a product SKU.', 'sku'),
    ('stock_location', 'Find the storage location for a product SKU.', 'sku'),
]
TASKS = [
    ('Проверь статус согласования договора 103.', 'contract_status'),
    ('Когда дата продления договора 540?', 'contract_renewal'),
    ('Скачай PDF счёта 912.', 'invoice_pdf'),
    ('Нужны все счета контрагента «Луна».', 'find_invoice'),
    ('Найди контакты Петровой.', 'search_contacts'),
    ('Сколько дней отпуска осталось у Иванова?', 'leave_balance'),
    ('Какие переговорные свободны 2026-12-17?', 'find_rooms'),
    ('Кто участвовал во встрече с идентификатором M15?', 'meeting_attendees'),
    ('Who is the assignee for support ticket T123?', 'ticket_owner'),
    ('Show the comments on ticket T70.', 'ticket_history'),
    ('What products did we purchase in order A11?', 'order_items'),
    ('В каком месте на складе лежит товар P92?', 'stock_location'),
]
MODEL = 'llama3.1:8b'


def catalog():
    server = Connection(id='1' * 32, revision='2' * 32, title='Workspace',
                        url='https://workspace.example.org/mcp', enabled=True)
    grants = {}
    for name, description, key in TOOLS:
        schema = {'type': 'object', 'properties': {key: {'type': 'string'}},
                  'required': [key], 'additionalProperties': False}
        alias = _tool_alias(server, name, schema)
        tool = Tool(alias=alias, name=name, description=description, schema=schema)
        grants[alias] = GrantedTool(server, tool)
    return grants


def trial(client, grants, task, expected, search):
    instructions = 'Выбери и вызови один подходящий инструмент для задачи пользователя.' + MCP_INSTRUCTIONS
    messages = [{'role': 'system', 'content': instructions + (SEARCH_INSTRUCTIONS if search else '')},
                {'role': 'user', 'content': task}]
    selected = rank_tools(grants, task) if search else grants
    seen = any(grant.tool.name == expected for grant in selected.values())
    incoming = outgoing = 0
    chosen = None
    for step in range(3):
        tools = [grant.schema() for grant in selected.values()]
        if search:
            tools.append(SEARCH_SCHEMA)
        response = client.post('/api/chat', json={
            'model': MODEL, 'tools': tools, 'messages': messages, 'stream': False,
            'options': {'temperature': 0, 'seed': 42, 'num_ctx': 8192, 'num_predict': 128},
        }).raise_for_status().json()
        incoming += response['prompt_eval_count']
        outgoing += response['eval_count']
        message = response['message']
        calls = message.get('tool_calls', [])
        if len(calls) != 1:
            break
        fn = calls[0]['function']
        if fn['name'] in selected:
            chosen = selected[fn['name']].tool.name
            break
        if not search or fn['name'] != SEARCH_NAME:
            break
        query = fn['arguments'].get('query')
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            break
        selected = rank_tools(grants, query)
        messages.extend([message, {'role': 'tool', 'name': SEARCH_NAME,
                                   'content': json.dumps(search_result(selected), ensure_ascii=False)}])
    print(expected, chosen, incoming, outgoing, step + 1, flush=True)
    return seen, chosen == expected, incoming, outgoing, step + 1


if __name__ == '__main__':
    with httpx.Client(base_url='http://127.0.0.1:19857', timeout=180, trust_env=False) as client:
        print(client.get('/api/version').raise_for_status().json(), MODEL)
        for search in (False, True):
            print('retrieval' if search else 'full', flush=True)
            rows = [trial(client, catalog(), task, expected, search) for task, expected in TASKS]
            print('covered, correct, prompt, completion, calls:', *map(sum, zip(*rows)), flush=True)
