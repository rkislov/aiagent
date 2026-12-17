"""Short-lived recordings scoped to one authenticated browser session.

The registry runs on the app's event loop. A handle never appears in a URL.
Closing a busy handle prevents new readers and defers disposal until its owner exits.
"""
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import secrets
import time

from superagent.web.audio_cache import Recording

RETRY_SECONDS = 15 * 60


def session_key(request):
    user = getattr(request.state, 'user', {})
    token = request.cookies.get('session', '')
    return user.get('id'), hashlib.sha256(token.encode()).digest()


@dataclass
class Entry:
    owner: tuple
    data: Recording
    busy: bool = False
    released: bool = False
    expires: float = 0
    timer: asyncio.TimerHandle | None = None


class Unavailable(Exception):
    def __init__(self, code='expired', status=410):
        self.code, self.status = code, status


class AudioUploads:
    def __init__(self):
        self.entries = {}

    def add(self, owner, size):
        if len(self.entries) >= 32 or sum(e.owner[0] == owner[0] for e in self.entries.values()) >= 8:
            raise Unavailable('capacity', 429)
        key = secrets.token_urlsafe(32)
        entry = self.entries[key] = Entry(owner, Recording(size))
        self._arm(key, entry)
        return key

    def _arm(self, key, entry):
        entry.expires = time.monotonic() + RETRY_SECONDS
        entry.timer = asyncio.get_running_loop().call_later(RETRY_SECONDS, self.drop, key)

    def drop(self, key, owner=None):
        entry = self.entries.get(key)
        if entry is None or (owner is not None and owner != entry.owner):
            return
        entry.released = True
        if entry.timer:
            entry.timer.cancel()
        if not entry.busy:
            del self.entries[key]
            entry.data.close()

    def clear(self):
        for key in list(self.entries):
            self.drop(key)

    @contextmanager
    def claim(self, key, owner):
        entry = self.entries.get(key)
        if not entry or owner != entry.owner or entry.released:
            raise Unavailable()
        if entry.busy:
            raise Unavailable('busy', 429)
        if entry.expires <= time.monotonic():
            self.drop(key)
            raise Unavailable()
        entry.busy = True
        entry.timer.cancel()
        try:
            yield entry
        finally:
            entry.busy = False
            if entry.released:
                self.drop(key)
            else:
                self._arm(key, entry)
