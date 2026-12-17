import errno
from types import SimpleNamespace

import pytest

from superagent.web import audio_cache as cache


@pytest.mark.parametrize('size', [0, -1, 2**53, True, 1.0, '10', None])
def test_invalid_recording_size(size):
    with pytest.raises(ValueError):
        cache.Recording(size)


def test_small_recording_stays_in_memory_and_replays(monkeypatch):
    monkeypatch.setattr(cache.tempfile, 'TemporaryFile', lambda **kw: pytest.fail('unexpected disk write'))
    assert cache.CHUNK_SIZE == 8 * 1024**2
    data = b'a' * cache.CHUNK_SIZE
    record = cache.Recording(len(data))
    assert record.read_at(0, 100) == b''
    for wrong in (b'', data[:-1], data + b'!', 'x'):
        with pytest.raises(ValueError):
            record.append(wrong)
    assert record.offset == 0
    record.append(data)
    assert record.read_at(0, len(data)) == record.read_at(0, len(data)) == data
    assert record.read_at(len(data) - 1, 100) == b'a'
    assert record.read_at(len(data) + 1, 100) == b''
    assert record.read_at(1, 0) == b''
    for args in ((-1, 1), (0, -1), (False, 1), (1, 1.2), (0, cache.CHUNK_SIZE + 1)):
        with pytest.raises(ValueError):
            record.read_at(*args)
    with pytest.raises(ValueError):
        record.append(b'')
    record.close()
    with pytest.raises(ValueError):
        record.read_at(0, 10)


@pytest.fixture
def disk(monkeypatch, tmp_path):
    monkeypatch.setattr(cache.tempfile, 'gettempdir', lambda: str(tmp_path))
    space = SimpleNamespace(free=2 * 1024**3)
    monkeypatch.setattr(cache.shutil, 'disk_usage', lambda path: space)
    return space


def test_stream_across_upload_and_cipher_boundaries(disk, tmp_path):
    n = cache.CHUNK_SIZE
    first = b'private recording' * (n // 17) + b'!' * (n % 17)
    tail = b'last fragment'
    record = cache.Recording(n + len(tail))
    try:
        with pytest.raises(ValueError):
            record.append(b'incomplete')
        record.append(first)
        assert record.offset == n
        assert record.read_at(n-4, 10) == first[-4:]
        assert record.read_at(cache._BLOCK-5, 23) == first[cache._BLOCK-5:cache._BLOCK+18]
        with pytest.raises(ValueError):
            record.append(tail[:-1])
        record.append(bytearray(tail))
        assert record.offset == record.size
        assert record.read_at(len(tail), n) == first[len(tail):] + tail
        assert record.read_at(n, n) == tail
        assert record.read_at(0, n) == first
        with pytest.raises(ValueError):
            record.append(b'!')
        stream = record._file
        stream.seek(0)
        encrypted = stream.read()
        assert b'private recording' not in encrypted and tail not in encrypted
    finally:
        record.close()
    assert stream.closed and not list(tmp_path.iterdir())
    record.close()
    with pytest.raises(ValueError):
        record.read_at(0, 0)


def test_large_size_does_not_preallocate_and_reserve_is_checked_per_chunk(disk):
    n = cache.CHUNK_SIZE
    record = cache.Recording(2**53 - 1)
    try:
        assert record._file is None
        block = bytes(n)
        record.append(block)
        assert n < record._file.tell() < 2*n
        # Enough for the plaintext but not the nonces and authentication tags.
        disk.free = 1024**3 + n
        with pytest.raises(OSError) as exc:
            record.append(block)
        assert exc.value.errno == errno.ENOSPC
        assert record.offset == n and record.read_at(n, 1) == b''
        disk.free += n
        record.append(block)
        assert record.offset == 2*n
    finally:
        record.close()
    with pytest.raises(ValueError):
        record.append(block)


def test_blocks_cannot_be_substituted_reordered_or_truncated(disk):
    records = [cache.Recording(cache.CHUNK_SIZE + 1) for _ in range(2)]
    try:
        for record in records:
            record.append(bytes(cache.CHUNK_SIZE))
            record._file.seek(0)
        n = cache._BLOCK + cache._OVERHEAD
        first, second = records
        block = first._file.read(n)
        other = second._file.read(n)
        assert block != other
        first._file.write(block)
        with pytest.raises(OSError):
            first.read_at(cache._BLOCK, 1)
        first._file.seek(0)
        first._file.write(other)
        with pytest.raises(OSError):
            first.read_at(0, 1)
        first._file.truncate(n-1)
        with pytest.raises(OSError):
            first.read_at(0, 1)
    finally:
        for record in records:
            record.close()
