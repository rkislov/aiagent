"""Text preview for messenger confirmations."""


TITLES = {
    'exchange_access': 'использовать выбранные действия Exchange до конца задания',
    'git_repository': 'прочитать публичный репозиторий Git',
    'smart_folder_read': 'прочитать документы умной папки',
    'imap_read': 'прочитать письма из вашей почты', 'caldav_read': 'прочитать события календаря',
    'gmail_read': 'прочитать письма из Gmail', 'yandex_mail_read': 'прочитать письма из Яндекс Почты',
    'mailru_mail_read': 'прочитать письма из Mail.ru',
    'rss_read': 'прочитать публикации RSS', 'web_read': 'открыть веб-страницу', 'web_search': 'выполнить поиск в интернете',
    'office_read': 'прочитать документ', 'office_edit': 'сохранить отредактированную копию',
    'office_create': 'создать документ', 'office_compare': 'сравнить документы', 'image_generate': 'сгенерировать изображение',
    'presentation_create': 'собрать презентацию', 'garant_search': 'выполнить поиск в ГАРАНТе',
    'garant_info': 'проверить реквизиты документа в ГАРАНТе', 'garant_excerpt': 'прочитать фрагмент документа в ГАРАНТе',
    'knowledge_search': 'выполнить поиск по базе знаний', 'knowledge_index': 'добавить документ в базу знаний',
    'knowledge_forget': 'удалить документ из индекса', 'dialog_search': 'выполнить поиск по диалогам',
}
for source in ('exchange_online', 'exchange_server'):
    TITLES.update({
        f'{source}_inbox': 'прочитать входящие письма Exchange',
        f'{source}_message': 'прочитать письмо Exchange',
        f'{source}_calendars': 'посмотреть список календарей Exchange',
        f'{source}_calendar': 'прочитать события календаря Exchange',
        f'{source}_contacts': 'прочитать личные контакты Exchange',
        f'{source}_create_draft': 'сохранить черновик письма в Exchange без отправки',
        f'{source}_create_event': 'добавить событие в календарь Exchange без приглашений',
    })
LABELS = {'folder': 'Папка', 'query': 'Запрос', 'limit': 'Максимум записей', 'name': 'Название', 'file_id': 'Файл',
          'subject': 'Тема', 'body': 'Текст', 'calendar': 'Календарь', 'to': 'Кому', 'cc': 'Копия',
          'service': 'Подключение', 'server': 'Сервер', 'location': 'Место', 'unread': 'Только непрочитанные',
          'message_id': 'Письмо', 'offset': 'Пропустить записей',
          'batch_size': 'Писем за один шаг', 'account': 'Почтовый ящик',
          'start': 'Начало периода', 'end': 'Конец периода', 'notice': 'Что произойдёт', 'input': 'Параметры запроса',
          'url': 'Адрес', 'model': 'Модель', 'provider': 'Провайдер', 'prompt': 'Описание', 'size': 'Размер',
          'action': 'Действие', 'ref': 'Версия', 'path': 'Путь', 'page': 'Страница',
          'slide_count': 'Слайдов', 'image_count': 'Иллюстраций', 'illustrations': 'Описания для провайдера',
          'slide': 'Слайд', 'topic': 'Документ ГАРАНТа', 'api_url': 'Адрес API'}


def _preview_lines(value, depth=0):
    prefix = '  ' * depth
    if isinstance(value, dict):
        for key, item in value.items():
            label = LABELS.get(key, str(key).replace('_', ' '))
            if isinstance(item, (list, dict)):
                yield prefix + label
                yield from _preview_lines(item, depth + 1)
            else:
                for line in str(item).splitlines() or ['—']:
                    yield prefix + label + ' · ' + line
    elif isinstance(value, list):
        for item in value:
            yield from _preview_lines(item, depth)
    else:
        yield prefix + str(value)


def approval_message(event):
    skill = event['skill']
    action = TITLES.get(skill, 'выполнить действие «' + skill.replace('_', ' ') + '»')
    preview = event.get('preview') or event.get('input') or {}
    if skill in {'imap_read', 'gmail_read', 'yandex_mail_read', 'mailru_mail_read'} and preview.get('query') == 'ALL':
        preview = {**preview, 'query': 'Последние письма'}
    details = '\n'.join(_preview_lines(preview)).replace('`', 'ˋ')
    if len(details) > 4000:
        details = details[:4000] + '\n… Полное описание доступно в веб-интерфейсе.'
    return f'Разрешить агенту {action}?' + ('\n\n```\n' + details + '\n```' if details else '')
