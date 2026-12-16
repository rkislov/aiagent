from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from superagent.gateway.models import StrictModel


class RuleDraft(StrictModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    scope: Literal['personal', 'agent', 'folder', 'project'] = 'personal'
    target: str = Field(default='', max_length=64)
    enabled: bool = True

    @model_validator(mode='after')
    def check_target(self):
        if bool(self.target) != (self.scope != 'personal'):
            raise ValueError('Выберите проект, агента или папку для этого правила')
        return self


class Rule(RuleDraft):
    id: str


class RememberedRules(StrictModel):
    rules: list[Rule] = Field(default_factory=list, max_length=100)

    @classmethod
    def read(cls, root: Path):
        try:
            data = (root / 'data/remembered_rules.json').read_text(encoding='utf-8')
        except FileNotFoundError:
            return cls()
        return cls.model_validate_json(data)

    def matching(self, agent, folders, *, project_id=None, excluded=()):
        omitted = set(excluded)
        scoped = set(folders)
        candidates = [rule for rule in self.rules if rule.enabled and rule.id not in omitted and (
            rule.scope == 'personal' or (rule.scope == 'agent' and rule.target == agent)
            or (rule.scope == 'project' and rule.target == project_id)
            or (rule.scope == 'folder' and rule.target in scoped)
        )]
        # Prefer specific rules if there are more than will fit in the prompt.
        candidates.sort(key=lambda rule: rule.scope == 'personal')
        return candidates[:12]

    def applicable(self, agent, folders):
        return [rule.text for rule in self.matching(agent, folders)]
