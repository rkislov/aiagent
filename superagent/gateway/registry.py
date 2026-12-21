from __future__ import annotations

import ast
import os
import re
import tempfile
from itertools import count
from threading import RLock
from functools import wraps
from pathlib import Path

import yaml

from superagent.integrations.catalog import BUILTINS
from .chat_guides import STARTERS, instruction_info
from .config import Config
from .versions import VersionConflict, check_version, history, remember, read_versions
from .markdown import Guide, as_markdown, markdown_fields, read_agent
from .models import NAME, Agent, Skill


def parse_skill(text: str) -> Skill:
    if text.startswith("---"):
        chunks = text.split("---", 2)
        if len(chunks) != 3:
            raise ValueError("Unclosed YAML front matter")
        text = chunks[1]
    return Skill.model_validate(yaml.safe_load(text))


def atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def synchronized(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return locked


class Registry:
    def __init__(self, root: Path, config: Config, shared_store=None, *, username=None):
        self.author = username or "Локально"
        self._lock = RLock()
        self.shared_store=shared_store
        self.team = None
        self.root = root.resolve()
        self.config = config
        self.skills: dict[str, Skill] = {}
        self.agents: dict[str, Agent] = {}
        self.errors: dict[str, str] = {}
        self.scan()

    def path(self, kind: str, name: str) -> Path:
        if not re.fullmatch(NAME, name):
            raise ValueError("Invalid name; use lowercase letters, digits and underscores")
        path = self.root / kind / (f"{name}.yaml" if kind == "agents" else name)
        if kind == "agents":
            md = path.with_suffix(".md")
            if md.exists() or md.is_symlink():
                if path.exists() or path.is_symlink():
                    raise ValueError(f"Две конфигурации {name}. Оставьте один файл .yaml или .md.")
                path = md
        # Do not permit symlinked entities to escape the workspace.
        if not path.resolve().is_relative_to((self.root / kind).resolve()):
            raise ValueError("Entity path escapes workspace")
        return path

    def read_skill(self, name: str) -> tuple[Skill, str, str]:
        if name in BUILTINS:
            skill = BUILTINS[name].model_copy(deep=True)
            return skill, yaml.safe_dump(skill.model_dump(), allow_unicode=True), '# Встроенное подключение. Настройте в разделе Подключения.\n'
        path = self.path("skills", name)
        for filename in ("SKILL.md", "skill.py"):
            if (path / filename).is_symlink():
                raise ValueError("Symlinked skill files are not allowed")
        text = (path / "SKILL.md").read_text()
        code = (path / "skill.py").read_text()
        skill = parse_skill(text)
        if skill.name != name:
            raise ValueError("Skill name must match directory")
        tree = ast.parse(code)
        if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
            raise ValueError("skill.py must define run(input: dict) -> dict")
        return skill, text, code

    @synchronized
    def scan(self):
        skills, errors = {k: v.model_copy(deep=True) for k, v in BUILTINS.items()}, {}
        guides = {}
        for path in sorted((self.root / "skills").glob("*/SKILL.md")):
            name = path.parent.name
            try:
                code = path.with_name("skill.py")
                if not code.exists() and not code.is_symlink():
                    if path.is_symlink() or path.parent.is_symlink() or name in BUILTINS:
                        raise ValueError('Недопустимый путь навыка Markdown')
                    fields = markdown_fields(path.read_text(encoding="utf-8"), guide=True)
                    guide = Guide.model_validate(fields)
                    if guide.name != name:
                        raise ValueError('Имя навыка должно совпадать с именем папки')
                    guides[name] = guide
                else:
                    skills[name] = self.read_skill(name)[0]
            except Exception as exc:
                errors[f"skill:{name}"] = str(exc)
        self.guides = guides
        agents = self._read_agents(errors)
        self.skills, self.agents, self.errors = skills, agents, errors

    @synchronized
    def history_agents(self):
        # Recheck shared grants on every request without rebuilding unrelated skills.
        return self._read_agents({}).values()

    def _read_agents(self, errors):
        agents = {}
        folder = self.root / "agents"
        for path in sorted([*folder.glob("*.yaml"), *folder.glob("*.md")]):
            try:
                agent = read_agent(self.path("agents", path.stem))
                if agent.name != path.stem or path.is_symlink():
                    raise ValueError("Agent name must match file; symlinks are forbidden")
                agents[agent.name] = agent
            except Exception as exc:
                errors[f"agent:{path.stem}"] = str(exc)
        if self.shared_store:
            for entry in self.shared_store.list():
                agent=Agent.model_validate(entry['agent'])
                agents[agent.name]=agent
        return agents

    def team_guides(self):
        if not self.team:
            return {}
        return {'team_'+key:row for key,row in self.team.visible('guides').items()}

    def resolve_guides(self, names):
        result, numbers = {}, {}
        missing = set(names) - self.guides.keys()
        if missing:
            shared = self.team_guides()
            for name in missing:
                if name not in shared:
                    raise ValueError('Не найдены навыки Markdown: ' + name)
                row = shared[name]
                result[name] = Guide.model_validate({**{k: row[k] for k in ('description','always-apply','instructions')}, 'name':name})
                numbers[name] = int(row['version'])
        return {key:self.guides[key] if key in self.guides else result[key] for key in names}, numbers

    @synchronized
    def chat_guides(self, names, expected=None):
        """Check the current workspace, including publication grants, not a browser-supplied catalog."""
        self.scan()
        return self._turn_guides(names, expected)[0]

    def _turn_guides(self, names, expected):
        try:
            guides, versions = self.resolve_guides([name for name in names if name not in STARTERS])
        except ValueError:
            raise ValueError('Навык недоступен. Обновите страницу и выберите навык заново.') from None
        for key in names:
            if key in STARTERS:
                guides[key] = STARTERS[key]
                versions[key] = STARTERS[key].version
            if expected and key in expected and instruction_info(guides[key].instructions)['instruction_hash'] != expected[key]:
                raise VersionConflict('Инструкция навыка изменилась. Обновите страницу и выберите навык заново.')
        return guides, versions

    def build(self, name: str, candidate: Agent | None = None) -> Agent:
        if candidate is None and name.startswith('shared_') and self.shared_store:
            candidate=self.shared_store.get(name)
        if candidate is None and name not in self.agents:
            raise ValueError(self.errors.get(f"agent:{name}", f"Unknown agent: {name}"))
        agent = candidate or self.agents[name]
        memory_path = (self.root / agent.memory.path).resolve()
        if not memory_path.is_relative_to(self.root / "data") or memory_path.suffix != ".db" or memory_path.name in {"audit.db", "operations.db"}:
            raise ValueError("Memory must use a separate .db file inside data/")
        if memory_path.is_relative_to(self.root / "data/workspace"):
            raise ValueError("Memory cannot be stored in the skill-accessible workspace")
        if agent.subagents and agent.max_steps < 2:
            raise ValueError('Для поручений и сводки нужно минимум два шага')
        if agent.name in agent.subagents:
            raise ValueError('Агент не может быть собственным помощником')
        if set(agent.subagents) - self.agents.keys():
            raise ValueError('Некоторые помощники недоступны. Обновите список в конструкторе.')
        if agent.subagents and 'delegate_tasks' in agent.skills:
            raise ValueError('Имя delegate_tasks занято инструментом делегирования')
        self.resolve_guides(agent.guides)
        missing = set(agent.skills) - self.skills.keys()
        if missing:
            raise ValueError(f"Missing or invalid skills: {', '.join(sorted(missing))}")
        if set(agent.confirmation_required) - set(agent.skills):
            raise ValueError("Confirmation actions must be attached skills")
        if set(agent.skill_models) - set(agent.skills):
            raise ValueError("Модель назначена неприкреплённому навыку")
        from superagent.core.providers.pool import resolve_provider
        for ref in agent.skill_models.values():
            if ':' not in ref or resolve_provider(self.config,ref.split(':', 1)[0]) is None:
                raise ValueError("Неизвестная модель навыка")
        from superagent.core.providers.pool import resolve_provider
        provider, _ = agent.model.split(":", 1)
        provider_config=resolve_provider(self.config,provider)
        if provider_config is None:
            raise ValueError(f"Unknown provider: {provider}")
        if provider_config.type not in ("openai", "anthropic", "ollama", "demo"):
            raise ValueError(f"Unsupported provider type: {provider_config.type}")
        from superagent.sandbox.policy import resolve_permissions
        for skill_name in agent.skills:
            resolve_permissions(self.root, self.skills[skill_name].permissions)
        # Each tool has its own validated input/output schema. Equal field names
        # in different tools do not denote shared state or require equal types.
        return agent

    @synchronized
    def versions(self, kind, name, number=None, before=None):
        self.scan()
        current = (self.agents if kind == 'agents' else self.guides).get(name)
        if current is None or (kind == 'agents' and name.startswith('shared_')):
            raise LookupError('Личная запись не найдена')
        return read_versions(self.root, kind, current, number, before)

    @synchronized
    def snapshot(self, name, *, selected_guides=(), selected_guide_hashes=None):
        # A browser run may start after validation. Recheck access and freeze
        # the same definitions used to construct this turn's system prompt.
        if selected_guides:
            self.scan()
        shared = name is not None and name.startswith('shared_') and self.shared_store is not None
        versions = {}
        if shared:
            agent, version = self.shared_store.versioned(name)
            agent = self.build(name, agent)
            if version:
                versions['agent'] = version
            if not selected_guides:
                return agent, {}, versions
        else:
            agent = self.build(name) if name is not None else None
        names = dict.fromkeys([*(agent.guides if agent else ()), *selected_guides])
        guides, published = self._turn_guides(names, selected_guide_hashes)
        with history(self.root) as db:
            if agent and not shared:
                versions['agent'] = remember(db, 'agents', agent)
            versions['guides'] = {key: published[key] if key in published else remember(db, 'guides', g)
                                  for key, g in guides.items()}
        return agent, guides, versions

    def _save_definition(self, kind, path, text, value, expected):
        with history(self.root) as db:
            self.scan()
            old = (self.agents if kind == 'agents' else self.guides).get(value.name)
            previous = remember(db, kind, old) if old else None
            check_version(previous, expected)
            remember(db, kind, value, self.author)
            atomic_write(path, text)
        self.scan()

    @synchronized
    def save_guide(self, guide: Guide, *, create_only=False, expected=None):
        path = self.root / "skills" / guide.name
        target = path / "SKILL.md"
        code = path / "skill.py"
        if (guide.name in BUILTINS or path.is_symlink() or target.is_symlink()
                or code.exists() or code.is_symlink() or not path.resolve().is_relative_to(self.root / "skills")):
            raise ValueError("Нельзя перезаписать встроенный навык или Python-модуль")
        if target.exists() and (create_only or guide.name not in self.guides):
            raise ValueError("Имя уже занято. Откройте навык для редактирования или выберите другое имя.")
        if not guide.instructions.strip() or not guide.description.strip():
            raise ValueError("Укажите описание и инструкции навыка")
        text = as_markdown(guide)
        markdown_fields(text, guide=True)
        self._save_definition('guides', target, text, guide, expected)

    @synchronized
    def install_profile(self, agent: Agent, guides: list[Guide]) -> Agent:
        """Create an independent catalog copy, including editable Markdown skills."""
        if not guides:
            self.save_agent(agent, create_only=True)
            return agent
        if (agent.mcp_tools or agent.guides or agent.name.startswith('shared_')
                or set(agent.skills) - BUILTINS.keys()):
            raise ValueError('Шаблон не должен зависеть от личных подключений или навыков.')
        created, directories, names = [], [], []
        try:
            with history(self.root) as db:
                # Check the final name inside the same writer lock as the files.
                path = self.path('agents', agent.name)
                if path.exists() or path.is_symlink():
                    raise ValueError('Имя агента занято. Обновите список и повторите создание.')
                for guide in guides:
                    # Do not silently adopt a user's guide or Python skill, even
                    # when the existing name matches a trusted catalog entry.
                    for number in count(1):
                        suffix = '' if number == 1 else f'_{number}'
                        name = guide.name[:64 - len(suffix)] + suffix
                        folder = self.root / 'skills' / name
                        if name not in BUILTINS and name not in STARTERS and not folder.exists() and not folder.is_symlink():
                            break
                    if not folder.resolve().is_relative_to(self.root / 'skills'):
                        raise ValueError('Недопустимый путь навыка Markdown.')
                    copy = guide.model_copy(update={'name': name})
                    content = as_markdown(copy)
                    markdown_fields(content, guide=True)
                    folder.mkdir(parents=True, mode=0o700)
                    directories.append(folder)
                    target = folder / 'SKILL.md'
                    atomic_write(target, content)
                    created.append(target)
                    remember(db, 'guides', copy, self.author)
                    names.append(name)
                self.scan()
                profile = Agent.model_validate({**agent.model_dump(), 'guides': names})
                self.build(profile.name, profile)
                atomic_write(path, yaml.safe_dump(profile.model_dump(), allow_unicode=True, sort_keys=False))
                created.append(path)
                remember(db, 'agents', profile, self.author)
            return profile
        except Exception:
            for target in reversed(created):
                target.unlink(missing_ok=True)
            for folder in reversed(directories):
                folder.rmdir()
            raise
        finally:
            self.scan()

    @synchronized
    def save_agent(self, agent: Agent, *, markdown=False, create_only=False, expected=None):
        path = self.path("agents", agent.name)
        if path.is_symlink() or (create_only and path.exists()):
            raise ValueError("Агент уже существует. Откройте его для редактирования или выберите другое имя.")
        if markdown and not path.exists():
            path = path.with_suffix(".md")
        if not agent.instructions.strip():
            raise ValueError("Добавьте инструкции агента")
        self.build(agent.name, agent)
        if agent.mcp_tools:
            from superagent.integrations.external_mcp import MCPConnections
            known = {tool.alias for server in MCPConnections(self.root).list() for tool in server.tools}
            existing = self.agents.get(agent.name)
            if existing:
                known.update(existing.mcp_tools)
            if set(agent.mcp_tools) - known:
                raise ValueError('Некоторые инструменты MCP отсутствуют в вашем каталоге')
        if path.suffix == ".md":
            text = as_markdown(agent, local=True)
            markdown_fields(text, local=True)
        else:
            text = yaml.safe_dump(agent.model_dump(), allow_unicode=True, sort_keys=False)
        self._save_definition('agents', path, text, agent, expected)

    def save_skill(self, name: str, metadata: str, code: str):
        if name in self.guides:
            raise ValueError("Это навык Markdown. Выберите другое имя.")
        if name in BUILTINS:
            raise ValueError("Встроенное подключение нельзя перезаписать")
        skill = parse_skill(metadata)
        if skill.name != name:
            raise ValueError("Skill name must match directory")
        tree = ast.parse(code)
        if not any(isinstance(n, ast.FunctionDef) and n.name == "run" for n in tree.body):
            raise ValueError("Missing run(input) function")
        from superagent.sandbox.policy import resolve_permissions
        resolve_permissions(self.root, skill.permissions)
        path = self.path("skills", name)
        if path.is_symlink() or any((path / f).is_symlink() for f in ("SKILL.md", "skill.py")):
            raise ValueError("Symlinked skills are forbidden")
        atomic_write(path / "skill.py", code)
        atomic_write(path / "SKILL.md", metadata)
        self.scan()
