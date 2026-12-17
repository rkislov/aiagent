"""Read-only evidence for a question about exactly one smart folder."""

import re
from contextlib import closing

from superagent.integrations import folder_index
from . import model_policy
from .cancellation import RunCancelled
from .providers.pool import resolve_provider


_CHARACTERS = 20_000
_FILES = 24


def _terms(text):
    # Keep case numbers and dates. A short prefix also matches inflected Russian nouns.
    return {word if word.isdigit() else word[:4]
            for word in re.findall(r'[^\W_]+', text.casefold().replace('ё', 'е'))
            if word.isdigit() or len(word) >= 3}


def _matches(store, folder, config, question, cancelled):
    settings = config.embeddings
    if not settings.enabled or model_policy.active_mode() != 'normal':
        return {}
    endpoint = resolve_provider(config, settings.provider)
    ref = f'{settings.provider}:{settings.model}'
    if not endpoint or not model_policy.current(config).permits(config, ref, endpoint):
        return {}
    # The current exact search scans all vectors in Python. Bound that work as
    # well as the number of source files opened by a synchronous question.
    with closing(store.connect()) as db:
        if db.execute('SELECT 1 FROM folder_vectors WHERE folder=? LIMIT 1 OFFSET 10000', (folder,)).fetchone():
            return {}
    try:
        # search verifies the folder's grant and model signature before embedding.
        result = folder_index.search(store, config, folder, question, 6, stopped=cancelled.is_set)
    except (InterruptedError, RunCancelled):
        raise
    except (ValueError, OSError):
        return {}  # The existing text windows are still useful during an outage.
    return {hit['file_id']: {block['part']: 2 - rank / 10 for block in hit['context']}
            for rank, hit in enumerate(result['matches'])}


def _windows(store, folder, file):
    # Validate that the file is still accessible and unchanged, even for cached text.
    with store.open(file['id']) as (row, stream):
        if file['status'] == 'ready':
            with closing(store.connect()) as db:
                cached = db.execute('''SELECT start,end,text FROM folder_vectors
                    WHERE folder=? AND file=? ORDER BY part''', (folder, file['id'])).fetchall()
            if cached:
                return cached, bool(file['unrecognized'])
        entries = store.extract(row, stream)
    missing = any(e.get('kind') in ('pdf_empty', 'image_empty') for e in entries)
    return list(folder_index.windows(entries)), missing


def collect_evidence(folders, folder_id, config, question, cancelled):
    def check():
        if cancelled.is_set():
            raise InterruptedError

    check()
    store = folders.store
    folders.select([folder_id])
    members = '''FROM smart_folder_files m JOIN files f ON f.id=m.file
        LEFT JOIN folder_index_jobs j ON j.folder=m.folder AND j.file=m.file
        WHERE m.folder=? AND m.file NOT IN (SELECT file FROM file_trash)'''
    with closing(store.connect()) as db:
        total = db.execute('SELECT count(*) ' + members, (folder_id,)).fetchone()[0]
    if not total:
        raise ValueError('В папке пока нет документов. Добавьте файлы и повторите вопрос.')
    hits = _matches(store, folder_id, config, question, cancelled)
    check()
    # Keep semantic matches even when the folder is larger than the extraction limit.
    marks = ','.join('?' for _ in hits) or 'NULL'
    with closing(store.connect()) as db:
        files = db.execute('SELECT f.id,f.name,j.status,j.unrecognized ' + members +
                           f' ORDER BY m.file IN ({marks}) DESC, m.rowid DESC LIMIT ?',
                           (folder_id, *hits, _FILES)).fetchall()

    terms = _terms(question)
    ranked = []
    partial = len(files) != total
    for file in files:
        check()
        key = file['id']
        if not folders.memberships(key, [folder_id]):
            partial = True
            continue
        try:
            windows, missing = _windows(store, folder_id, file)
        except InterruptedError:
            raise
        except (ValueError, OSError):
            partial = True
            continue
        check()
        partial |= missing or not windows
        scores = []
        semantic = hits.get(key, {})
        for i, (_, _, text) in enumerate(windows):
            # Ignore line coordinates for keyword scoring. Keep them in the evidence.
            body = re.sub(r'^[^:\n]{1,100}: ', '', text, flags=re.MULTILINE)
            scores.append(len(terms & _terms(body)) + semantic.get(i, 0))
        # Prefer an adjacent paragraph to unrelated filler while keeping document order on ties.
        scores.append(0)
        priority = [max(scores[i], .5 * max(scores[i - 1], scores[i + 1])) for i in range(len(windows))]
        # A document far larger than the answer budget need not be held across iterations.
        best = sorted(range(len(windows)), key=priority.__getitem__, reverse=True)
        kept = 0
        for rank, i in enumerate(best):
            offset, end, text = windows[i]
            if kept >= _CHARACTERS:
                partial = True
                break
            kept += len(text)
            # The stored exclusive 0-based upper bound equals the inclusive 1-based last entry.
            source = dict(file_id=key, name=file['name'], fragment=offset + 1, end=end, text=text)
            ranked.append((not priority[i], rank, -priority[i], source))

    check()
    if not ranked:
        raise ValueError('Не удалось прочитать текст документов папки. Проверьте файлы и качество сканов.')
    # Interleave documents within the matching windows, then fill in remaining context.
    sources, left = [], _CHARACTERS
    for *_, source in sorted(ranked, key=lambda row: row[:3]):
        if len(source['text']) > left:
            partial = True
            continue
        sources.append(source)
        left -= len(source['text'])
    return dict(sources=sources, total=total, partial=partial,
                semantic=any(s['file_id'] in hits for s in sources))
