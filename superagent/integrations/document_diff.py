"""Offline text comparison of two immutable files from the same private store."""
from difflib import SequenceMatcher
from io import BytesIO
from itertools import zip_longest
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore

from .document_import import CONVERT_FORMATS, LINE_MIME, MAX_PDF_PAGES, _run, _stage_input, convert_document
from .document_sources import location_label
from .image_files import IMAGE_MIME
from .office_files import check_package
from .result_preview import _word
from .word_redline import WORD_TOKENS, word_changes

_MAX_CHARS = 500_000
_MAX_BLOCKS = 20_000
_MAX_RUNS = 100_000
_MAX_INLINE_RUNS = 1_000
_MAX_PAIRS = 5_000_000
_slots = BoundedSemaphore(2)


def _pdf_lines(stream, warnings):
    # Extract the text layer in one pass. Rasterizing a document for a text
    # comparison is expensive and an OCR mistake would look like a revision.
    with TemporaryDirectory(prefix='aiagent-diff-') as tmp:
        work = Path(tmp).resolve()
        source = _stage_input(stream, 'pdf', work)
        info = _run('pdfinfo', [str(source)], work, 20)
        pages = re.search(r'^Pages:\s+([0-9]+)', info, re.MULTILINE)
        if not pages or not 1 <= int(pages[1]) <= MAX_PDF_PAGES:
            raise ValueError(f'Для сравнения выберите PDF до {MAX_PDF_PAGES} страниц.')
        text = _run('pdftotext', ['-layout', '-enc', 'UTF-8', str(source), '-'], work, 45)
    parts = text.split('\f')
    if len(parts) != int(pages[1]) + 1 or parts[-1].strip():
        raise ValueError('Не удалось определить границы страниц PDF.')
    if not text.strip():
        raise ValueError('В PDF нет текстового слоя. Для сравнения сначала распознайте скан.')
    warnings.add('В PDF сравниваются строки текстового слоя. Переносы строк могут отличаться.')
    if any(not page.strip() for page in parts[:-1]):
        warnings.add('В PDF есть страницы без текста. Они не вошли в сравнение.')
    for page in parts[:-1]:
        for line in page.splitlines():
            yield line.strip()


def _blocks(store, info, stream, warnings, metadata):
    ext = info['extension']
    if ext in IMAGE_MIME:
        raise ValueError('Для сравнения выберите два текстовых документа, таблицы или презентации.')
    if ext == 'pdf':
        yield from _pdf_lines(stream, warnings)
        return
    if CONVERT_FORMATS.get(ext) == 'docx':
        ext, raw = convert_document(ext, stream)
        check_package(raw, ext)
        stream = BytesIO(raw)
    if ext == 'docx':
        # Preview runs preserve ordering across tables, hyperlinks and tracked changes.
        warnings.add('В Word сравнивается основной текст с учётом исправлений, включая таблицы.')
        for row in _word(stream)['rows']:
            if any(kind != 'text' for kind, _ in row['runs']):
                metadata['tracked'] = True
            yield ''.join(value for kind, value in row['runs'] if kind != 'del')
        return
    for entry in store.extract(info, stream):
        value = entry['value']
        if value is None or entry.get('kind') == 'sheet' or not str(value).strip():
            continue
        if ext in LINE_MIME:
            yield value
        else:
            # Coordinates distinguish e.g. a moved cell from the same value in place.
            yield f'{location_label(ext, entry)} · {value}'


def _read(store, file_id, warnings, metadata):
    result = []
    size = 0
    with store.open(file_id) as (info, stream):
        try:
            for block in _blocks(store, info, stream, warnings, metadata):
                if not block.strip():
                    continue
                size += len(block)
                if size > _MAX_CHARS or len(result) >= _MAX_BLOCKS:
                    raise ValueError('Для сравнения разделите документ на части до 500 000 символов и 20 000 блоков.')
                result.append(block)
        except ValueError:
            raise
        except Exception as exc:
            # Parser errors can include internal paths or fragments of the file.
            raise ValueError('Не удалось прочитать документ. Проверьте его формат и содержимое.') from exc
    if not result:
        raise ValueError('В документе нет доступного текста для сравнения.')
    return result


def _edges(a, b):
    """Exclude identical edges before matching, including runs of repeated lines."""
    start = end = 0
    shortest = min(len(a), len(b))
    while start < shortest and a[start] == b[start]:
        start += 1
    while end < shortest - start and a[-1-end] == b[-1-end]:
        end += 1
    return start, end


class _BlockMatcher(SequenceMatcher):
    """Bound candidate visits, including nested searches on highly repetitive data."""
    remaining = _MAX_PAIRS

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        self.remaining -= sum(1 + len(self.b2j.get(item, ())) for item in self.a[alo:ahi])
        if self.remaining < 0:
            raise ValueError('Слишком много повторяющихся фрагментов. Сравните документы по частям.')
        return super().find_longest_match(alo, ahi, blo, bhi)


