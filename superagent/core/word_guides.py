"""One-turn choice of a built-in Word guide. Does not grant tool permissions."""
import json
from dataclasses import dataclass

from superagent.gateway.chat_guides import STARTERS
from superagent.integrations.word_intent import requested_layout


WORD_GUIDES = {'resume': 'starter:word-resume', 'report': 'starter:word-report', 'standard': 'starter:word-business'}
_ATTACHMENT_MARKER = '\n\nПрикреплённые файлы (для чтения используй office_read):\n'


@dataclass(frozen=True)
class WordPlan:
    layout: str | None = None
    automatic: bool = False

    @property
    def guide(self):
        return WORD_GUIDES.get(self.layout)

    def metadata(self):
        if not self.layout:
            return {}
        info = {'word_layout': self.layout}
        if self.automatic:
            info['word_guide_title'] = STARTERS[self.guide].title
        return info

    def instructions(self):
        if not self.automatic:
            return ''
        return (f'\n\nАвтоматически подобран навык {self.guide} только для текущего задания. '
                'Он определяет оформление, не даёт разрешений на действия.\n'
                + STARTERS[self.guide].instructions)

    def markdown_instructions(self):
        if self.layout == 'resume':
            return ('\nПриложение само даст скачать итоговое резюме в Word. Дай только текст резюме в Markdown. '
                    'В первой строке # и имя, далее должность и контакты, ## для разделов, ### для организаций, '
                    'должности и периоды работы отдельными строками, компетенции и образование списками.')
        if self.layout == 'standard':
            return ('\nПриложение само даст скачать итоговый документ Word. Дай готовый текст документа в Markdown '
                    'без вступлений и советов. Раздели реквизиты, основной текст и подпись.')
        if not self.layout:
            return ('\nПриложение даст скачать ответ в Word. Ответь по заданию в Markdown. '
                    'Для нового документа подбери структуру по назначению после чтения материалов. '
                    'Обозначь название через # и разделы через ##, если они уместны.')
        return ('\nДля этого запроса приложение даст скачать итоговый ответ отдельным отчётом Word. '
                'Пиши самодостаточный отчёт в Markdown с заголовками, выводами и источниками по задаче.')


def choose_word_plan(text, selected, history, attachments, word_report):
    # A manual Word choice is already in the validated snapshot. Do not inject it twice.
    for name in selected:
        for layout, key in WORD_GUIDES.items():
            if name == key:
                return WordPlan(layout)
    if len(selected) >= 3:
        return WordPlan()
    task, sep, suffix = text.rpartition(_ATTACHMENT_MARKER)
    filenames = []
    if sep and attachments:
        try:
            files = json.loads(suffix)
            if isinstance(files, list):
                filenames = [f['name'] for f in files if isinstance(f, dict) and isinstance(f.get('name'), str)
                             and isinstance(f.get('file_id'), str) and f['file_id'] in attachments]
        except ValueError:
            pass
    layout = requested_layout(task if filenames else text, word_report=word_report, filenames=filenames, history=history)
    return WordPlan(layout, automatic=bool(layout))
