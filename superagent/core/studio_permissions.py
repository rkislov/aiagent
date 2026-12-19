"""Describe normal chat permissions for a draft. Never execute or discover tools here."""
from superagent.gateway.models import Agent
from superagent.gateway.registry import Registry
from superagent.integrations.catalog import BUILTINS, CONNECTION_FOR
from superagent.integrations.cloud_sources import CLOUD_TOOLS, EXCHANGE_TOOLS, SOURCES
from superagent.integrations.external_mcp import granted_tools
from superagent.integrations.garant import GARANT_TOOLS
from superagent.integrations.task_writes import WRITE_TOOLS

from .approval_text import TITLES
from .chat_connections import WEB_READ_TOOLS


_TITLES = {
    'office_list': 'Список личных документов', 'office_export_pdf': 'Экспорт в PDF',
    'office_redline': 'Правки в Word', 'office_compare_redline': 'Сравнение с правками в Word',
    'folder_documents': 'Документы умной папки', 'folder_analyze': 'Анализ документа в папке',
    'folder_search': 'Поиск в умной папке', 'knowledge_list': 'Список баз знаний',
    'schedule_list': 'Список расписаний', 'schedule_save': 'Сохранение расписания',
    'schedule_control': 'Управление расписанием', 'ssh_run': 'Выполнение команды по SSH',
    'morning_digest': 'Сводка почты, календаря и RSS', 'meeting_prep': 'Подготовка к встрече',
    'topic_monitor': 'Мониторинг темы в интернете и RSS', 'commitment_scan': 'Поиск обязательств',
    'invoice_check': 'Проверка счетов', 'reply_drafts': 'Черновики ответов',
    'one_c_read': 'Чтение 1С', 'jira_search': 'Поиск задач Jira', 'jira_issue': 'Чтение задачи Jira',
    'confluence_search': 'Поиск в Confluence', 'confluence_page': 'Чтение страницы Confluence',
    'confluence_publish_release': 'Публикация релиза в Confluence', 'redmine_issues': 'Поиск задач Redmine',
    'redmine_issue': 'Чтение задачи Redmine', 'bitrix24_tasks': 'Поиск задач Битрикс24',
    'bitrix24_task': 'Чтение задачи Битрикс24', 'bitrix24_leads': 'Чтение лидов Битрикс24',
    'task_dispatch': 'Распределение задач', 'stalled_tasks': 'Поиск зависших задач',
    'release_notes': 'Подготовка релиза', 'security_web_headers': 'Анализ заголовков',
    'security_cookie_flags': 'Проверка cookie', 'security_zap_report': 'Анализ отчёта ZAP',
    'security_osint': 'Сверка с бюллетенями', 'shodan_check': 'Проверка инвентаря Shodan',
}
for source, service, noun in [('jira', 'Jira', 'issue'), ('redmine', 'Redmine', 'issue'), ('bitrix24', 'Битрикс24', 'task')]:
    _TITLES[f'{source}_create_{noun}'] = 'Создание задачи ' + service
    _TITLES[f'{source}_update_{noun}'] = 'Изменение задачи ' + service


def skill_title(name):
    if name in CLOUD_TOOLS:
        source, action = CLOUD_TOOLS[name]
        title, kind, _ = SOURCES[source]
        action_name = {
            'read': 'Чтение писем' if kind == 'imap' else 'Чтение событий',
            'list': 'Список файлов', 'import': 'Импорт файла', 'calendars': 'Список календарей',
            'calendar': 'Чтение событий', 'contacts': 'Чтение контактов', 'inbox': 'Входящие',
            'message': 'Чтение письма',
            'create_draft': 'Сохранение черновика', 'create_event': 'Создание события',
        }
        return f'{action_name.get(action, action)} · {title}'
    if name in TITLES:
        return TITLES[name][:1].upper() + TITLES[name][1:]
    return _TITLES.get(name, name)


