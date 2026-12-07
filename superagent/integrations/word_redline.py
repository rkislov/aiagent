"""Reversible Word revisions in text runs of the original document."""

import io
import re
from copy import deepcopy
from datetime import datetime, timezone
from difflib import SequenceMatcher
from itertools import count, groupby
from os.path import commonprefix

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from .office import bounded, fields, text


AUTHOR = 'aiagent'
TEXT_RUN_CHILDREN = {qn('w:' + child) for child in ('rPr', 't', 'tab', 'cr', 'lastRenderedPageBreak')}
TRANSPARENT_MARKS = {qn('w:' + child) for child in (
    'bookmarkStart', 'bookmarkEnd', 'proofErr', 'commentRangeStart', 'commentRangeEnd',
)}
COMMENT_REFERENCE = qn('w:commentReference')
COMMENT_RUN_CHILDREN = {qn('w:rPr'), COMMENT_REFERENCE}
HYPERLINK = qn('w:hyperlink')


class FragmentNotFound(ValueError):
    pass


def plain_run(element):
    return element.tag == qn('w:r') and all(
        child.tag in TEXT_RUN_CHILDREN or
        (child.tag == qn('w:br') and not child.attrib) for child in element
    )


def editable_run(element):
    return plain_run(element) and bool(element.text)


def transparent_marker(element):
    if element.tag in TRANSPARENT_MARKS:
        return True
    # Word can put the reference in its own styled run, between two text runs.
    return (element.tag == qn('w:r')
            and element.find(COMMENT_REFERENCE) is not None
            and all(child.tag in COMMENT_RUN_CHILDREN for child in element))


def targets(document):
    for index, paragraph in enumerate(document.paragraphs, 1):
        yield f'paragraph/{index}', paragraph._p
    for table_index, table in enumerate(document.tables, 1):
        for row_index, row in enumerate(table.rows, 1):
            for col_index, cell in enumerate(row.cells, 1):
                for paragraph in cell.paragraphs:
                    yield f'table/{table_index}/{row_index}/{col_index}', paragraph._p


def text_nodes(paragraph):
    for node in paragraph:
        # Expose hyperlinked runs to the text matcher while keeping them in
        # their original container, with its relationship or local anchor.
        if node.tag == HYPERLINK:
            yield from node
        else:
            yield node


def find_text(paragraphs, old):
    found = None
    for paragraph in paragraphs:
        children = (node for node in text_nodes(paragraph) if not transparent_marker(node))
        for editable, group in groupby(children, editable_run):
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
        raise FragmentNotFound(f'Фрагмент не найден в редактируемом тексте абзаца: {old[:80]}')
    return found


def original_paragraph_for_deletion(matches, quote):
    # A full, explicitly located paragraph supplies the deletion target when
    # the quote differs only by one omitted letter in a word.
    if len(matches) != 1 or len(quote) < 80:
        return None
    paragraph = matches[0]
    original = paragraph.text
    if len(original) != len(quote) + 1 or any(node.tag in INLINE_REVISIONS for node in paragraph.iter()):
        return None
    offset = len(commonprefix([original, quote]))
    if (0 < offset < len(quote) and original[offset].isalpha()
            and (original[offset - 1].isalpha() or original[offset + 1].isalpha())
            and original[offset + 1:] == quote[offset:]):
        return original
    return None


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
    for index, run in enumerate(runs):
        right = offset + len(run.text)
        if begin == end and offset <= begin <= right:
            affected.append((index, begin - offset, begin - offset))
            break
        if begin < right and end > offset:
            affected.append((index, max(0, begin - offset), min(end, right) - offset))
        offset = right

    first_index, start, _ = affected[0]
    last_index, _, stop = affected[-1]
    first, last = runs[first_index], runs[last_index]
    prefix, suffix = first.text[:start], last.text[stop:]
    retained = []
    if prefix:
        retained.append(fragment(first, prefix))
        first.addprevious(retained[-1])
    if suffix:
        retained.append(fragment(last, suffix))
        last.addnext(retained[-1])
    revisions = []
    if begin != end:
        previous = None
        for index, left, right in affected:
            run = runs[index]
            if previous is None or previous.getnext() is not run:
                deletion = revision('w:del', ids, stamp)
                run.addprevious(deletion)
                revisions.append(deletion)
            deletion.append(fragment(run, run.text[left:right], deleted=True))
            previous = run
    if new:
        insertion = revision('w:ins', ids, stamp)
        insertion.append(fragment(first, new))
        first.addprevious(insertion)
        revisions.insert(1 if revisions else 0, insertion)
    for run in runs[first_index:last_index + 1]:
        run.getparent().remove(run)
    runs[first_index:last_index + 1] = retained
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


