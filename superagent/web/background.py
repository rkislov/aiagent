"""Reattach browser jobs without persisting bearer credentials or replaying effects."""
import json
import logging
import sqlite3
import threading
from contextlib import closing

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from superagent.auth import current_service
from superagent.core import chat_jobs

log = logging.getLogger(__name__)


class RecoveredSession(threading.Event):
    def __init__(self, auth, job, uid):
        super().__init__()
        self.auth, self.digest, self.uid = auth, job.recovery['session_hash'], uid

    def is_set(self):
        if not super().is_set():
            try:
                if (self.auth.session_owner(self.digest) or {}).get('id') != self.uid:
                    self.set()
            except Exception:
                self.set()
        return super().is_set()


def _pending(owner, auth):
    if auth:
        with closing(auth.connect()) as db:
            paths = [(uid, auth.root/'data/users'/uid/'data/operations.db')
                     for (uid,) in db.execute('SELECT id FROM users')]
    else:
        paths = [(None, owner.operations.path)]
    result = []
    for uid, path in paths:
        try:
            result.extend((uid, job) for job in chat_jobs.pending(path))
        except (OSError, sqlite3.Error):
            log.warning('Could not inspect a chat queue')
    return result


async def recover(owner, auth, request_type, launch):
    for uid, job in await run_in_threadpool(_pending, owner, auth):
        row = job.recovery
        token = None
        try:
            if row['state'] not in ('model', 'queued') or row['attempts'] >= 1:
                job.finish('interrupted')
                continue
            request = Request({'type': 'http', 'method': 'POST', 'path': '/api/chat', 'headers': []})
            tenant = owner
            if auth:
                user = await run_in_threadpool(auth.session_owner, row['session_hash'])
                if not user or user['id'] != uid:
                    job.finish('interrupted')
                    continue
                request.state.user = user
                tenant = await run_in_threadpool(auth.service, user)
                token = current_service.set(tenant)
            payload = json.loads(row['request'])
            # After admission the request text lives only in the conversation.
            request.state.auto_route = payload.pop('_auto_route', None)
            request.state.pending_note = payload.pop('pending_note', None)
            payload.setdefault('message', '…')
            draft = request_type.model_validate(payload)
            if draft.transport != 'poll' or draft.session_id != row['session']:
                raise ValueError('Некорректный запуск')
            await run_in_threadpool(job.restart, tenant.runner, draft)
            request.state.recovery = job
            await launch(draft, request)
        except Exception as exc:
            log.warning('Chat job could not be restored (%s)', type(exc).__name__)
            job.finish('interrupted')
        finally:
            if token is not None:
                current_service.reset(token)


def terminal(service, run_id):
    """Slow readers reconstruct only the final message from their own history."""
    rows = chat_jobs.receipts(service.operations.path, run_id)
    if not rows:
        return None
    row = rows[0]
    if row['outcome'] == 'cancelled':
        return {'type': 'cancelled'}
    if row['outcome'] in ('done','partial') and row['answer']:
        try:
            shared = row['scope'] == 'conversation'
            agent = '__conversation__' if shared else row['agent']
            runner = service.runner
            memory = runner.conversation_memory() if shared else runner.memory(service.registry.build(agent))
            answer = memory.answer_details(row['id'], agent, row['answer'])
            if answer is not None:
                return dict(type='done', content=answer[0], session_id=row['id'], message_id=row['answer'],
                            word_report=row['word_report'], word_layout=answer[1],
                            partial_detail='Часть задания не завершена' if row['outcome']=='partial' else '',
                            **({'routing': answer[2]} if answer[2] else {}))
        except (KeyError, ValueError):
            pass
    return {'type': 'error', 'error': 'Откройте диалог и проверьте сохранённые результаты задания.'}
