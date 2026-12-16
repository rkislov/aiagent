"""One logical call. Switch only before the provider has produced any output."""
import time
from contextlib import nullcontext

from .budgets import BudgetExceeded
from .providers.base import ProviderError, failover_attempt, failover_reason


def completed_message(result):
    if result.get("truncated"):
        text = result["message"].get("content") or ""
        if not text:
            raise BudgetExceeded("Достигнут лимит длины ответа модели.")
        return {"role": "assistant", "content": "Ответ неполный. Достигнут лимит длины.\n\n" + text}
    return result["message"]


class ModelsUnavailable(ProviderError):
    """Only local, user-safe explanations of exhausted automatic routing."""


def model_events(provider, messages, tools, *, stream, plan=None, allow_switch=True):
    """Yield assistant events and model changes. Never replay a turn or its tools."""
    failover = plan and allow_switch and plan.route['receipt'].get('failover')
    # Preserve the adapter's own retry when there was never another destination.
    switching = failover and bool(plan.route.get('backups'))
    while True:
        if plan:
            plan.check_dispatch()
        started = time.monotonic()
        emitted = False
        try:
            # A provider attempt owns its network resources and token reservation.
            # Unwind both before requesting the next connection.
            with failover_attempt() if switching else nullcontext():
                if (stream or switching) and hasattr(provider, 'stream'):
                    complete = False
                    for event in provider.stream(messages, tools):
                        emitted = True
                        if stream:
                            yield event
                        elif event['type'] == 'message':
                            # Single-response clients still need to detect partial output.
                            complete = True
                            yield {'type': 'message', 'message': completed_message(event)}
                    if not stream and not complete:
                        raise ProviderError('Модель не завершила ответ.')
                else:
                    message = provider.chat(messages, tools)
                    emitted = True
                    if stream and message.get('content'):
                        yield {'type': 'delta', 'text': message['content']}
                    yield {'type': 'message', 'message': message}
            return
        except Exception as exc:
            reason = failover_reason(exc) if failover and not emitted else None
            if not reason:
                raise
            plan.check_active()
            receipt = plan.advance(reason, (time.monotonic() - started) * 1000)
            if not receipt:
                scope = 'доверенной ' if plan.trusted_only else ''
                raise ModelsUnavailable(f'{reason}. Другой подходящей {scope}модели нет. Повторите позже.',
                                        status=getattr(exc, 'status', None),
                                        request_id=getattr(exc, 'request_id', None)) from exc
        provider = plan.provider
        yield {'type': 'model_switch', 'routing': receipt}