def revision_context(document):
    numbers = (
        int(value)
        for part in document.part.package.parts
        if getattr(part, 'element', None) is not None
        for element in part.element.iter()
        if (value := element.get(qn('w:id'))) and value.isascii() and value.isdecimal() and len(value) <= 10
    )
    return count(max(numbers, default=0) + 1), datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def save_redline(document):
    enable_tracking(document)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def apply_redline_edit(document, edit, all_paragraphs, by_path, ids, stamp):
    fields(edit, {'old', 'new', 'path', 'comment'})
    old, new = text(edit.get('old', '')), text(edit.get('new', ''))
    reason = text(edit.get('comment', ''))
    path = edit.get('path', '')
    if not old or not isinstance(path, str):
        raise ValueError('Укажите уникальный исходный фрагмент old и новое значение new')
    if re.search(r'[\ud800-\udfff\ufffe\uffff]', new + reason):
        raise ValueError('Правка или комментарий содержит недопустимые символы Word')
    if old == new:
        if reason:
            raise ValueError('Комментарий к правке требует изменения текста: old и new совпадают')
        return [], None
    matches = list(by_path.get(path, ())) if path else all_paragraphs
    if path.startswith('table/') and len(matches) > 1 and old == '\n'.join(p.text for p in matches):
        replace_cell(document, matches, new, reason, ids, stamp)
        return [[0, len(old), new]], None
    original = None
    try:
        runs, start = find_text(matches, old)
    except FragmentNotFound:
        original = None if new or not path.startswith('paragraph/') else original_paragraph_for_deletion(matches, old)
        if original is None:
            raise
        runs, start = find_text(matches, original)
        old = original
    changes = list(word_changes(old, new))
    revisions = []
    for begin, end, replacement in reversed(changes):
        revisions[:0] = apply_edit(runs, start + begin, start + end, replacement, ids, stamp)
    if reason:
        add_comment(document, revisions, reason)
    return [list(change) for change in changes], original


def prepare_redline(stream, edits, *, patches=None, corrected_anchors=None, checks=None):
    if not isinstance(edits, list) or not edits:
        raise ValueError('Укажите непустой список правок')
    bounded(edits)
    document = Document(stream)
    paragraphs = list(targets(document))
    all_paragraphs = list(dict.fromkeys(paragraph for _, paragraph in paragraphs))
    by_path = {}
    for location, paragraph in paragraphs:
        by_path.setdefault(location, {})[paragraph] = None
    ids, stamp = revision_context(document)
    applied = 0
    for index, edit in enumerate(edits):
        try:
            patch, original = apply_redline_edit(document, edit, all_paragraphs, by_path, ids, stamp)
        except ValueError as exc:
            if checks is None:
                raise
            checks.append({'number': index + 1, 'status': 'invalid', 'reason': str(exc)})
            continue
        if checks is not None:
            check = {'number': index + 1, 'status': 'ready' if patch else 'unchanged'}
            if original is not None:
                check['matched_old'] = original
            checks.append(check)
            if not patch:
                continue
        if original is not None and corrected_anchors is not None:
            corrected_anchors[str(applied if checks is not None else index)] = original
        if patches is not None:
            patches.append(patch)
        applied += bool(patch)
    if not applied and checks is None:
        raise ValueError('В списке нет изменений текста: во всех правках old и new совпадают')
    return document


def redline(stream, edits, *, patches=None, corrected_anchors=None):
    return save_redline(prepare_redline(stream, edits, patches=patches, corrected_anchors=corrected_anchors))


