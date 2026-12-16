"""One authenticated audio stream in, incremental text out. No replay or file storage."""
import asyncio
import json
import os
from pathlib import Path
import sys
import threading
import time
from weakref import WeakKeyDictionary

import anyio
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect

from superagent.audit.transcription import CODES, STAGES, record
from superagent.auth import RevocableSessionEvent

MAX_BYTES = 200 * 1024**2
UPLOAD_TIMEOUT = 15 * 60
WORKER_TIMEOUT = 6 * 3600
HEADERS = {'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'}
LOCAL_STAGES = STAGES - {'upload', 'preparing'}
LOCAL_CODES = CODES - {'unavailable', 'busy', 'cancelled'}
WORKER = Path(__file__).resolve().parents[1] / 'integrations' / 'transcription_worker.py'


def worker_command():
    root = Path(os.environ.get('AIAGENT_SPEECH_DIR', Path(sys.prefix) / 'aiagent-speech')).resolve()
    python, model = root / 'venv/bin/python', root / 'base'
    if not python.is_file() or not all((model / name).is_file() for name in (
            'model.bin', 'tokenizer.json', 'config.json', 'vocabulary.txt')):
        return None
    return [python, '-IB', WORKER, model]


async def local_event(request, audit):
    # Reject arbitrary strings before validation/logging, including extra filename or error fields.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 256:
            return Response(status_code=413)
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError):
        return Response(status_code=400)
    if not isinstance(data, dict):
        return Response(status_code=400)
    stage, code = data.get('stage'), data.get('code')
    if not isinstance(stage, str) or stage not in LOCAL_STAGES:
        return Response(status_code=400)
    if stage == 'error':
        if set(data) != {'stage', 'code'} or not isinstance(code, str) or code not in LOCAL_CODES:
            return Response(status_code=400)
    elif set(data) != {'stage'}:
        return Response(status_code=400)
    await asyncio.to_thread(record, audit, server=code == 'network', stage=stage, code=code)
    return Response(status_code=204, headers=HEADERS)


def line(**fields):
    return (json.dumps(fields, ensure_ascii=False) + '\n').encode()


class Recognition(Response):
    """Own the slot and the subprocess until the response ends, including disconnects."""

    def __init__(self, audit, cancelled, slot):
        super().__init__()
        self.audit = audit
        self.cancelled = cancelled
        self.slot = slot
        self.process = None
        self.stage = None
        self.started = time.monotonic()
        self.next_check = 0

    async def stopped(self):
        now = time.monotonic()
        if now >= self.next_check:
            self.next_check = now + 3
            return await asyncio.to_thread(self.cancelled.is_set)
        return False

    def log(self, stage, code=None):
        if self.stage != stage:
            self.stage = stage
            self.progress(stage, 'audio_server')
            # Only terminal events have an end-to-end duration.
            finished = stage in ('done', 'error', 'cancelled')
            record(self.audit, server=True, stage=stage, code=code,
                   duration_ms=(time.monotonic() - self.started) * 1000 if finished else 0)

    def error(self, code, status):
        self.log('error', code)
        return JSONResponse({'code': code}, status_code=status, headers=HEADERS)

    async def upload(self, request):
        if request.headers.get('content-type', '').partition(';')[0].strip().lower() != 'application/octet-stream':
            return self.error('invalid_audio', 415)
        length = request.headers.get('content-length')
        if length and (not length.isdecimal() or len(length) > 12 or int(length) > MAX_BYTES):
            return self.error('too_large', 413)
        command = worker_command()
        if not command:
            return self.error('unavailable', 503)
        self.log('upload')
        # A pipe and a seekable buffer inside the worker avoid multipart temp files.
        self.process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={'PATH': os.defpath, 'LANG': 'C.UTF-8'},
        )
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BYTES:
                return self.error('too_large', 413)
            if await self.stopped():
                raise ClientDisconnect()
            self.process.stdin.write(chunk)
            await self.process.stdin.drain()
        if not size:
            return self.error('invalid_audio', 400)
        self.process.stdin.close()
        self.log('preparing')
        return StreamingResponse(self.recognize(), media_type='application/x-ndjson', headers=HEADERS)

    async def recognize(self):
        yield line(phase='preparing')
        deadline = time.monotonic() + WORKER_TIMEOUT
        try:
            while True:
                if await self.stopped():
                    self.log('cancelled')
                    yield line(phase='error', code='cancelled')
                    return
                if time.monotonic() >= deadline:
                    self.log('error', 'timeout')
                    yield line(phase='error', code='timeout')
                    return
                try:
                    raw = await asyncio.wait_for(self.process.stdout.readline(), 5)
                except TimeoutError:
                    # Keep proxies and disconnect detection active during slow CPU inference.
                    yield b'\n'
                    continue
                if not raw:
                    break
                event = json.loads(raw)
                phase = event.get('phase')
                if phase == 'speech':
                    self.log('speech')
                    yield line(phase=phase, percent=event['percent'], seconds=event['seconds'],
                               total=event['total'], text=event['text'])
                elif phase == 'done':
                    self.log('done')
                    yield line(phase='done')
                    return
                elif phase == 'error' and event.get('code') in CODES:
                    self.log('error', event['code'])
                    yield line(phase='error', code=event['code'])
                    return
                else:
                    break
        except (ValueError, TypeError, KeyError, AttributeError, OSError):
            pass
        self.log('error', 'failed')
        yield line(phase='error', code='failed')

    async def __call__(self, scope, receive, send):
        with self.audit.track('transcription', 'upload', 'audio_server') as self.progress:
            if not self.slot.acquire(blocking=False):
                return await self.error('busy', 429)(scope, receive, send)
            try:
                try:
                    async with asyncio.timeout(UPLOAD_TIMEOUT):
                        response = await self.upload(Request(scope, receive))
                except TimeoutError:
                    response = self.error('timeout', 408)
                except OSError:
                    response = self.error('unavailable', 503)
                await response(scope, receive, send)
            except ClientDisconnect:
                self.log('cancelled')
                return await Response(status_code=499)(scope, receive, send)
            finally:
                try:
                    if self.process is not None and self.process.returncode is None:
                        with anyio.CancelScope(shield=True):
                            try:
                                self.process.kill()
                            except ProcessLookupError:
                                pass
                            await self.process.wait()
                    if self.stage not in ('done', 'error', 'cancelled'):
                        self.log('cancelled')
                finally:
                    self.slot.release()


def register_transcription(app, auth, service):
    slot = threading.BoundedSemaphore(1)
    rates = WeakKeyDictionary()

    @app.post('/api/transcription/events')
    async def event(request: Request):
        audit = service.audit
        minute = int(time.monotonic() // 60)
        window, count = rates.get(audit, (minute, 0))
        if minute != window:
            count = 0
        if count >= 120:
            return Response(status_code=429)
        rates[audit] = (minute, count + 1)
        return await local_event(request, audit)

    @app.post('/api/transcription')
    async def transcribe(request: Request):
        cancel = RevocableSessionEvent(auth, request.cookies.get('session')) if auth else threading.Event()
        return Recognition(service.audit, cancel, slot)
