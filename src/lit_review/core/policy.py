"""Human policies for the full run (R6): which people must judge each AI decision, and when a
decision needs the adjudicator.

- ai_as_second_reviewer: one person screens every record blind; the AI is the second assessor.
  A person who disagrees with the AI (or an AI unsure) sends the record to the adjudicator.
- dual_human: two people screen every record blind; disagreements go to the adjudicator. The
  AI only assists (use a classifier that always abstains to switch it off).
- ai_plus_uncertain: the AI decides; records with a label in route_to_human (or without a
  confidence) go to one person who sees the AI output; a share of the AI's own excludes is
  re-checked blind (audit). Most records have one assessor: a reported deviation.
"""
from __future__ import annotations

import math

from litkit.review import review_reasons
from litkit.schemas import Classification, ClassificationTask, HumanJudgment

from lit_review.core.config import Screening
from lit_review.core.gates import label


def routed(d: Classification, task: ClassificationTask, cfg: Screening) -> bool:
    """ai_plus_uncertain: the AI cannot decide this record alone."""
    return bool(set(d.labels) & set(cfg.route_to_human)) or bool(review_reasons(d, task, 0.0))


def people_needed(d: Classification, task: ClassificationTask, cfg: Screening) -> int:
    """How many people must judge the decision before it can be final (audits come on top)."""
    if cfg.human_policy == "dual_human":
        return 2
    if cfg.human_policy == "ai_as_second_reviewer":
        return 1
    return 1 if routed(d, task, cfg) else 0


def blind(cfg: Screening, reason: str) -> bool:
    """Whether the person sees the AI output: never when they act as an independent assessor."""
    return cfg.human_policy != "ai_plus_uncertain" or reason == "audit"


def audit_size(n_new_ai_excludes: int, cfg: Screening) -> int:
    if cfg.human_policy != "ai_plus_uncertain" or not n_new_ai_excludes:
        return 0
    return math.ceil(cfg.audit_fraction * n_new_ai_excludes)


def needs_adjudication(d: Classification, humans: list[HumanJudgment], cfg: Screening) -> bool:
    """The people's judgments (all present) do not settle the decision."""
    given = {label(h) for h in humans}
    if len(given) > 1:
        return True
    if cfg.human_policy == "ai_as_second_reviewer" and humans:
        return given != set(d.labels)  # the person disagrees with the AI, or the AI was unsure
    return False