PARAGRAPH = qn('w:p')
PROPERTIES = qn('w:pPr')
TABLE = qn('w:tbl')
WORD_TOKENS = re.compile(r'\w+|[^\w\s]|\s+')
INLINE_REVISIONS = {qn('w:' + tag) for tag in ('ins', 'del', 'moveFrom', 'moveTo')}


def plain_text(paragraph):
    if any(node.tag != PROPERTIES and not transparent_marker(node) and not plain_run(node) for node in paragraph):
        raise ValueError('Изменённый абзац содержит поле, ссылку, рисунок или специальную разметку. Используйте точечные правки DOCX.')
    return paragraph.text


def mark_paragraph(paragraph, tag, ids, stamp):
    properties = paragraph.get_or_add_pPr()
    if properties.find(qn('w:sectPr')) is not None:
        raise ValueError('Изменена граница раздела Word. Используйте точечные правки DOCX.')
    run_properties = properties.find(qn('w:rPr'))
    if run_properties is None:
        run_properties = OxmlElement('w:rPr')
        properties.insert_element_before(run_properties, 'w:sectPr', 'w:pPrChange')
    run_properties.append(revision(tag, ids, stamp))


def word_changes(old, new):
    before, after = WORD_TOKENS.findall(old), WORD_TOKENS.findall(new)
    offsets = [0]
    for token in before:
        offsets.append(offsets[-1] + len(token))
    for kind, a, b, c, d in SequenceMatcher(None, before, after).get_opcodes():
        if kind == 'equal':
            continue
        start, end = offsets[a], offsets[b]
        replacement = ''.join(after[c:d])
        if kind == 'replace' and b - a == d - c == 1 and before[a].isalpha() and replacement.isalpha():
            original = before[a]
            prefix = len(commonprefix([original, replacement]))
            # A common stem is useful context. Shared letters at the end of
            # unrelated words should not turn a word replacement into a typo.
            if prefix >= 2 and prefix * 2 >= min(len(original), len(replacement)):
                suffix = len(commonprefix([original[prefix:][::-1], replacement[prefix:][::-1]]))
                start += prefix
                end -= suffix
                replacement = replacement[prefix:len(replacement) - suffix]
        yield start, end, replacement


def replace_cell(document, paragraphs, new, reason, ids, stamp):
    cell = paragraphs[0].getparent()
    if (cell.findall(PARAGRAPH) != paragraphs or
            any(node.tag not in {qn('w:tcPr'), PARAGRAPH} for node in cell) or
            any(node.tag in INLINE_REVISIONS for node in cell.iter())):
        raise ValueError('Ячейка содержит вложенные блоки или уже внесённые исправления. Правьте её по одному абзацу.')
    values = new.split('\n')
    revised = []
    for value in values:
        paragraph = OxmlElement('w:p')
        paragraph.append(fragment(OxmlElement('w:r'), value))
        revised.append(paragraph)
    compare_paragraphs(cell, paragraphs, revised, None, ids, stamp)
    if reason:
        paragraphs = cell.findall(PARAGRAPH)
        first, last = paragraphs[0], paragraphs[-1]
        for paragraph in {first, last}:
            if all(node.tag == PROPERTIES for node in paragraph):
                paragraph.append(OxmlElement('w:r'))
        add_comment(document, [next(node for node in first if node.tag != PROPERTIES), last[-1]], reason)


