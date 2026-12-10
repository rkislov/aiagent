"""Bounded, read-only search across the current workspace's dialog databases."""
import json
import sqlite3
import time
from urllib.parse import quote


def dialog_databases(root, registry):
    registry.scan()
    data = root / 'data'
    sources = {}
    conversation = (data / 'conversations.db').resolve()
    if conversation.is_relative_to(data):
        sources[conversation] = {'__conversation__'}
    for agent in registry.agents.values():
        path=(root/agent.memory.path).resolve()
        if path.is_relative_to(data) and path.suffix == '.db' and path.name not in (
            'audit.db', 'auth.db', 'schedules.db', 'dialog_vectors.db',
        ):
            sources.setdefault(path, set()).add(agent.name)
    return sources


def dialog_text(payload):
    try:
        value = json.loads(payload).get('content')
        if isinstance(value, list):
            return '\n'.join(part.get('text', '') for part in value if part.get('type') == 'text')
        return value if isinstance(value, str) else ''
    except (ValueError, TypeError, AttributeError):
        return ''


def dialog_result(session_id, agent, title, created):
    return {'session_id': session_id, 'scope': 'conversation' if agent == '__conversation__' else 'agent',
            'agent': '' if agent == '__conversation__' else agent, 'title': title, 'created': created}


def search_dialogs(root,registry,query,limit,*,history_only=False):
    query=query.strip()
    if not query or len(query)>500 or type(limit) is not int or not 1<=limit<=20:
        raise ValueError('Нужен запрос до 500 символов и limit от 1 до 20')
    sources = dialog_databases(root, registry)
    results=[];truncated=False;deadline=time.monotonic()+2
    for path in sorted(sources):
        if time.monotonic()>=deadline:truncated=True;break
        if not path.exists():continue
        # Never inspect another tenant's files, even through an agent-supplied symlink.
        path=path.resolve()
        if not path.is_relative_to((root/'data').resolve()):continue
        try:
            with sqlite3.connect('file:'+quote(str(path),safe='/')+'?mode=ro',uri=True,timeout=.2) as db:
                db.create_function('dialog_text',1,dialog_text)
                db.create_function('unicode_fold',1,lambda value:value.casefold())
                db.set_progress_handler(lambda:int(time.monotonic()>deadline),1000)
                placeholders = ','.join('?' for _ in sources[path])
                fields = ("AND json_extract(m.payload,'$.role') IN ('user','assistant') "
                          "AND (instr(unicode_fold(dialog_text(m.payload)),?)>0 OR instr(unicode_fold(s.title),?)>0)"
                          if history_only else 'AND instr(unicode_fold(dialog_text(m.payload)),?)>0')
                terms = [query.casefold()] * (2 if history_only else 1)
                rows=db.execute(f'''WITH hits AS (
                    SELECT s.id,s.agent,s.title,s.created,dialog_text(m.payload) AS text,
                    json_extract(m.payload,'$.role') AS role,m.id AS message_id,
                    row_number() OVER (PARTITION BY s.id ORDER BY m.id DESC) AS rank
                    FROM sessions s JOIN messages m ON s.id=m.session_id
                    WHERE s.agent IN ({placeholders}) {fields}
                    ) SELECT id,agent,title,created,text,role,message_id FROM hits WHERE rank=1 ORDER BY created DESC LIMIT ?''',
                    (*sources[path],*terms,limit+1)).fetchall()
            if len(rows)>limit:truncated=True
            for id_,agent,title,created,text,role,message_id in rows[:limit]:
                index=text.casefold().find(query.casefold());start=max(0,index-160)
                snippet=('…' if start else '')+text[start:start+650]+('…' if len(text)>start+650 else '')
                results.append({**dialog_result(id_, agent, title, created), 'role':role, 'snippet':snippet, 'message_id':message_id})
        except sqlite3.Error:truncated=True
    results.sort(key=lambda row:row['created'],reverse=True)
    return {'dialogs':results[:limit],'truncated':truncated or len(results)>limit}
