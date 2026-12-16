"""Run a court research request inside the current conversation."""

import time

from superagent.integrations import legal_practice
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.word_report import report_bytes


REPORT_SKILL = 'legal_practice_report'


def run_practice(runner, agent, session_id, question, draft, cancelled, progress):
    if not legal_practice.uses_legal_practice(agent):
        raise ValueError('Подключите агента-юриста')
    memory = runner.conversation_memory()
    if draft.quote:
        question += '\n\nЦитата для сверки\n' + draft.quote
    memory.ensure(session_id, '__conversation__', draft.query)
    turn_id = memory.append(session_id, {'role': 'user', 'content': question})
    # This operation searches only the entered topic. It leaves web and folder settings of the chat intact.
    yield {'type': 'session', 'session_id': session_id, 'user_message_id': turn_id}
    started = time.monotonic()
    stop = cancelled.is_set if cancelled is not None else lambda: False
    def stage(phase, detail):
        progress(phase, REPORT_SKILL)
        return {'type': 'phase', 'phase': phase, 'detail': detail}

    try:
        if draft.specific_act:
            candidates = {'kad': ([], 'Источник — акт из открытой вкладки КАД.')}
            confirmed, unverified = [], {}
        else:
            yield stage('legal_search', 'Поиск в Верховном Суде и КАД')
            candidates = legal_practice.find_candidates(runner.builtins, draft.query)
            if stop():
                return
        yield stage('legal_verify', 'Сверка цитат с текстами актов')
        if not draft.specific_act:
            confirmed, unverified = legal_practice.check_candidates(candidates, draft, stop)
        if stop():
            return
        store = OfficeFiles(runner.registry.root)
        if draft.browser_text:
            source = draft.browser_text
            hit = legal_practice.evidence(source.url, [(None, source.text)], draft.query, draft.quote)
            if hit:
                confirmed.append(hit)
            else:
                unverified[source.url] = 'В переданном тексте совпадение не найдено.'
        if draft.uploaded_copy and not any(hit.url == draft.uploaded_copy.url for hit in confirmed):
            copied, reason = legal_practice.check_copy(store, draft)
            if copied:
                confirmed.append(copied)
            else:
                unverified[draft.uploaded_copy.url] = reason
        if stop():
            return
        yield stage('legal_word', 'Подготовка подборки Word')
        markdown = legal_practice.report(draft, candidates, confirmed, unverified)
        data = report_bytes(markdown)
        if stop():
            return
        name = 'Судебный акт КАД.docx' if draft.specific_act else 'Подборка судебной практики.docx'
        file = store.save(name, data, REPORT_SKILL)
    except ValueError as exc:
        error = runner.audit.redact(str(exc))
        runner.audit.record(agent=agent.name, kind='skill', skill=REPORT_SKILL, status='error',
                            output={'error': error}, session_id=session_id)
        yield {'type': 'error', 'error': error}
        return

    summary = {'file': file, 'verified': 0 if draft.browser_text else sum(not hit.copy for hit in confirmed),
               'verified_from_copy': sum(hit.copy for hit in confirmed),
               'verified_from_browser_text': len(confirmed) if draft.browser_text else 0,
               'without_citation': len(unverified)}
    runner.audit.record(agent=agent.name, kind='skill', skill=REPORT_SKILL, output=summary, session_id=session_id,
                        duration_ms=(time.monotonic() - started) * 1000)
    message_id = memory.append(session_id, {'role': 'assistant', 'content': markdown, '_speaker': agent.name, '_files': [file]})
    yield {'type': 'skill_result', 'skill': REPORT_SKILL, 'output': summary, 'status': 'ok'}
    yield {'type': 'done', 'content': markdown, 'session_id': session_id, 'message_id': message_id, 'files': [file]}
