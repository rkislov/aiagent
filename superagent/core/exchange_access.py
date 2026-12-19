"""Exchange consent belongs to one interactive turn, never to the session."""
from copy import deepcopy
import json

from superagent.integrations.cloud_sources import CLOUD_TOOLS, EXCHANGE_TOOLS, EXCHANGE_WRITES, SOURCES
from superagent.integrations.exchange import calendar_window


_TITLES = {
    'inbox': 'Список входящих',
    'message': 'Текст писем',
    'calendars': 'Список календарей',
    'calendar': 'События календаря',
    'contacts': 'Личные контакты',
    'create_draft': 'Сохранение черновиков',
    'create_event': 'Добавление событий',
}
_GUIDES = {'starter:exchange-draft': 'create_draft', 'starter:exchange-event': 'create_event'}


class ExchangeDenied(PermissionError):
    """A refused, stale or already used Exchange permission."""


class ExchangeAccess:
    def __init__(self, config, names, guides):
        self.offered = frozenset(names & EXCHANGE_TOOLS)
        self._sources = {CLOUD_TOOLS[name][0] for name in self.offered}
        self._configs = {s: getattr(config.connections, s).model_copy(deep=True) for s in self._sources}
        self._guide_writes = {_GUIDES[g] for g in guides if g in _GUIDES}
        self._attempts = set()
        self.defaults = frozenset()
        self.allowed = None

    def add_plan_field(self, tools):
        # A first read may be necessary before the model knows a draft's contents.
        # Suggestions only preselect visible checkboxes. They never grant permission.
        for tool in tools:
            fn = tool['function']
            if fn['name'] not in self.offered or fn['name'] in EXCHANGE_WRITES:
                continue
            source, _ = CLOUD_TOOLS[fn['name']]
            actions = self._writes(source)
            if actions:
                fn['parameters']['properties']['planned_writes'] = {
                    'type': 'array', 'items': {'type': 'string', 'enum': sorted(actions)},
                    'description': 'При первом чтении перечисли действия записи, явно запрошенные пользователем '
                                   'на это задание. Для обычного чтения передай [].',
                }

    def _writes(self, source):
        return {CLOUD_TOOLS[name][1] for name in self.offered & EXCHANGE_WRITES
                if CLOUD_TOOLS[name][0] == source}

    def remaining(self, tools):
        """Stop suggesting unavailable tools once the user has made their choice."""
        visible = []
        for tool in tools:
            fn = tool['function']
            if fn['name'] in self.offered:
                if fn['name'] not in self.allowed:
                    continue
                if 'planned_writes' in fn['parameters']['properties']:
                    tool = deepcopy(tool)
                    del tool['function']['parameters']['properties']['planned_writes']
            visible.append(tool)
        return visible

    def take_plan(self, name, payload):
        if name in EXCHANGE_WRITES or not isinstance(payload, dict) or 'planned_writes' not in payload:
            return set()
        proposed = payload.pop('planned_writes')
        available = self._writes(CLOUD_TOOLS[name][0])
        if not isinstance(proposed, list) or any(not isinstance(a, str) or a not in available for a in proposed):
            raise ValueError('Укажите только доступные типы записи Exchange в planned_writes.')
        return set(proposed)

    def prepare(self, approval, calls, planned):
        first = approval['skill']
        primary = CLOUD_TOOLS[first][0]
        batch = {call.get('function', {}).get('name') for call in calls} & self.offered
        active = {CLOUD_TOOLS[name][0] for name in batch}
        defaults = {name for name in self.offered - EXCHANGE_WRITES if CLOUD_TOOLS[name][0] in active}
        defaults.update(batch)
        defaults.update(f'{primary}_{action}' for action in planned | self._guide_writes)
        self.defaults = frozenset(defaults & self.offered)
        accounts = []
        for source in sorted(self._sources, key=lambda s: s != primary):
            config = self._configs[source]
            actions = []
            for action, title in _TITLES.items():
                name = f'{source}_{action}'
                if name in self.offered:
                    actions.append({'name': name, 'title': title, 'selected': name in self.defaults})
            accounts.append({'source': source, 'service': SOURCES[source][0],
                             'server': getattr(config, 'url', ''), 'account': getattr(config, 'username', ''),
                             'actions': actions})
        # Clients predating the picker show only the preview and accept the defaults.
        summary = []
        for account in accounts:
            selected = [a['title'] for a in account['actions'] if a['selected']]
            if selected:
                service = ' · '.join(filter(None, (account['service'], account['account'], account['server'])))
                summary.append(f"{service} — {', '.join(selected)}")
        preview = deepcopy(approval.get('preview', approval['input']))
        preview['fields'] = ['До конца задания без повторных вопросов', *summary]
        approval.update(skill='exchange_access', tool_title='Доступ к Exchange на одно задание',
                        exchange_scope={'first_skill': first, 'accounts': accounts},
                        input=deepcopy(approval['input']), preview=preview)

    def decide(self, decision):
        if self.allowed is not None:
            raise ExchangeDenied('Решение по Exchange уже принято.')
        if decision is True:
            self.allowed = self.defaults
        elif isinstance(decision, frozenset) and decision <= self.offered:
            self.allowed = decision
        else:
            self.allowed = frozenset()

    def check(self, name, config):
        source = CLOUD_TOOLS[name][0]
        if not self.allowed or name not in self.allowed:
            raise ExchangeDenied('Действие Exchange не разрешено для этого задания. Повторно не запрашивай доступ.')
        if getattr(config.connections, source) != self._configs[source]:
            self.allowed = frozenset()
            raise ExchangeDenied('Подключение Exchange изменилось. Начните новое задание.')

    def reserve_write(self, name, plan):
        # Reserve before I/O, including when a timeout leaves the outcome unknown.
        preview = plan.preview
        if 'start' in preview:
            preview['start'], preview['end'] = calendar_window(preview)
        key = (name, json.dumps(preview, sort_keys=True, ensure_ascii=False))
        if key in self._attempts:
            raise ExchangeDenied('Эта запись Exchange уже запрашивалась. Проверьте результат перед повтором.')
        self._attempts.add(key)
