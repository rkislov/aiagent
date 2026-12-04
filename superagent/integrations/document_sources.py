"""Private source locations drawn from successful Office reads."""

import json
import re

from .document_import import CONVERT_FORMATS


MARKER = re.compile(r'\[\[D([1-9][0-9]{0,5})\]\]')
SOURCE_URL = re.compile(r'/\?source=[a-f0-9]{32}&fragment=[1-9][0-9]{0,4}')


def location_label(extension, entry):
    path = entry['path']
    parts = path.split('/')
    kind, *indices = parts
    if extension == 'pdf':
        return f'страница {indices[0]}'
    if extension == 'txt':
        return f'строка {indices[0]}'
    if extension in {'csv', 'tsv'}:
        return f'строка {indices[0]}, столбец {indices[1]}'
    extension = CONVERT_FORMATS.get(extension, extension)
    if extension == 'docx':
        if kind == 'paragraph':
            return f'абзац {indices[0]}'
        if kind == 'table':
            table, row, column = indices
            return f'таблица {table}, строка {row}, ячейка {column}'
        section, paragraph = indices
        label = 'верхний колонтитул' if kind == 'header' else 'нижний колонтитул'
        return f'{label}, раздел {section}, абзац {paragraph}'
    if extension == 'xlsx':
        if entry.get('kind') == 'sheet':
            return f'лист «{indices[0]}»'
        name, _, address = path.rpartition('/')
        return f'лист «{name}», ячейка {address}'
    slide, *position = indices
    title = f'слайд {slide}'
    if position == ['notes']:
        return title + ', заметки'
    if position and position[0] == 'text':
        return f'{title}, текстовый блок {position[1]}'
    if position and position[0] == 'table':
        _, table, row, column = position
        return f'{title}, объект {table}, строка {row}, ячейка {column}'
    return title


class DocumentCitations:
    def __init__(self, history):
        self.locations = {}
        self.by_id = {}
        for item in history:
            if item.get('role') == 'tool' and item.get('name') == 'office_read':
                try:
                    result = json.loads(item['content'])
                except (ValueError, TypeError):
                    continue
                if 'citation_offset' in result:
                    self.add(result, result['citation_offset'])

    def add(self, result, offset):
        file = result['file']
        for index, entry in enumerate(result['entries'], start=offset + 1):
            value = entry['value']
            if value is None or not str(value).strip() or entry.get('kind') == 'sheet':
                continue
            key = (file['id'], index)
            if key not in self.locations:
                number = len(self.by_id) + 1
                self.locations[key] = number
                caption = f"{file['name']}, {location_label(file['extension'], entry)}"
                self.by_id[number] = (caption, f'/?source={file["id"]}&fragment={index}')
            entry['citation'] = f'[[D{self.locations[key]}]]'
        result['citation_offset'] = offset

    def resolve(self, markdown):
        if not self.by_id:
            return markdown

        def link(match):
            reference = self.by_id.get(int(match[1]))
            if reference is None:
                return '[ссылка на фрагмент не подтверждена]'
            caption, url = reference
            label = re.sub(r'([\\`*_\[\]<>|&])', r'\\\1', ' '.join(caption.split()))
            return f'[{label}]({url})'

        return MARKER.sub(link, markdown)