def _policy(skill, required):
    """Mirror the chat exceptions in AgentRunner._run. Only the runner grants access."""
    name = skill.name
    if name not in BUILTINS:
        p = skill.permissions
        guarded = required or skill.irreversible or p.filesystem or p.network or p.subprocess
        return ('always' if guarded else 'auto'), []
    if name in {'office_create', 'office_export_pdf'}:
        return 'auto', ['Сохранение нового файла в личном пространстве']
    if name == 'image_generate':
        return 'auto', ['В обычном чате запрос уходит модели изображений. Возможна отдельная оплата.']
    if name in EXCHANGE_TOOLS:
        return 'conditional', ['Одно согласие на выбранные действия Exchange до конца текущего запроса']
    if name in {'folder_search', 'folder_analyze'}:
        return 'conditional', ['Одно согласие на чтение всей подключённой папки в рамках запроса']
    if name == 'office_read':
        details = ['Для документов умной папки достаточно одного согласия на папку в рамках запроса']
        if not required:
            details.append('Вложения текущего сообщения читаются сразу')
        return 'conditional', details
    if required:
        return 'always', []
    if name == 'office_redline':
        return 'conditional', ['Для DOCX из текущего сообщения правки сохраняются в копии без подтверждения']
    if name == 'presentation_create':
        return 'conditional', ['Подтверждение для генерации иллюстраций. Возможна отдельная оплата.']
    if name in WEB_READ_TOOLS:
        return 'conditional', ['При включённом веб-доступе подтверждение не запрашивается']
    if name in {'schedule_list', 'office_list', 'knowledge_list', 'folder_documents'}:
        return 'auto', []
    return 'always', []


def _skill(registry, agent, name):
    skill = registry.skills[name]
    approval, details = _policy(skill, name in agent.confirmation_required)
    p = skill.permissions
    details.extend('Файлы · ' + path for path in p.filesystem)
    if name in GARANT_TOOLS and registry.config.connections.garant.auth_mode == 'browser':
        details.append('Сеть · internet.garant.ru:443')
    else:
        details.extend('Сеть · ' + host.rpartition('@')[-1] for host in p.network)
    if p.subprocess:
        details.append('Запуск дочерних процессов')
    if name not in BUILTINS and not details:
        details.append('Python без дополнительных разрешений')
    if name in CONNECTION_FOR and not getattr(registry.config.connections, CONNECTION_FOR[name]).enabled:
        details.append('Подключение выключено')
    elif name.startswith('exchange_online_create_') and not registry.config.connections.exchange_online.allow_writes:
        details.append('Для записи разрешите создание черновиков и событий в подключении Microsoft 365.')
    if skill.irreversible:
        details.append('Действие отмечено как необратимое')
    if name in agent.skill_models and name not in WRITE_TOOLS:
        details.append('Задача и результат передаются дополнительной модели · ' + agent.skill_models[name])
    return dict(kind='skill', name=name, title=skill_title(name), details=details, approval=approval)


def studio_permissions(registry: Registry, agent: Agent) -> list[dict]:
    """Use the validated draft, including any implicit tools supplied by the caller."""
    rows = [_skill(registry, agent, name) for name in agent.skills]
    guides, _ = registry.resolve_guides(agent.guides)
    for name, guide in guides.items():
        mode = 'В каждом запросе' if guide.always_apply else 'По запросу модели'
        rows.append(dict(kind='guide', name=name, title=name, approval='none',
                         details=[mode + ' · текстовая инструкция без дополнительных прав']))
    grants = granted_tools(registry.root, agent)
    for name in agent.mcp_tools:
        grant = grants.get(name)
        if not grant or name in agent.skills:
            rows.append(dict(kind='mcp', name=name, title=name, approval='unavailable',
                             details=['Проверьте подключение и доступ к инструменту MCP']))
            continue
        title, token = grant.title, grant.connection.secret()
        rows.append(dict(kind='mcp', name=name, title=title.replace(token, '…') if token else title,
                         approval='always', details=['Аргументы передаются внешнему серверу MCP']))
    for name in agent.subagents:
        helper = registry.agents[name]
        model = helper.model
        if name.startswith('shared_') or model.partition(':')[0] != agent.model.partition(':')[0]:
            model = agent.model
        rows.append(dict(kind='subagent', name=name, title=helper.title or name, approval='always',
                         details=['Только поручение и выбранные вложения, без истории и инструментов',
                                  'Модель помощника · ' + model]))
    return rows
