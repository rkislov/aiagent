"""Only bounded, client-reported metadata. Never accept names, edits or exception text."""
from typing import Literal

from pydantic import Field, ValidationError, model_validator

from superagent.gateway.models import StrictModel


class WordEvent(StrictModel):
    ref: str = Field(pattern=r'^[a-f0-9]{12}$', min_length=12, max_length=12)
    document: Literal['review', 'summary']
    stage: Literal['started', 'ready', 'no_edits', 'all_skipped', 'cancelled',
                   'input_error', 'analysis_error', 'restore_error', 'build_error',
                   'download_started', 'saved', 'download_cancelled', 'download_error']
    applied: int | None = Field(default=None, strict=True, ge=0, le=2**31 - 1)
    skipped: int | None = Field(default=None, strict=True, ge=0, le=2**31 - 1)

    @model_validator(mode='after')
    def check_counts(self):
        if self.document == 'summary' and self.stage not in {
            'ready', 'build_error', 'download_started', 'saved', 'download_cancelled', 'download_error'
        }:
            raise ValueError('Invalid summary stage')
        counts = self.model_fields_set & {'applied', 'skipped'}
        if self.document == 'review' and self.stage in ('ready', 'no_edits', 'all_skipped'):
            if self.applied is None or self.skipped is None:
                raise ValueError('Missing counters')
            expected = 'ready' if self.applied else 'all_skipped' if self.skipped else 'no_edits'
            if self.stage != expected:
                raise ValueError('Inconsistent counters')
        elif counts:
            raise ValueError('Unexpected counters')
        return self

    @property
    def status(self):
        if self.stage.endswith('cancelled'):
            return 'cancelled'
        if self.stage.endswith('_error') or self.stage == 'all_skipped':
            return 'error'
        return 'ok'


def word_metadata(raw):
    try:
        return WordEvent.model_validate_json(raw).model_dump(exclude_none=True)
    except ValidationError:
        return None
