"""Streaming transcription, including retries from a short-lived, private recording."""
import asyncio
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Literal
from weakref import WeakKeyDictionary

import anyio
from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.requests import ClientDisconnect

from superagent.audit.transcription import CODES, STAGES, record
from superagent.auth import RevocableSessionEvent
from superagent.web.audio_cache import CHUNK_SIZE
from superagent.web.audio_uploads import AudioUploads, Unavailable, session_key

MAX_BYTES = 200 * 1024**2
UPLOAD_TIMEOUT = 15 * 60
WORKER_TIMEOUT = 6 * 3600
HEADERS = {'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'}
LOCAL_STAGES = STAGES - {'upload', 'preparing'}
LOCAL_CODES = CODES - {'unavailable', 'busy', 'cancelled', 'capacity', 'incomplete'}
WORKER = Path(__file__).resolve().parents[1] / 'integrations' / 'transcription_worker.py'


def worker_command(variant='base'):
    if variant not in ('base', 'small'):
        return None
    root = Path(os.environ.get('AIAGENT_SPEECH_DIR', Path(sys.prefix) / 'aiagent-speech')).resolve()
    python, model = root / 'venv/bin/python', root / variant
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

    def __init__(self, audit, cancelled, slot, *, claim=None, variant='base'):
        super().__init__()
        self.audit = audit
        self.cancelled = cancelled
        self.slot = slot
        self.process = None
        self.stage = None
        self.started = time.monotonic()
        self.next_check = 0
        self.claim = claim
        self.entry = None
        self.variant = variant

    async def stopped(self):
        if self.entry and self.entry.released:
            return True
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

    async def spawn(self, command):
        self.process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={'PATH': os.defpath, 'LANG': 'C.UTF-8'},
        )

    async def prepare(self):
        data = self.entry.data
        if data.offset != data.size:
            return self.error('incomplete', 409)
        command = worker_command(self.variant)
        if not command:
            return self.error('unavailable', 503)
        await self.spawn([*command, '--seek', str(data.size)])
        self.log('preparing')
        return StreamingResponse(self.recognize(), media_type='application/x-ndjson', headers=HEADERS)

    async def upload(self, request):
        # Compatibility for older clients that send a single request.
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
        await self.spawn(command)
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
                if phase == 'read' and self.entry:
                    offset, length = event['offset'], event['length']
                    if (type(length) is not int or type(offset) is not int or not 0 < length <= 1024**2
                            or offset < 0 or offset + length > self.entry.data.size):
                        break
                    block = await anyio.to_thread.run_sync(self.entry.data.read_at, offset, length)
                    if len(block) != length:
                        break
                    self.process.stdin.write(block)
                    await asyncio.wait_for(self.process.stdin.drain(), 30)
                elif phase == 'speech':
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
        try:
            with self.claim or nullcontext() as entry:
                self.entry = entry
                await self.respond(scope, receive, send)
        except Unavailable as e:
            await JSONResponse({'code': e.code}, e.status, headers=HEADERS)(scope, receive, send)

    async def respond(self, scope, receive, send):
        with self.audit.track('transcription', 'upload', 'audio_server') as self.progress:
            if not self.slot.acquire(blocking=False):
                return await self.error('busy', 429)(scope, receive, send)
            try:
                try:
                    async with asyncio.timeout(UPLOAD_TIMEOUT):
                        response = await self.prepare() if self.entry else await self.upload(Request(scope, receive))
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


class Start(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    size: int = Field(gt=0, lt=2**53)
    model: Literal['base', 'small']


class Handle(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: str = Field(pattern=r'^[A-Za-z0-9_-]{43}$')


class Decode(Handle):
    model: Literal['base', 'small']


def register_transcription(app, auth, service):
    slot = threading.BoundedSemaphore(1)
    rates = WeakKeyDictionary()
    uploads = AudioUploads()
    writes = asyncio.Semaphore(2)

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

    @app.post('/api/transcription/start')
    async def start(request: Request, body: Start):
        if not worker_command(body.model):
            return JSONResponse({'code': 'unavailable'}, 503, headers=HEADERS)
        try:
            key = uploads.add(session_key(request), body.size)
        except Unavailable as e:
            return JSONResponse({'code': e.code}, e.status, headers=HEADERS)
        record(service.audit, server=True, stage='upload')
        return JSONResponse({'id': key, 'chunk': CHUNK_SIZE}, headers=HEADERS)

    @app.post('/api/transcription/chunk')
    async def chunk(request: Request):
        key = request.headers.get('x-recording-id', '')
        if request.headers.get('content-type', '').partition(';')[0] != 'application/octet-stream':
            return JSONResponse({'code': 'invalid_audio'}, 415, headers=HEADERS)
        try:
            async with asyncio.timeout(UPLOAD_TIMEOUT), writes:
                with uploads.claim(key, session_key(request)) as entry:
                    data = entry.data
                    if request.headers.get('x-recording-offset') != str(data.offset) or data.offset >= data.size:
                        return JSONResponse({'code': 'incomplete', 'offset': data.offset}, 409, headers=HEADERS)
                    limit = min(data.size - data.offset, CHUNK_SIZE)
                    buf = bytearray()
                    async for part in request.stream():
                        if entry.released:
                            raise Unavailable()
                        if len(buf) + len(part) > limit:
                            return JSONResponse({'code': 'too_large'}, 413, headers=HEADERS)
                        buf.extend(part)
                    if len(buf) != limit:
                        return JSONResponse({'code': 'incomplete'}, 400, headers=HEADERS)
                    await anyio.to_thread.run_sync(data.append, buf)
                    return JSONResponse({'offset': data.offset}, headers=HEADERS)
        except Unavailable as e:
            return JSONResponse({'code': e.code}, e.status, headers=HEADERS)
        except (ClientDisconnect, TimeoutError, OSError) as exc:
            code, status = ('timeout', 408) if isinstance(exc, TimeoutError) else (
                ('network', 499) if isinstance(exc, ClientDisconnect) else ('capacity', 507))
            record(service.audit, server=True, stage='error', code=code)
            return JSONResponse({'code': code}, status, headers=HEADERS)

    @app.post('/api/transcription/recognize')
    async def recognize(request: Request, body: Decode):
        cancel = RevocableSessionEvent(auth, request.cookies.get('session')) if auth else threading.Event()
        return Recognition(service.audit, cancel, slot, variant=body.model,
                           claim=uploads.claim(body.id, session_key(request)))

    @app.post('/api/transcription/release')
    async def release(request: Request, body: Handle):
        uploads.drop(body.id, session_key(request))
        return Response(status_code=204, headers=HEADERS)

    return uploads