def compare_paragraphs(container, left, right, boundary, ids, stamp):
    before, after = [p.text for p in left], [p.text for p in right]
    operations = SequenceMatcher(None, before, after).get_opcodes()
    # Check every changed paragraph before mutating a cell. A rejected cell
    # replacement must leave the working document intact for subsequent edits.
    for kind, a, b, c, d in operations:
        if kind == 'equal':
            continue
        for paragraph in [*left[a:b], *right[c:d]]:
            plain_text(paragraph)
        for paragraph in left[a + min(b - a, d - c):b]:
            if paragraph.find(f"{PROPERTIES}/{qn('w:sectPr')}") is not None:
                raise ValueError('Изменена граница раздела Word. Используйте точечные правки DOCX.')
    for kind, a, b, c, d in operations:
        if kind == 'equal':
            continue
        paired = min(b - a, d - c)
        for original, revised in zip(left[a:a + paired], right[c:c + paired]):
            old, new = original.text, revised.text
            if old == new:
                continue
            if not old:
                original.append(OxmlElement('w:r'))
            runs = [r for r in original if plain_run(r) and (r.text or not old)]
            for start, end, new_text in reversed(list(word_changes(old, new))):
                apply_edit(runs, start, end, new_text, ids, stamp)
        for paragraph in left[a + paired:b]:
            old = paragraph.text
            mark_paragraph(paragraph, 'w:del', ids, stamp)
            if old:
                apply_edit([r for r in paragraph if editable_run(r)], 0, len(old), '', ids, stamp)
        for revised in right[c + paired:d]:
            value = revised.text
            inserted = OxmlElement('w:p')
            mark_paragraph(inserted, 'w:ins', ids, stamp)
            if value:
                insertion = revision('w:ins', ids, stamp)
                insertion.append(fragment(OxmlElement('w:r'), value))
                inserted.append(insertion)
            anchor = left[b] if b < len(left) else boundary
            if anchor is not None:
                anchor.addprevious(inserted)
            else:
                container.append(inserted)


def compare_blocks(original, revised, ids, stamp):
    def split(block):
        paragraphs, boundaries = [[]], []
        for element in block:
            if element.tag == PARAGRAPH:
                paragraphs[-1].append(element)
            elif element.tag == TABLE:
                boundaries.append(element)
                paragraphs.append([])
            elif element.tag not in {qn('w:tcPr'), qn('w:sectPr')}:
                raise ValueError('В документе есть блоки, которые не поддерживает сравнение Word.')
        return paragraphs, boundaries

    left, tables = split(original)
    right, revised_tables = split(revised)
    structure_error = 'Изменилась структура таблиц. Используйте точечные правки исходного DOCX.'
    if len(tables) != len(revised_tables):
        raise ValueError(structure_error)
    for old_table, new_table in zip(tables, revised_tables):
        rows = old_table.findall(qn('w:tr'))
        new_rows = new_table.findall(qn('w:tr'))
        if len(rows) != len(new_rows):
            raise ValueError(structure_error)
        for old_row, new_row in zip(rows, new_rows):
            cells = old_row.findall(qn('w:tc'))
            new_cells = new_row.findall(qn('w:tc'))
            if len(cells) != len(new_cells):
                raise ValueError(structure_error)
            for old_cell, new_cell in zip(cells, new_cells):
                for tag, default in [('w:gridSpan', '1'), ('w:vMerge', 'continue')]:
                    path = f'{qn("w:tcPr")}/{qn(tag)}'
                    spans = [cell.find(path) for cell in (old_cell, new_cell)]
                    if len({node.get(qn('w:val'), default) if node is not None else None for node in spans}) != 1:
                        raise ValueError(structure_error)
                compare_blocks(old_cell, new_cell, ids, stamp)
    for index, (old, new) in enumerate(zip(left, right)):
        boundary = tables[index] if index < len(tables) else original.find(qn('w:sectPr'))
        compare_paragraphs(original, old, new, boundary, ids, stamp)


def compare_redline(original, revised):
    document, edited = Document(original), Document(revised)
    for body in (document.element.body, edited.element.body):
        if any(node.tag in INLINE_REVISIONS for node in body.iter()):
            raise ValueError('В документе уже есть исправления. Для сравнения нужны две версии без ожидающих правок.')
        paragraphs = list(body.iter(PARAGRAPH))
        lengths = [len(paragraph.text) for paragraph in paragraphs]
        if len(lengths) > 5000 or sum(lengths) > 500000 or max(lengths, default=0) > 20000:
            raise ValueError('Версия DOCX превышает предел сравнения: 5000 абзацев, всего 500000 символов, до 20000 в абзаце.')
    compare_blocks(document.element.body, edited.element.body, *revision_context(document))
    return save_redline(document)
