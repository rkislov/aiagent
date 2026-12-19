"""One approval saves one Exchange draft or personal calendar appointment."""
import re
from copy import deepcopy
from datetime import datetime
from email.errors import HeaderParseError
from email.headerregistry import Address
from threading import Lock

from .cloud_sources import CLOUD_TOOLS, EXCHANGE_WRITES, SOURCES
from .exchange import calendar_window, exchange_id


def _text(value, label, maximum, *, multiline=False):
    if (len(value) > maximum or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]', value)
            or (not multiline and any(c in value for c in '\r\n\t'))):
        raise ValueError(f'Проверьте поле «{label}». Допустимо до {maximum} символов без управляющих знаков.')
    return value.strip()


def _addresses(values):
    addresses = []
    for value in values:
        address = _text(value, 'Адрес получателя', 254)
        try:
            parsed = Address(addr_spec=address)
            if not parsed.username or not parsed.domain or address != parsed.addr_spec:
                raise ValueError
        except (ValueError, HeaderParseError, IndexError):
            raise ValueError('Укажите каждый адрес получателя отдельно в формате user@example.com.') from None
        addresses.append(address)
    return addresses


def _prepare(action, payload):
    fields = {'subject': _text(payload['subject'], 'Тема', 255),
              'body': _text(payload['body'], 'Текст', 50000, multiline=True)}
    if not fields['subject']:
        raise ValueError('Укажите тему письма или название события.')
    if action == 'create_draft':
        if not fields['body']:
            raise ValueError('Добавьте текст черновика.')
        fields.update(to=_addresses(payload['to']), cc=_addresses(payload['cc']))
    else:
        calendar = payload['calendar']
        if calendar:
            exchange_id(calendar)
        calendar_window(payload)
        fields.update(calendar=calendar, location=_text(payload['location'], 'Место', 255),
                      start=datetime.fromisoformat(payload['start']).isoformat(),
                      end=datetime.fromisoformat(payload['end']).isoformat())
    return fields


class ExchangeWritePlan:
    def __init__(self, hub, name, payload):
        if name not in EXCHANGE_WRITES:
            raise ValueError('Неизвестное действие Exchange')
        self._hub = hub
        self._source, self._action = CLOUD_TOOLS[name]
        cfg = getattr(hub.config.connections, self._source)
        if not cfg.enabled or not cfg.key():
            raise ValueError('Настройте и включите подключение Exchange.')
        if self._source == 'exchange_online' and not cfg.allow_writes:
            raise ValueError('Включите запись в настройках Microsoft 365 и войдите в Microsoft заново.')
        self._config = cfg.model_copy(deep=True)
        self._fields = _prepare(self._action, payload)
        self._lock = Lock()
        self._used = False

    @property
    def preview(self):
        result = {'service': SOURCES[self._source][0], **deepcopy(self._fields)}
        if self._source == 'exchange_server':
            result.update(server=self._config.url, account=self._config.username)
        if self._action == 'create_draft':
            result['notice'] = 'Письмо сохранится в «Черновиках». Получателям ничего не отправится.'
        else:
            result['calendar'] = result['calendar'] or 'Основной календарь'
            result['notice'] = 'Событие появится в вашем календаре. Приглашения не рассылаются.'
        return result

    def execute(self, *, confirmed=False):
        if confirmed is not True:
            raise PermissionError('Для записи в Exchange требуется подтверждение.')
        with self._lock:
            if self._used:
                raise PermissionError('Подтверждение уже использовано.')
            self._used = True
        if getattr(self._hub.config.connections, self._source) != self._config:
            raise ValueError('Подключение Exchange изменилось. Проверьте данные и подтвердите действие заново.')
        if self._source == 'exchange_server':
            from .exchange_ews import create_ews_item
            item_id = create_ews_item(self._config, self._action, self._fields)
        else:
            from .exchange import create_graph_item
            item_id = create_graph_item(self._config, self._hub.root, self._action, self._fields)
        if not isinstance(item_id, str) or not item_id.strip():
            raise ValueError('Exchange не подтвердил сохранение. Проверьте результат перед повтором.')
        result = {'saved': True, 'id': item_id, 'subject': self._fields['subject']}
        if self._action == 'create_draft':
            return {**result, 'kind': 'draft', 'sent': False}
        return {**result, 'kind': 'event', 'invitations_sent': False,
                'start': self._fields['start'], 'end': self._fields['end']}
