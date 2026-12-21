"""Resumable downloads of pinned installation assets on Linux and macOS."""
import fcntl
import hashlib
from pathlib import Path
import re
import time

import httpx


def valid(path: Path, digest: str) -> bool:
    if not path.is_file():
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest() == digest


class _Retry(Exception):
    """Only safe, local diagnostics. Redirect URLs may contain signed parameters."""


def _transfer(client, url, part, offset, name):
    headers = {'Accept-Encoding': 'identity'}
    if offset:
        headers['Range'] = f'bytes={offset}-'
    with client.stream('GET', url, headers=headers) as response:
        status = response.status_code
        if status == 416 and offset:
            part.unlink()
            raise _Retry('Сервер отклонил позицию докачки')
        if status in (408, 429) or 500 <= status < 600:
            raise _Retry(f'HTTP {status}')
        if status not in (200, 206):
            raise RuntimeError(f'{name} HTTP {status}')
        expected_end = total = None
        if status == 206:
            match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
            if not match or response.headers.get('Content-Encoding', 'identity') != 'identity':
                raise _Retry('Некорректный диапазон ответа')
            start, end, total = map(int, match.groups())
            if start != offset or not start <= end < total:
                raise _Retry('Неверная позиция докачки')
            expected_end = end + 1
        # A mirror may ignore Range. Never append a full response to a prefix.
        with part.open('ab' if status == 206 else 'wb') as stream:
            for chunk in response.iter_bytes():
                stream.write(chunk)
            if expected_end is not None and stream.tell() != expected_end:
                stream.truncate(offset)
                raise _Retry('Неверный размер диапазона')
        return total is None or expected_end == total


def download(url: str, path: Path, digest: str, *, attempts: int = 5):
    """Publish only a verified file. Keep interrupted transfers across invocations."""
    cache = path.parent / '.downloads'
    cache.mkdir(mode=0o700, exist_ok=True)
    part = cache / f'{path.name}.{digest}.part'
    with (cache / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if valid(path, digest):
            return
        if valid(part, digest):
            part.replace(path)
            return
        with httpx.Client(follow_redirects=True, timeout=120) as client:
            failures = 0
            while True:
                offset = part.stat().st_size if part.exists() else 0
                if offset:
                    print(f'{path.name} · докачка с байта {offset}', flush=True)
                try:
                    if not _transfer(client, url, part, offset, path.name):
                        # Some mirrors cap each range even for open-ended requests.
                        continue
                    if valid(part, digest):
                        part.replace(path)
                        return
                    part.unlink()
                    raise _Retry('Не совпала контрольная сумма SHA-256')
                except (httpx.TransportError, httpx.DecodingError, _Retry) as exc:
                    reason = str(exc) if isinstance(exc, _Retry) else type(exc).__name__
                    # A stream can break after the final byte but before EOF.
                    if isinstance(exc, httpx.TransportError) and valid(part, digest):
                        part.replace(path)
                        return
                failures += 1
                if failures >= attempts:
                    raise RuntimeError(f'{path.name} · {reason} после {failures} попыток')
                delay = min(2 ** (failures - 1), 16)
                print(f'{path.name} · {reason}. Повтор через {delay} с', flush=True)
                time.sleep(delay)
