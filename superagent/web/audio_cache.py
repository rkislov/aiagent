"""Short-lived seekable input for a speech worker. The caller owns its lifetime."""

import errno
import os
import shutil
import tempfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


CHUNK_SIZE = 8 * 1024**2
_RESERVE = 1024**3
# A decoder may seek or request just a few KiB. Authenticate smaller blocks
# independently so each read needs at most one extra block at either end.
_BLOCK = 64 * 1024
_NONCE = 12
_OVERHEAD = _NONCE + 16


class Recording:
    """Append sequential upload chunks and replay committed bytes at any offset."""

    def __init__(self, size: int):
        if type(size) is not int or not 0 < size < 2**53:
            raise ValueError('Invalid recording size')
        self.size = size
        self.offset = 0
        self._closed = False
        self._data = b''
        self._file = None
        self._cipher = None

    def append(self, data: bytes):
        remaining = self.size - self.offset
        if (self._closed or not remaining or not isinstance(data, (bytes, bytearray))
                or len(data) != min(CHUNK_SIZE, remaining)):
            raise ValueError('Invalid recording chunk')
        if self.size <= CHUNK_SIZE:
            self._data = bytes(data)
        else:
            self._write(data)
        self.offset += len(data)

    def _write(self, data):
        directory = tempfile.gettempdir()
        blocks = (len(data) + _BLOCK - 1) // _BLOCK
        if shutil.disk_usage(directory).free < _RESERVE + len(data) + blocks * _OVERHEAD:
            raise OSError(errno.ENOSPC, 'Insufficient space for recording')
        if self._file is None:
            self._cipher = AESGCM(AESGCM.generate_key(bit_length=256))
            self._file = tempfile.TemporaryFile(dir=directory)
        self._file.seek(self.offset // _BLOCK * (_BLOCK + _OVERHEAD))
        for start in range(0, len(data), _BLOCK):
            # A failed append can be retried at this position with different
            # bytes. Give it a new nonce and bind each block to its position.
            nonce = os.urandom(_NONCE)
            aad = (self.offset + start).to_bytes(8, 'big')
            ciphertext = self._cipher.encrypt(nonce, bytes(data[start:start + _BLOCK]), aad)
            self._file.write(nonce + ciphertext)
        self._file.flush()

    def read_at(self, offset: int, length: int) -> bytes:
        if (self._closed or type(offset) is not int or offset < 0 or
                type(length) is not int or not 0 <= length <= CHUNK_SIZE):
            raise ValueError('Invalid recording range')
        end = min(offset + length, self.offset)
        if offset >= end:
            return b''
        if self._file is None:
            return self._data[offset:end]
        index = offset // _BLOCK
        self._file.seek(index * (_BLOCK + _OVERHEAD))
        result = bytearray()
        for start in range(index * _BLOCK, end, _BLOCK):
            size = min(self.size - start, _BLOCK) + _OVERHEAD
            block = self._file.read(size)
            if len(block) != size:
                raise OSError(errno.EIO, 'Incomplete recording block')
            try:
                plain = self._cipher.decrypt(block[:_NONCE], block[_NONCE:], start.to_bytes(8, 'big'))
            except InvalidTag:
                raise OSError(errno.EIO, 'Invalid recording block') from None
            result.extend(plain[max(0, offset - start):end - start])
        return bytes(result)

    def close(self):
        self._closed = True
        self._data = b''
        self._cipher = None
        if self._file is not None:
            self._file.close()
            self._file = None
