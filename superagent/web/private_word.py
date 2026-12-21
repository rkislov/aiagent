"""Receive non-content Word events from the current user's browser."""
import asyncio
import time
from weakref import WeakKeyDictionary

from fastapi import Request, Response
from pydantic import ValidationError

from superagent.audit.private_word import WordEvent


def register_private_word(app, service):
    rates = WeakKeyDictionary()

    @app.post('/api/privacy/word-events')
    async def word_event(request: Request):
        audit = service.audit
        minute = int(time.monotonic() // 60)
        window, count = rates.get(audit, (minute, 0))
        if window != minute:
            count = 0
        if count >= 120:
            return Response(status_code=429)
        rates[audit] = (minute, count + 1)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 256:
                return Response(status_code=413)
            body.extend(chunk)
        try:
            event = WordEvent.model_validate_json(body)
        except ValidationError:
            return Response(status_code=400)
        await asyncio.to_thread(audit.record, agent='private_word', kind='private_word',
                                status=event.status, output=event.model_dump(exclude_none=True))
        return Response(status_code=204, headers={'Cache-Control': 'no-store'})
