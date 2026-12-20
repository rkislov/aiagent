"""Model restrictions are evaluated on the server, independently of chat controls."""
import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from urllib.parse import urlsplit

from .providers.base import ProviderError

MODES = ('normal', 'masked', 'local')
_context = ContextVar('model_request', default=(None, 'normal'))


class PolicyDenied(ProviderError):
    pass


@contextmanager
def model_scope(project_id=None, mode='normal'):
    token = _context.set((project_id, mode))
    try:
        yield
    finally:
        _context.reset(token)


def local_model(endpoint, model):
    # Local means a service on the aiagent host. A provider name or a LAN URL is not evidence.
    url = urlsplit(endpoint.base_url)
    return (url.scheme in ('http', 'https') and url.hostname in ('localhost', '127.0.0.1', '::1')
            and endpoint.type in ('openai', 'ollama', 'anthropic') and 'cloud' not in model.casefold())


def fingerprint(ref, endpoint):
    values = (ref, endpoint.type, endpoint.base_url.rstrip('/'), endpoint.verify_tls)
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


@dataclass(frozen=True)
class Policy:
    mode: str = 'normal'
    bindings: dict | None = None
    admin: bool = True

    def permits(self, config, ref, endpoint, *, mode=None):
        name, _, model = ref.partition(':')
        level = mode or self.mode
        if self.bindings is not None and self.bindings.get(ref) != fingerprint(ref, endpoint):
            return False
        if self.bindings is not None or level in ('local', 'masked'):
            if not self.admin and endpoint is not config._model_pool.get(name):
                return False
            if model not in endpoint.models:
                return False
        if level in ('local', 'masked'):
            rule = endpoint.routing.get(model)
            if not rule or not rule.trusted or not rule.enabled:
                return False
            if level == 'local' and not local_model(endpoint, model):
                return False
        return True

    def require(self, mode):
        if self.mode == 'local' and mode != 'local':
            raise PolicyDenied('Политика разрешает только локальный режим. Обновите настройки чата.')
        if self.mode == 'masked' and mode not in ('masked', 'redaction', 'local'):
            raise PolicyDenied('Политика требует обезличивания. Используйте приватный чат.')


def current(config, project_id=None):
    if config._policy_lookup is None:
        return Policy()
    return config._policy_lookup(project_id if project_id is not None else _context.get()[0])


def guard_provider(config, model, provider):
    policy = current(config)
    mode = _context.get()[1]
    policy.require(mode)
    if mode == 'redaction':
        # The redactor is a separate, administrator-bound destination.
        if any(provider is p and model == f'{n}:{p.privacy_model}' for n,p in config.privacy_models()):
            return
        raise PolicyDenied('Изменилось подключение для обезличивания.')
    if not policy.permits(config, model, provider, mode='local' if mode == 'local' else policy.mode):
        raise PolicyDenied('Политика ограничивает выбор моделей. Проверьте режим и разрешённые подключения.')


def create_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS model_policies(
        scope TEXT NOT NULL, target TEXT NOT NULL, mode TEXT NOT NULL,
        bindings TEXT, PRIMARY KEY(scope,target))""")
    # A group's publication has a separate ID. Retain the association for archived
    # chats even after the publication is withdrawn. No project content is copied.
    db.execute("CREATE TABLE IF NOT EXISTS model_project_sources(id TEXT PRIMARY KEY, source TEXT NOT NULL)")
    db.execute("""INSERT OR IGNORE INTO model_project_sources
        SELECT id,source FROM team_items WHERE kind='projects'""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS model_project_publish AFTER INSERT ON team_items
        WHEN NEW.kind='projects' BEGIN
        INSERT OR IGNORE INTO model_project_sources VALUES(NEW.id, NEW.source); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS model_group_delete AFTER DELETE ON user_groups
        BEGIN DELETE FROM model_policies WHERE scope='group' AND target=OLD.id; END""")


def lookup(connect, uid, project_id):
    """Read fresh membership and intersect all applicable grants. Empty means deny."""
    from contextlib import closing
    with closing(connect()) as db, db:
        db.execute('BEGIN')
        actor = db.execute('SELECT admin FROM users WHERE id=? AND disabled=0', (uid,)).fetchone()
        if not actor:
            raise PolicyDenied('Учётная запись недоступна.')
        rules = applicable_rules(db, uid, project_id)
    return intersect(rules, bool(actor[0]))


def applicable_rules(db, uid, project_id=None):
    return db.execute("""SELECT scope,mode,bindings FROM model_policies WHERE
        scope='all' OR (scope='user' AND target=?) OR (scope='project' AND
        target=COALESCE((SELECT source FROM model_project_sources WHERE id=?), ?))
        OR (scope='group' AND target IN (SELECT group_id FROM user_group_members WHERE user_id=?))""",
        (uid, project_id, project_id, uid)).fetchall()


def intersect(rules, admin):
    mode, allowed = 'normal', None
    for _, level, raw in rules:
        if MODES.index(level) > MODES.index(mode):
            mode = level
        if raw is not None:
            incoming = json.loads(raw)
            allowed = incoming if allowed is None else {
                ref: key for ref, key in allowed.items() if incoming.get(ref) == key}
    return Policy(mode, allowed, admin)


def active_mode():
    return _context.get()[1]


def request_policy(config):
    policy = current(config)
    mode = active_mode()
    policy.require(mode)
    if mode == 'local':
        return Policy('local', policy.bindings, policy.admin)
    return policy


def active_project():
    return _context.get()[0]
