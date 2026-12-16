"""Apply a batch of immutable DOCX preview selections as real Word revisions."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import accumulate

from docx.oxml.ns import qn

from .word_redline import (
    HYPERLINK, INLINE_REVISIONS, PARAGRAPH, PROPERTIES, apply_edit, editable_run,
    plain_run, revision_context, targets, text_nodes, transparent_marker, word_changes,
)

MAX_PARAGRAPH = 20_000
_FIELD = qn('w:fldChar')
_PENDING = INLINE_REVISIONS | {qn('w:rPrChange'), qn('w:pPrChange')}


def read_only(document):
    setting = document.settings.element.find(qn('w:documentProtection'))
    return setting is not None and setting.get(qn('w:enforcement'), '0') not in ('0', 'false', 'off')


def editor_paths(document, paths=None):
    """Map only plain text, including hyperlinks and comment anchors, to exact addresses.

    The legacy table path identifies a *cell*. Number the paragraphs within a cell
    before excluding unsupported ones. Merged cells can be enumerated more than once.
    """
    if read_only(document):
        return {}
    if paths is None:
        paths = {node: path for path, node in targets(document)}
    counts = Counter()
    result = {}
    field_depth = 0
    for node in document.element.body.iter(PARAGRAPH, _FIELD):
        if node.tag == _FIELD:
            # A complex field (e.g. a table of contents) may span paragraphs.
            kind = node.get(qn('w:fldCharType'))
            if kind == 'begin':
                field_depth += 1
            elif kind == 'end' and field_depth:
                field_depth -= 1
            continue
        path = paths.get(node)
        if not path:
            continue
        counts[path] += 1
        if (field_depth or any(child.tag in _PENDING for child in node.iter())
                or not all(item.tag == PROPERTIES or plain_run(item) or transparent_marker(item)
                           for item in text_nodes(node))):
            continue
        if 0 < len(node.text) <= MAX_PARAGRAPH:
            result[node] = path if counts[path] == 1 else f'{path}/paragraph/{counts[path]}'
    return result


def _patches(source, edits):
    """Validate all selections against a single original, never against prior edits."""
    cursor = 0
    output = []
    patches = []
    for edit in sorted(edits, key=lambda e: e.start):
        if edit.start < cursor:
            raise ValueError('Выделенные участки пересекаются. Объедините правки в одном абзаце.')
        if not source.startswith(edit.old, edit.start):
            raise ValueError('Текст не совпадает с исходным абзацем. Обновите просмотр документа.')
        if edit.old == edit.new:
            raise ValueError('Новый текст совпадает с исходным. Уберите неизменённую правку.')
        output.extend((source[cursor:edit.start], edit.new))
        cursor = edit.start + len(edit.old)
        for start, end, replacement in word_changes(edit.old, edit.new):
            patches.append((edit.start + start, edit.start + end, replacement, start == 0, end == len(edit.old)))
    output.append(source[cursor:])
    after = ''.join(output)
    if after == source:
        raise ValueError('Правки не изменяют текст абзаца.')
    if len(after) > MAX_PARAGRAPH:
        raise ValueError('Сократите абзац до 20 000 символов.')
    return patches, after


def _apply(paragraph, patches, ids, stamp):
    runs = [node for node in text_nodes(paragraph) if editable_run(node)]
    ends = list(accumulate(len(run.text) for run in runs))
    for begin, end, text, at_start, at_end in reversed(patches):
        # Work from the end. Only a retained prefix of the first affected run
        # can belong to another, earlier change. All original offsets stay valid.
        first = bisect_right(ends, begin)
        last = bisect_left(ends, end)
        if begin == end:
            # At either edge inherit the selected run. Inside a longer selection,
            # don't extend a hyperlink over added punctuation or a new sentence.
            if at_start or (not at_end and runs[last].getparent().tag == HYPERLINK):
                last = first
            else:
                first = last
        offset = ends[first - 1] if first else 0
        affected = runs[first:last + 1]
        if text and any(run.getparent() is not affected[0].getparent() for run in affected):
            raise ValueError('Правка объединяет ссылку и другой текст. Измените подпись ссылки отдельно.')
        apply_edit(affected, begin - offset, end - offset, text, ids, stamp)
        if begin > offset:
            runs[first] = affected[0]


def edit_paragraphs(document, edits):
    """Yield the before and after text for an independent preview round-trip check."""
    locations = {path: node for node, path in editor_paths(document).items()}
    grouped = defaultdict(list)
    for edit in edits:
        if edit.path not in locations:
            raise ValueError('Абзац недоступен для редактирования. Выберите текст без полей и исправлений.')
        grouped[edit.path].append(edit)
    ids, stamp = revision_context(document)
    for path, group in grouped.items():
        paragraph = locations[path]
        before = paragraph.text
        patches, after = _patches(before, group)
        _apply(paragraph, patches, ids, stamp)
        yield paragraph, before, after
