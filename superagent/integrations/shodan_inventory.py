"""Read Shodan port summaries for the saved personal inventory."""

import json
from contextlib import closing
from datetime import datetime
from http.client import HTTPSConnection, HTTPException
from urllib.parse import urlencode


SHODAN_API = 'https://api.shodan.io'
SHODAN_HOST = 'api.shodan.io'
MAX_RESPONSE = 256_000


def inventory_preview(config):
    if not config.enabled or not config.inventory or not config.key():
        raise ValueError('В разделе «Подключения → Источники → Shodan» включите подключение, сохраните ключ и добавьте свои IP')
    return {
        'operation': 'shodan_check',
        'api_url': SHODAN_API,
        'input': {'inventory': config.inventory},
        'notice': 'В Shodan будут запрошены сохранённые наблюдения по этим IP. Ожидаемые порты сравниваются в aiagent.',
    }


def check_inventory(config):
    inventory_preview(config)
    assets = []
    try:
        for address, expected in config.inventory.items():
            data = host_summary(config.key(), address)
            if data is None:
                assets.append({'ip': address, 'status': 'not_indexed'})
                continue
            ports, expected_ports = set(data['ports']), set(expected)
            assets.append({
                'ip': address,
                'status': 'observed',
                'last_update': observation_time(data.get('last_update')),
                'unexpected_ports': sorted(ports - expected_ports),
                'expected_observed': sorted(ports & expected_ports),
                'expected_not_observed': sorted(expected_ports - ports),
            })
    except (HTTPException, OSError):
        raise ValueError('Не удалось получить данные Shodan. Повторите запрос позже.') from None
    return {
        'source': 'Shodan',
        'assets': assets,
        'scope': 'Снимок известных Shodan номеров портов. Отсутствие наблюдения не подтверждает закрытие порта.',
    }


def host_summary(key, address):
    query = urlencode({'key': key, 'minify': 'true'})
    # The credential is in the query string, so use a client that does not log request URLs.
    with closing(HTTPSConnection(SHODAN_HOST, timeout=8)) as client:
        client.request('GET', f'/shodan/host/{address}?{query}', headers={'Accept': 'application/json'})
        with client.getresponse() as response:
            if response.status == 404:
                return None
            if response.status in (401, 403):
                raise ValueError('Shodan отклонил запрос. Проверьте API-ключ и права доступа.')
            if response.status == 429:
                raise ValueError('Shodan ограничил частоту запросов. Повторите проверку позже.')
            if response.status != 200:
                raise ValueError('Shodan не вернул снимок инвентаря. Повторите проверку позже.')
            body = response.read(MAX_RESPONSE + 1)
    if len(body) > MAX_RESPONSE:
        raise ValueError('Ответ Shodan превышает допустимый размер')
    try:
        data = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError('Shodan вернул неожиданный формат ответа') from None
    ports = data.get('ports') if isinstance(data, dict) else None
    if not isinstance(ports, list) or any(type(port) is not int or not 1 <= port <= 65535 for port in ports):
        raise ValueError('Shodan вернул неожиданный список портов')
    return data


def observation_time(value):
    if isinstance(value, str) and len(value) <= 40:
        try:
            return datetime.fromisoformat(value).isoformat()
        except ValueError:
            pass
    return None
