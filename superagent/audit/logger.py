from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from uuid import uuid4

from .retention import file_lock


class _ByteHandler(RotatingFileHandler):
    def shouldRollover(self, record):
        # RotatingFileHandler counts characters on some Python versions.
        if self.stream is None:
            self.stream = self._open()
        size = self.stream.seek(0, 2)
        return bool(size and size + len((self.format(record) + self.terminator).encode()) > self.maxBytes)


def _bounded(entry, limit):
    def encode(data):
        return json.dumps(data, ensure_ascii=False, separators=(',', ':'))

    text = encode(entry)
    if len(text.encode()) + 1 <= limit:
        return text
    # Keep the latest request for the admin view, not a series of previous prompts or media.
    summary = dict(entry, input=None, output=None, truncated=True)
    if entry['kind'] == 'model' and isinstance(entry['input'], list):
        user = next((m for m in reversed(entry['input']) if isinstance(m, dict) and m.get('role') == 'user'), {})
        content = user.get('content')
        if isinstance(content, list):
            content = '\n'.join(part['text'] for part in content if isinstance(part, dict)
                                and part.get('type') == 'text' and isinstance(part.get('text'), str))
        if isinstance(content, str):
            summary['input'] = [{'role':'user', 'content':content[:8192]}]
    if entry['status'] != 'ok' and isinstance(entry['output'], dict):
        error = entry['output'].get('error')
        if isinstance(error, str):
            summary['output'] = {'error':error[:1024]}
    text = encode(summary)
    if len(text.encode()) + 1 <= limit:
        return text
    return encode({k: v[:16] if isinstance(v, str) and k != 'time' else v
                   for k, v in dict(summary, input=None, output=None, session_id=None).items()})


class Audit:
    def __init__(self, root: Path, secrets: list[str], max_bytes=5_000_000, backups=3, *, user: str | None = None):
        self.root, self.secrets = root, [s for s in secrets if s]
        self._user = ContextVar("audit_user", default=user)
        (root / "data").mkdir(parents=True, exist_ok=True)
        self.db = root / "data/audit.db"
        self.lock = threading.RLock()
        self._active = {}
        self.logger = logging.Logger(f"audit.{uuid4().hex}", level=logging.INFO)
        self.entry_limit = min(65536, max_bytes)
        handler = _ByteHandler(root / "data/audit.log", maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(handler)
        with closing(sqlite3.connect(self.db)) as db:
            if not db.execute("PRAGMA page_count").fetchone()[0]:
                db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, agent TEXT, skill TEXT, status TEXT, kind TEXT, payload TEXT)")

    def redact(self, value):
        if isinstance(value, dict):
            return {k: "[REDACTED]" if re.search(r"api.?key|authorization|password|secret|token", k, re.I) else self.redact(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact(v) for v in value]
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, "[REDACTED]")
        return value

    @contextmanager
    def as_user(self, user: str | None):
        token = self._user.set(user)
        try:
            yield
        finally:
            self._user.reset(token)

    @contextmanager
    def track(self, agent: str, stage: str = "starting", skill: str | None = None):
        activity_id = uuid4().hex
        user = self._user.get()
        started = datetime.now(timezone.utc).isoformat()

        def update(stage, skill=None):
            entry = self.redact({"id": activity_id, "time": started, "user": user,
                                 "agent": agent, "stage": stage, "skill": skill})
            with self.lock:
                self._active[activity_id] = entry

        update(stage, skill)
        try:
            yield update
        finally:
            with self.lock:
                self._active.pop(activity_id, None)

    def active(self):
        with self.lock:
            return list(self._active.values())

    def record(self, *, agent: str, kind: str, skill: str | None = None, input=None, output=None, status="ok", duration_ms=0, session_id=None):
        entry = self.redact({"time": datetime.now(timezone.utc).isoformat(), "user": self._user.get(), "agent": agent, "kind": kind,
                             "skill": skill, "input": input, "output": output, "status": status,
                             "duration_ms": round(duration_ms, 2), "session_id": session_id})
        text = _bounded(entry, self.entry_limit)
        with self.lock:
            with file_lock:
                self.logger.info(text)
            with closing(sqlite3.connect(self.db)) as db, db:
                # A stale admin link must not refer to a new request after a full expiry.
                db.execute("""INSERT INTO events(id,time,agent,skill,status,kind,payload)
                           SELECT max(?, coalesce(max(id),0)+1),?,?,?,?,?,? FROM events""",
                           (time.time_ns() // 1000, entry["time"], agent[:320] if agent else agent,
                            skill[:320] if skill else skill, status[:128], kind[:128], text))
        return entry

    def query(self, agent=None, skill=None, status=None, date=None, limit=100, offset=0):
        clauses, params = [], []
        for column, value in (("agent", agent), ("skill", skill), ("status", status)):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        if date:
            clauses.append("time LIKE ?")
            params.append(date + "%")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with closing(sqlite3.connect(self.db)) as db:
            rows = db.execute("SELECT payload FROM events" + where + " ORDER BY id DESC LIMIT ? OFFSET ?", [*params, min(limit, 500), offset]).fetchall()
        return [json.loads(row[0]) for row in rows]

    def close(self):
        for handler in self.logger.handlers[:]:
            handler.close()
            self.logger.removeHandler(handler)
