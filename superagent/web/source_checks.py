"""Read-only checks for the configured sources in the current workspace."""

from datetime import datetime, timedelta, timezone
from superagent.integrations.cloud_sources import SOURCES


PROBES = {
    'search': ('web_search', {'query': 'Python', 'limit': 1}, 'results'),
    'garant': ('garant_search', {'query': 'Гражданский кодекс Российской Федерации', 'limit': 1}, 'results'),
    'jira': ('jira_search', {'jql': 'updated >= -30d ORDER BY updated DESC', 'cursor': '', 'limit': 1}, 'issues'),
    'confluence': ('confluence_search', {'cql': 'type = page', 'offset': 0, 'limit': 1}, 'pages'),
    'redmine': ('redmine_issues', {'filters': {}, 'offset': 0, 'limit': 1}, 'issues'),
    'bitrix24': ('bitrix24_tasks', {'group_id': 0, 'start': 0, 'limit': 1}, 'tasks'),
}


def source_probe(name, config):
    kind = SOURCES[name][1] if name in SOURCES else name
    if kind == 'imap':
        return name + '_read', {'folder': config.folders[0], 'query': 'ALL', 'limit': 1}, 'messages'
    if name == 'rss':
        if not config.feeds:
            raise ValueError('Добавьте RSS-ленту')
        return 'rss_read', {'feed': config.feeds[0].name, 'limit': 1}, 'entries'
    if kind == 'caldav':
        now = datetime.now(timezone.utc)
        return name + '_read', {'start': now.isoformat(), 'end': (now + timedelta(days=7)).isoformat(),
                               'calendar': '', 'limit': 1}, 'events'
    if kind == 'google_calendar':
        return 'google_calendar_calendars', {'limit': 1}, 'calendars'
    if kind == 'google_drive':
        return 'google_drive_list', {'query': '', 'limit': 1}, 'files'
    if kind == 'webdav':
        return name + '_list', {'path': '', 'limit': 1}, 'files'
    if name == 'one_c':
        if not config.entities:
            raise ValueError('Добавьте разрешённую коллекцию OData')
        return 'one_c_read', {'entity': config.entities[0], 'filter': '', 'select': '', 'limit': 1}, 'records'
    if name not in PROBES:
        raise ValueError('Это подключение проверяется через агента')
    return PROBES[name]
