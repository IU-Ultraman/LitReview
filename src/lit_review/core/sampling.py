"""Seeded random draws and reviewer assignments. A draw never reuses a paper from another
sample, and the same seed and sample id always give the same papers."""
from __future__ import annotations

import random
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from lit_review.core.project import Project
from lit_review.store import append, load

SAMPLES = "samples.jsonl"
WITHDRAWN = "withdrawn.jsonl"  # samples withdrawn before they were finished


class Sample(BaseModel):
    """A calibration round or a validation set of one stage, under one task version (extraction:
    a pilot round under one form version)."""

    sample_id: str  # "<stage>-<kind>-<round>", e.g. "abstract-calibration-2"
    stage: str
    kind: Literal["calibration", "validation", "pilot"]
    round: int
    task_hash: str
    seed: int
    blind: bool
    assignments: dict[str, list[str]]  # reviewer -> paper ids
    given: bool = False  # papers given by the team (--papers), not drawn at random
    forced: bool = False  # drawn although the calibration gate had not passed (--force)
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())

    @property
    def paper_ids(self) -> list[str]:
        return sorted({p for ps in self.assignments.values() for p in ps})

    def reviewers_of(self, paper_id: str) -> list[str]:
        return [r for r, ps in self.assignments.items() if paper_id in ps]


class Withdrawal(BaseModel):
    """A sample (calibration or pilot round, validation set) or a single sent sheet withdrawn."""

    sample_id: str | None = None
    sheet: str | None = None
    reason: str
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


def withdrawn(project: Project) -> set[str]:
    """Ids of the withdrawn samples."""
    return {w.sample_id for w in load(project.data / WITHDRAWN, Withdrawal) if w.sample_id}


def withdrawn_sheets(project: Project) -> set[str]:
    return {w.sheet for w in load(project.data / WITHDRAWN, Withdrawal) if w.sheet}


def samples(project: Project, stage: str | None = None, kind: str | None = None,
            task_hash: str | None = None, include_withdrawn: bool = False) -> list[Sample]:
    """Samples in the order they were drawn, filtered (without the withdrawn ones: their papers
    can be drawn again)."""
    gone = set() if include_withdrawn else withdrawn(project)
    return [s for s in load(project.data / SAMPLES, Sample)
            if (stage is None or s.stage == stage) and (kind is None or s.kind == kind)
            and (task_hash is None or s.task_hash == task_hash) and s.sample_id not in gone]


def withdraw(project: Project, sample_id: str, reason: str) -> None:
    """Records that a sample no longer counts. It stays in samples.jsonl (the record is kept)."""
    append(project.data / WITHDRAWN, [Withdrawal(sample_id=sample_id, reason=reason)])


def save_sample(project: Project, sample: Sample) -> None:
    if any(s.sample_id == sample.sample_id for s in samples(project, include_withdrawn=True)):
        raise ValueError(f"sample {sample.sample_id} exists")
    append(project.data / SAMPLES, [sample])


def draw(population: list[str], exclude: set[str], n: int, seed: int, salt: str) -> list[str]:
    """n papers (or all that are left) at random from population minus exclude."""
    pool = sorted(set(population) - exclude)
    return sorted(random.Random(f"{seed}:{salt}").sample(pool, min(n, len(pool))))


def split(paper_ids: list[str], reviewers: list[str], seed: int, salt: str,
          strata: dict[str, int] | None = None) -> dict[str, list[str]]:
    """Each paper to one reviewer, shuffled with the seed, dealt in turn within each stratum
    (e.g. search round) so every reviewer gets a similar share of each."""
    rng = random.Random(f"{seed}:{salt}")
    out: dict[str, list[str]] = {r: [] for r in reviewers}
    groups: dict[int, list[str]] = {}
    for p in sorted(paper_ids):
        groups.setdefault((strata or {}).get(p, 0), []).append(p)
    turn = 0
    for _, ps in sorted(groups.items()):
        rng.shuffle(ps)
        for p in ps:
            out[reviewers[turn % len(reviewers)]].append(p)
            turn += 1
    return {r: sorted(ps) for r, ps in out.items()}
