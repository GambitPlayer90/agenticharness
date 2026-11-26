"""Human-authored study specifications; never generated or approved by a worker."""
from __future__ import annotations
from pathlib import PurePosixPath
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)


def relative_path(value: str) -> str:
    p = PurePosixPath(value)
    if not value.strip() or len(value) > 1024 or p.is_absolute() or '..' in p.parts or '\\' in value or '\x00' in value or any(c in value for c in '*?[]'):
        raise ValueError('expected an exact workspace-relative path')
    return p.as_posix()


class Document(StrictModel):
    path: str
    role: Literal['specification', 'design', 'previous_audit', 'scope', 'reference']
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def path_valid(self):
        relative_path(self.path)
        return self


class SourcePin(StrictModel):
    path: str
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def path_valid(self):
        relative_path(self.path)
        return self


class Anchor(StrictModel):
    path: str
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    start: int = Field(ge=1)
    end: int = Field(ge=1)

    @model_validator(mode='after')
    def validate_range(self):
        relative_path(self.path)
        if self.end < self.start or self.end - self.start > 400:
            raise ValueError('anchor must contain 1–401 lines')
        return self


class Obligation(StrictModel):
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_-]{0,39}$')
    statement: str = Field(min_length=1, max_length=1500)
    category: Literal['accounting', 'lifecycle', 'authority', 'interaction', 'numeric', 'general']
    conditions: str = Field(min_length=1, max_length=1000)
    specification: tuple[Anchor, ...] = Field(min_length=1, max_length=8)
    implementation: tuple[Anchor, ...] = Field(min_length=1, max_length=8)
    control: str = Field(min_length=1, max_length=1000)


class StudyPlan(StrictModel):
    schema_version: Literal[1] = 1
    title: str = Field(min_length=1, max_length=200)
    research_question: str = Field(min_length=1, max_length=2000)
    scope: tuple[str, ...] = Field(min_length=1, max_length=256)
    source_inventory: tuple[SourcePin, ...] = Field(min_length=1, max_length=4096)
    documents: tuple[Document, ...] = Field(min_length=1, max_length=128)
    obligations: tuple[Obligation, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode='after')
    def consistency(self):
        scope = [relative_path(p) for p in self.scope]
        docs = [relative_path(d.path) for d in self.documents]
        sources = [relative_path(p.path) for p in self.source_inventory]
        ids = [o.id for o in self.obligations]
        if any(len(x) != len(set(x)) for x in (scope, docs, ids, sources)):
            raise ValueError('duplicate scope, document or obligation ID')
        if not self.title.strip() or not self.research_question.strip():
            raise ValueError('title and research question must not be blank')
        for o in self.obligations:
            if any(not s.strip() for s in (o.statement, o.conditions, o.control)):
                raise ValueError('obligation text must not be blank')
            for a in o.specification:
                if relative_path(a.path) not in docs:
                    raise ValueError(f'{o.id}: specification anchor is not in document inventory')
        return self
