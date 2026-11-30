"""Public dependency advisories and offline comparison of an exposure inventory."""

import ipaddress
import json
import re

import httpx


OSV_QUERY_URL = 'https://api.osv.dev/v1/query'
ECOSYSTEMS = {'PyPI', 'npm', 'Maven', 'Go', 'RubyGems', 'crates.io', 'NuGet', 'Packagist'}
MAX_ADVISORY_RESULTS = 25


def lookup_advisories(data):
    if set(data) != {'ecosystem', 'package', 'version'}:
        raise ValueError('Укажите ecosystem, package и version')
    ecosystem, name, version = (data[key] for key in ('ecosystem', 'package', 'version'))
    if not isinstance(ecosystem, str) or ecosystem not in ECOSYSTEMS:
        raise ValueError('Выберите поддерживаемую экосистему пакета')
    if not isinstance(name, str) or not re.fullmatch(r'@?[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}', name) or '://' in name:
        raise ValueError('Укажите имя пакета из экосистемы')
    if not isinstance(version, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+!~-]{0,127}', version):
        raise ValueError('Укажите установленную версию пакета')

    query = {'package': {'ecosystem': ecosystem, 'name': name}, 'version': version}
    body = bytearray()
    try:
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
            with client.stream('POST', OSV_QUERY_URL, json=query) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    if len(chunk) > 4_000_000 - len(body):
                        raise ValueError('Ответ OSV превышает допустимый размер')
                    body.extend(chunk)
    except httpx.HTTPError:
        raise ValueError('Не удалось получить бюллетени из OSV. Повторите запрос позже.') from None
    try:
        page = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError('OSV вернул неожиданный формат ответа') from None

    if not isinstance(page, dict) or not isinstance(page.get('vulns', []), list) or 'error' in page:
        raise ValueError('OSV вернул неожиданный формат ответа')
    advisories = []
    seen = set()
    for record in page.get('vulns', []):
        if not isinstance(record, dict):
            raise ValueError('OSV вернул неожиданный формат бюллетеня')
        advisory_id = record.get('id')
        if not isinstance(advisory_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', advisory_id):
            raise ValueError('OSV вернул неожиданный идентификатор бюллетеня')
        if record.get('withdrawn') or advisory_id in seen:
            continue
        seen.add(advisory_id)
        summary = record.get('summary')
        advisories.append({
            'id': advisory_id,
            'summary': ' '.join(summary[:250].split()) if isinstance(summary, str) else '',
            'url': 'https://osv.dev/vulnerability/' + advisory_id,
        })

    return {
        **data,
        'source': 'OSV',
        'advisories': advisories[:MAX_ADVISORY_RESULTS],
        'incomplete': bool(page.get('next_page_token')) or len(advisories) > MAX_ADVISORY_RESULTS,
        'scope': 'Бюллетени OSV для указанной версии пакета. Проверьте применимость к вашему проекту и рекомендованное обновление.',
    }


def inventory_ip(value):
    if not isinstance(value, str) or len(value) > 45 or '%' in value:
        raise ValueError('В инвентаре и выгрузке указывайте отдельные IPv4 или IPv6 адреса')
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        raise ValueError('В инвентаре и выгрузке указывайте отдельные IPv4 или IPv6 адреса') from None


def compare_exposure(data):
    if set(data) != {'inventory', 'observations'}:
        raise ValueError('Укажите inventory и observations')
    inventory, observations = data['inventory'], data['observations']
    if not isinstance(inventory, dict) or not 1 <= len(inventory) <= 100:
        raise ValueError('Инвентарь должен содержать от 1 до 100 собственных IP-адресов')
    if not isinstance(observations, list) or len(observations) > 5000:
        raise ValueError('Передайте до 5000 наблюдений из выгрузки')

    expected = {}
    for raw_ip, services in inventory.items():
        address = inventory_ip(raw_ip)
        if address in expected:
            raise ValueError('IP-адрес повторяется в инвентаре')
        if not isinstance(services, list) or len(services) > 100:
            raise ValueError('Для каждого адреса укажите до 100 записей в формате tcp/443 или udp/53')
        allowed = set()
        for service in services:
            match = re.fullmatch(r'(tcp|udp)/([1-9][0-9]{0,4})', service) if isinstance(service, str) else None
            if not match or int(match[2]) > 65535:
                raise ValueError('Используйте tcp/443 или udp/53 с номером порта от 1 до 65535')
            allowed.add((match[1], int(match[2])))
        expected[address] = allowed

    observed = {address: set() for address in expected}
    outside_inventory = 0
    for row in observations:
        if not isinstance(row, dict) or set(row) != {'ip_str', 'port', 'transport'}:
            raise ValueError('Для каждого наблюдения передайте только ip_str, port и transport')
        address = inventory_ip(row['ip_str'])
        port, transport = row['port'], row['transport']
        if type(port) is not int or not 1 <= port <= 65535 or transport not in ('tcp', 'udp'):
            raise ValueError('В наблюдении укажите порт 1–65535 и транспорт tcp или udp')
        if address in observed:
            observed[address].add((transport, port))
        else:
            outside_inventory += 1

    def service_names(services):
        return [f'{transport}/{port}' for transport, port in sorted(services)]

    return {
        'source': 'Предоставленная выгрузка',
        'assets': [{
            'ip': address,
            'expected_observed': service_names(allowed & observed[address]),
            'unexpected_observed': service_names(observed[address] - allowed),
            'expected_not_observed': service_names(allowed - observed[address]),
        } for address, allowed in expected.items()],
        'outside_inventory_ignored': outside_inventory,
        'scope': 'Сравнение предоставленной выгрузки с инвентарём. Отсутствие наблюдения в выгрузке не подтверждает закрытие порта.',
    }


def run_osint(mode, data):
    if mode == 'advisories':
        return lookup_advisories(data)
    if mode == 'exposure':
        return compare_exposure(data)
    raise ValueError('mode: advisories или exposure')
