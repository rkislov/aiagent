"""Reversible Word revisions in text runs of the original document."""

import io
from copy import deepcopy
from datetime import datetime, timezone
from itertools import count, groupby
from os.path import commonprefix

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from .office import bounded, fields, text


AUTHOR = 'aiagent'
TEXT_RUN_CHILDREN = {qn('w:rPr'), qn('w:t')}


def editable_run(element):
    return element.tag == qn('w:r') and bool(element.text) and all(child.tag in TEXT_RUN_CHILDREN for child in element)


def targets(document):
    for index, paragraph in enumerate(document.paragraphs, 1):
        yield f'paragraph/{index}', paragraph._p
    for table_index, table in enumerate(document.tables, 1):
        for row_index, row in enumerate(table.rows, 1):
            for col_index, cell in enumerate(row.cells, 1):
                for paragraph in cell.paragraphs:
                    yield f'table/{table_index}/{row_index}/{col_index}', paragraph._p


def find_text(paragraphs, old):
    found = None
    for paragraph in paragraphs:
        for editable, group in groupby(paragraph, editable_run):
            if not editable:
                continue
            runs = list(group)
            value = ''.join(run.text for run in runs)
            start = value.find(old)
            if start < 0:
                continue
            if found is not None or value.find(old, start + 1) != -1:
                raise ValueError(f'Текст встречается несколько раз. Уточните path или добавьте контекст: {old[:80]}')
            found = runs, start
    if found is None:
        raise ValueError(f'Фрагмент не найден в обычном тексте абзаца: {old[:80]}')
    return found


def fragment(run, content, deleted=False):
    result = deepcopy(run)
    result.text = content
    if deleted:
        for node in result.findall(qn('w:t')):
            node.tag = qn('w:delText')
    return result


def revision(tag, ids, stamp):
    element = OxmlElement(tag)
    element.set(qn('w:id'), str(next(ids)))
    element.set(qn('w:author'), AUTHOR)
    element.set(qn('w:date'), stamp)
    return element


def apply_edit(runs, begin, end, new, ids, stamp):
    affected = []
    offset = 0
    for run in runs:
        right = offset + len(run.text)
        if begin == end and offset <= begin <= right:
            affected.append((run, begin - offset, begin - offset))
            break
        if begin < right and end > offset:
            affected.append((run, max(0, begin - offset), min(end, right) - offset))
        offset = right

    first, start, _ = affected[0]
    last, _, stop = affected[-1]
    prefix, suffix = first.text[:start], last.text[stop:]
    revisions = []
    if begin != end:
        deletion = revision('w:del', ids, stamp)
        for run, left, right in affected:
            deletion.append(fragment(run, run.text[left:right], deleted=True))
        revisions.append(deletion)
    if new:
        insertion = revision('w:ins', ids, stamp)
        insertion.append(fragment(first, new))
        revisions.append(insertion)
    if prefix:
        first.addprevious(fragment(first, prefix))
    for element in revisions:
        first.addprevious(element)
    if suffix:
        first.addprevious(fragment(last, suffix))
    parent = first.getparent()
    for run, _, _ in affected:
        parent.remove(run)
    return revisions


def add_comment(document, revisions, reason):
    comment = document.comments.add_comment(reason, author=AUTHOR, initials='AI')
    comment_id = str(comment.comment_id)
    start = OxmlElement('w:commentRangeStart')
    start.set(qn('w:id'), comment_id)
    revisions[0].addprevious(start)
    end = OxmlElement('w:commentRangeEnd')
    end.set(qn('w:id'), comment_id)
    revisions[-1].addnext(end)
    reference_run = OxmlElement('w:r')
    reference = OxmlElement('w:commentReference')
    reference.set(qn('w:id'), comment_id)
    reference_run.append(reference)
    end.addnext(reference_run)


def enable_tracking(document):
    settings = document.settings.element
    element = settings.find(qn('w:trackRevisions'))
    if element is None:
        element = OxmlElement('w:trackRevisions')
        settings.insert_element_before(element, 'w:doNotTrackMoves', 'w:doNotTrackFormatting',
            'w:documentProtection', 'w:defaultTabStop', 'w:compat', 'w:rsids', 'm:mathPr', 'w:themeFontLang')
    element.set(qn('w:val'), 'true')


def redline(stream, edits):
    bounded(edits)
    if not isinstance(edits, list) or not 1 <= len(edits) <= 100:
        raise ValueError('Укажите от 1 до 100 правок')
    document = Document(stream)
    paragraphs = list(targets(document))
    numbers = (
        int(value)
        for part in document.part.package.parts
        if getattr(part, 'element', None) is not None
        for element in part.element.iter()
        if (value := element.get(qn('w:id'))) and value.isascii() and value.isdecimal() and len(value) <= 10
    )
    ids = count(max(numbers, default=0) + 1)
    stamp = datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    for edit in edits:
        fields(edit, {'old', 'new', 'path', 'comment'})
        old, new = text(edit.get('old', '')), text(edit.get('new', ''))
        reason = text(edit.get('comment', ''))
        path = edit.get('path', '')
        if not old or old == new or not isinstance(path, str):
            raise ValueError('Укажите уникальный исходный фрагмент old и новое значение new')
        matches = dict.fromkeys(paragraph for location, paragraph in paragraphs if not path or location == path)
        runs, start = find_text(matches, old)
        prefix = len(commonprefix([old, new]))
        suffix = len(commonprefix([old[prefix:][::-1], new[prefix:][::-1]]))
        revisions = apply_edit(runs, start + prefix, start + len(old) - suffix,
                               new[prefix:len(new) - suffix], ids, stamp)
        if reason:
            add_comment(document, revisions, reason)
    enable_tracking(document)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