def _pair_changed(a, b, left, right):
    """Align neighbouring rewrites around an insertion using token overlap."""
    if len(left) > len(right):
        for j, i in _pair_changed(b, a, right, left):
            yield i, j
        return
    extra = len(right) - len(left)
    if not extra or len(left) * extra > 4096:
        yield from zip_longest(left, right)
        return

    def words(value):
        return set(re.findall(r'\w+', value[:500].casefold())[:50])

    # The shorter side has one partner per block. In each row choose how
    # many insertions preceded it. Ties keep the earlier pairing.
    candidates = [words(b[j]) for j in right]
    scores = [0.0] * (extra + 1)
    skip = set()
    for i, index in enumerate(left):
        keys = words(a[index])
        for offset in range(extra + 1):
            other = candidates[i + offset]
            scores[offset] += len(keys & other) / max(1, len(keys) + len(other))
            if offset and scores[offset-1] >= scores[offset]:
                scores[offset] = scores[offset-1]
                skip.add((i, offset))

    matches = []
    offset = extra
    for i in reversed(range(len(left))):
        while (i, offset) in skip:
            matches.append((None, right[i + offset]))
            offset -= 1
        matches.append((left[i], right[i + offset]))
    yield from ((None, j) for j in right[:offset])
    yield from reversed(matches)


def _align(before, after):
    start, end = _edges(before, after)
    yield from zip(range(start), range(start))
    left, right = len(before) - end, len(after) - end
    matcher = _BlockMatcher(None, before[start:left], after[start:right], autojunk=False)
    for kind, i, j, k, m in matcher.get_opcodes():
        ii, jj = range(start + i, start + j), range(start + k, start + m)
        if kind == 'replace':
            yield from _pair_changed(before, after, ii, jj)
        else:
            yield from zip_longest(ii, jj)
    yield from zip(range(left, len(before)), range(right, len(after)))


def _inline(old, new, remaining):
    """Reuse the Word redline tokenizer and suffix rules for comparable edits."""
    a, b = WORD_TOKENS.findall(old), WORD_TOKENS.findall(new)
    start, end = _edges(a, b)
    cost = (len(a) - start - end) * (len(b) - start - end)
    if cost > min(remaining, 250_000):
        return None, remaining
    head = sum(map(len, a[:start]))
    tail = sum(map(len, a[len(a)-end:]))
    current = 0
    runs = []
    for first, last, replacement in word_changes(old[head:len(old)-tail], new[head:len(new)-tail]):
        first += head
        last += head
        if first > current:
            runs.append(['text', old[current:first]])
        if last > first:
            runs.append(['del', old[first:last]])
        if replacement:
            runs.append(['ins', replacement])
        current = last
    if current < len(old):
        runs.append(['text', old[current:]])
    return runs if len(runs) <= _MAX_INLINE_RUNS else None, remaining - cost


def _diff(before, after, warnings):
    rows = []
    counts = dict(insert=0, delete=0, replace=0)
    remaining = _MAX_PAIRS
    total = 0
    for i, j in _align(before, after):
        if i is None:
            kind, runs = 'insert', [['ins', after[j]]]
        elif j is None:
            kind, runs = 'delete', [['del', before[i]]]
        elif before[i] == after[j]:
            kind, runs = 'equal', [['text', before[i]]]
        else:
            kind = 'replace'
            runs, remaining = _inline(before[i], after[j], remaining)
            if runs is None:
                warnings.add('Часть крупных изменений показана целыми блоками.')
                runs = [['del', before[i]], ['ins', after[j]]]
        if kind != 'equal':
            counts[kind] += 1
        total += len(runs)
        if total > _MAX_RUNS:
            raise ValueError('Слишком много изменений для просмотра. Сравните документы по частям.')
        rows.append(dict(kind=kind, before=None if i is None else i+1, after=None if j is None else j+1, runs=runs))
    return dict(rows=rows, counts=counts, warnings=sorted(warnings))


def compare_documents(store, before_id, after_id):
    """Return all nonempty text blocks, indexed from one on each side."""
    if before_id == after_id:
        raise ValueError('Выберите два разных файла для сравнения.')
    if not _slots.acquire(blocking=False):
        raise ValueError('Сервер уже сравнивает документы. Попробуйте чуть позже.')
    try:
        # Check both files before parsing either and again after slow conversions.
        store.path(before_id)
        store.path(after_id)
        warnings, metadata = set(), {}
        before = _read(store, before_id, warnings, metadata)
        after = _read(store, after_id, warnings, metadata)
        result = _diff(before, after, warnings)
        store.path(before_id)
        store.path(after_id)
        return {**result, **metadata}
    finally:
        _slots.release()
