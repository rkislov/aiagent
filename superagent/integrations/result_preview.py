"""Chat previews and reversible edits to an independent Word copy."""
import base64
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from docx import Document
from docx.oxml.ns import qn

from .document_import import MAX_PDF_PAGES, _run, _stage_input
from .word_editor import edit_paragraphs, editor_paths, read_only
from .word_redline import find_text, redline, save_redline, targets

_slots = BoundedSemaphore(2)
_CHANGE = {qn('w:' + k): v for k, v in (
    ('ins', 'ins'), ('moveTo', 'ins'), ('del', 'del'), ('moveFrom', 'del'))}
_TEXT = {qn('w:t'), qn('w:delText')}
_SPACE = {qn('w:tab'): '\t', qn('w:br'): '\n', qn('w:cr'): '\n'}
_RUN = qn('w:r')


def _runs(paragraph):
    for node in paragraph.iterdescendants():
        # A w:tab in pPr/tabs defines a tab stop. Only actual run content
        # contributes to the text and the editor's Unicode offsets.
        if (node.tag not in _TEXT and node.tag not in _SPACE) or node.getparent().tag != _RUN:
            continue
        kind = 'text'
        for parent in node.iterancestors():
            if parent.tag == qn('w:p'):
                break
            if parent.tag in _CHANGE:
                kind = _CHANGE[parent.tag]
        if parent is paragraph:
            yield kind, _SPACE.get(node.tag, node.text or '')


def _word(stream):
    doc = Document(stream)
    paths = {node: path for path, node in targets(doc)}
    editable = editor_paths(doc, paths)
    rows = []
    size = 0
    pieces = 0
    for paragraph in doc.element.body.iter(qn('w:p')):
        segments = []
        for kind, value in _runs(paragraph):
            if not value:
                continue
            size += len(value)
            pieces += 1
            if size > 1_000_000 or pieces > 100_000 or len(rows) >= 20_000:
                raise ValueError('Документ слишком велик для просмотра. Скачайте Word.')
            if not segments or segments[-1][0] != kind:
                segments.append((kind, []))
            segments[-1][1].append(value)
        if segments:
            rows.append({'path': paths.get(paragraph, ''),
                         'editorPath': editable.get(paragraph, ''),
                         'heading': (paragraph.style or '').lower().startswith(('heading', 'title')),
                         'runs': [[kind, ''.join(parts)] for kind, parts in segments]})
    if not rows:
        raise ValueError('В основном тексте Word нет доступных для просмотра абзацев.')
    return {'rows': rows}


def _pdf(stream, page):
    with TemporaryDirectory(prefix='aiagent-page-') as tmp:
        work = Path(tmp).resolve()
        source = _stage_input(stream, 'pdf', work)
        info = _run('pdfinfo', [str(source)], work, 15)
        match = re.search(r'^Pages:\s+([0-9]+)', info, re.MULTILINE)
        if not match or not 1 <= page <= int(match[1]) <= MAX_PDF_PAGES:
            raise ValueError(f'Проверьте номер страницы. Доступны PDF до {MAX_PDF_PAGES} страниц.')
        bounds = ['-f', str(page), '-l', str(page)]
        _run('pdftoppm', [*bounds, '-singlefile', '-scale-to', '1440', '-jpeg',
                           str(source), str(work / 'page')], work, 20)
        image = work / 'page.jpg'
        if not image.is_file() or image.stat().st_size > 5_000_000:
            raise ValueError('Не удалось показать страницу.')
        text = _run('pdftotext', [*bounds, '-layout', '-enc', 'UTF-8', str(source), '-'], work, 15)
        return {'pages': int(match[1]), 'text': text.strip(),
                'jpeg': base64.b64encode(image.read_bytes()).decode('ascii')}


def preview(store, file_id, page):
    with _slots, store.open(file_id) as (info, stream):
        if info['extension'] == 'pdf':
            return _pdf(stream, page)
        if info['extension'] == 'docx' and page == 1:
            return _word(stream)
        from .document_sources import location_label
        from .image_files import IMAGE_MIME
        if info['extension'] == 'docx' or info['extension'] in IMAGE_MIME:
            raise ValueError('Страница недоступна.')
        entries = store.extract(info, stream)
        pages = max(1, (len(entries) + 99) // 100)
        if page > pages:
            raise ValueError('Страница недоступна.')
        lines = [location_label(info['extension'], entry) + ' · ' + str(entry['value'])
                 for entry in entries[(page-1)*100:page*100] if entry['value'] is not None]
        return {'pages': pages, 'text': '\n'.join(lines)}


def revise_copy(store, file_id, path, old, new):
    # Require an exact, unique quote. Never use approximate anchor repair here.
    with _slots, store.open(file_id) as (info, stream):
        if info['extension'] != 'docx' or not old.strip() or old == new:
            raise ValueError('Выберите текст Word и измените его.')
        document = Document(stream)
        if read_only(document):
            raise ValueError('Документ защищён от изменений.')
        paragraphs = list(dict.fromkeys(node for key, node in targets(document) if key == path))
        if not paragraphs or any(any(node.tag in _CHANGE for node in p.iter()) for p in paragraphs):
            raise ValueError('Выберите абзац без предыдущих исправлений.')
        find_text(paragraphs, old)
        stream.seek(0)
        return redline(stream, [{'path': path, 'old': old, 'new': new}])


def revise_selections(store, file_id, edits):
    with _slots, store.open(file_id) as (info, stream):
        if info['extension'] != 'docx':
            raise ValueError('Откройте документ DOCX для редактирования.')
        if sum(len(edit.old) + len(edit.new) for edit in edits) > 500_000:
            raise ValueError('Сохраните правки по частям. За один раз можно передать до 500 000 символов.')
        document = Document(stream)
        for paragraph, before, after in edit_paragraphs(document, edits):
            # Compare exactly what the preview shows in both review modes.
            runs = list(_runs(paragraph))
            if (''.join(value for kind, value in runs if kind != 'ins') != before
                    or ''.join(value for kind, value in runs if kind != 'del') != after):
                raise ValueError('Не удалось точно сохранить исправления. Разделите правку на части.')
        return save_redline(document)
