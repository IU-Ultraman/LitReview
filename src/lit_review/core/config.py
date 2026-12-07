"""review.toml: the project's settings, merged over defaults.toml, and the settings that are
weaker than the defaults (deviations, listed by `litreview status` and in the reports)."""
from __future__ import annotations

import importlib
import tomllib
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Policy = Literal["ai_as_second_reviewer", "dual_human", "ai_plus_uncertain"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt setting is an error, not ignored


class Calibration(_Model):
    round_size: int = Field(ge=1)
    min_rounds: int = Field(ge=1)
    blind: bool
    kappa_threshold: float
    agreement_threshold: float
    gate_on: Literal["latest", "pooled"]


class Validation(_Model):
    required: bool  # the full run waits for a passed validation; otherwise it is optional
    size: int = Field(ge=1)
    reviewers_per_paper: Literal[1, 2]
    blind: bool
    kappa_threshold: float
    min_sensitivity: float
    unsure: Literal["as_include", "as_labelled", "drop", "leaning"]


class Screening(_Model):
    human_policy: Policy
    route_to_human: list[str]
    audit_fraction: float = Field(ge=0, le=1)
    require_reasons: list[str]


class ScreeningStage(_Model):
    calibration: Calibration
    validation: Validation
    screening: Screening


class Pilot(_Model):
    size: int = Field(ge=1)
    reviewers: int = Field(ge=1)
    field_agreement_threshold: float
    max_rounds: int = Field(ge=1)


class ExtractionRun(_Model):
    verification: Literal["every_record", "sample"]
    sample_fraction: float = Field(ge=0, le=1)
    adjudicate_corrections: bool
    require_quotes: bool = False  # an AI value counts only with its quote found in the text


class Extraction(_Model):
    pilot: Pilot
    run: ExtractionRun


class Appraisal(_Model):
    enabled: bool
    tool: str
    reviewers_per_paper: int = Field(ge=1)


class Stages(_Model):
    abstract: ScreeningStage
    fulltext: ScreeningStage
    extraction: Extraction
    appraisal: Appraisal


class ReviewSettings(_Model):
    type: Literal["scoping", "systematic"]
    reviewers: list[str]
    adjudicator: str
    seed: int


class ProtocolSettings(_Model):
    registration: str
    prompts: Literal["ai", "manual"]  # who writes the first draft of the screening prompts


class Implementations(_Model):
    classifier: str
    extractor: str
    search_importer: str
    searchers: str
    dedup: str
    retrievers: str
    parsers: str


Strategy = Literal["single", "dual"]  # one model, or two models and a judge


LLMTask = Literal["abstract", "fulltext", "extraction"]


class LLM(_Model):
    # per task ({"abstract": ..., "fulltext": ..., "extraction": ...}), or one value for all
    # (an older review.toml)
    strategy: dict[LLMTask, Strategy] | Strategy
    # operation (e.g. "fulltext.judge") -> LitKit model registry name; "screening.<role>" is the
    # model of both screening stages unless "abstract.<role>" / "fulltext.<role>" is given
    models: dict[str, str]

    def strategy_for(self, task: LLMTask) -> str:
        return self.strategy if isinstance(self.strategy, str) else self.strategy.get(task, "single")

    def model_for(self, op: str) -> str | None:
        """The model of an operation: "abstract.judge" falls back to "screening.judge"."""
        task, _, role = op.partition(".")
        return self.models.get(op) or (self.models.get(f"screening.{role}") if task in ("abstract", "fulltext")
                                       else None)

    def resolved_models(self) -> dict[str, str]:
        """Every operation's model, the screening ones per stage."""
        out = dict(self.models)
        for op in list(self.models):
            task, _, role = op.partition(".")
            if task == "screening":
                for stage in ("abstract", "fulltext"):
                    out.setdefault(f"{stage}.{role}", self.models[op])
        return out


class Synthesis(_Model):
    characteristics: list[str]  # form fields in the characteristics table; [] = every field
    summarize: list[str]  # form fields summarized value by value; [] = every non-text field
    figures: list[str]  # form fields drawn as charts; [] = every field summarized value by value


class Config(_Model):
    review: ReviewSettings
    protocol: ProtocolSettings
    implementations: Implementations
    llm: LLM
    stages: Stages
    synthesis: Synthesis

    def appraisal_on(self) -> bool:
        return self.stages.appraisal.enabled or self.review.type == "systematic"


def default_text() -> str:
    return resources.files("lit_review").joinpath("defaults.toml").read_text()


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def defaults() -> Config:
    return Config.model_validate(tomllib.loads(default_text()))


def load_config(path: Path) -> Config:
    """review.toml over the defaults; raises on unknown or invalid settings."""
    return Config.model_validate(_merge(tomllib.loads(default_text()), tomllib.loads(path.read_text())))


def implementation(cfg: Config, name: str) -> Any:
    """Builds the implementation named in [implementations] (module:function, called with cfg)."""
    spec = getattr(cfg.implementations, name)
    if not spec:
        raise LookupError(f"set implementations.{name} in review.toml (module:function)")
    module, _, func = spec.partition(":")
    return getattr(importlib.import_module(module), func)(cfg)


# --- deviations ----------------------------------------------------------------


@dataclass(frozen=True)
class Deviation:
    setting: str
    value: Any
    default: Any
    requirement: str  # R1.. in docs/WORKFLOW.md §2
    note: str = ""


# (setting under a screening stage, requirement, rule): "min" = lower is weaker; "same" = any
# other value is weaker; "superset" = leaving out a default item is weaker
_SCREENING_RULES = [
    ("calibration.round_size", "R4", "min"), ("calibration.min_rounds", "R4", "min"),
    ("calibration.kappa_threshold", "R4", "min"), ("calibration.agreement_threshold", "R4", "min"),
    ("calibration.gate_on", "R4", "same"), ("calibration.blind", "R8", "same"),
    ("validation.size", "R7", "min"), ("validation.reviewers_per_paper", "R7", "min"),
    ("validation.kappa_threshold", "R7", "min"), ("validation.min_sensitivity", "R7", "min"),
    ("validation.unsure", "R7", "same"), ("validation.blind", "R8", "same"),
    ("screening.require_reasons", "R10", "superset"),
]
_POLICY_RANK = {"ai_plus_uncertain": 0, "ai_as_second_reviewer": 1, "dual_human": 1}
_EXTRACTION_RULES = [
    ("pilot.size", "R11", "min"), ("pilot.reviewers", "R11", "min"),
    ("pilot.field_agreement_threshold", "R11", "min"), ("run.verification", "R12", "same"),
]


def _get(obj: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        obj = getattr(obj, part)
    return obj


def _weaker(value: Any, default: Any, rule: str) -> bool:
    if rule == "min":
        return value < default
    if rule == "superset":
        return not set(default) <= set(value)
    return value != default


def deviations(cfg: Config) -> list[Deviation]:
    """Settings weaker than the defaults, each with the requirement it touches."""
    d, out = defaults(), []

    def check(prefix: str, rules: list, mine: Any, base: Any) -> None:
        for setting, req, rule in rules:
            v, dv = _get(mine, setting), _get(base, setting)
            if _weaker(v, dv, rule):
                out.append(Deviation(f"{prefix}.{setting}", v, dv, req))

    for stage in ("abstract", "fulltext"):
        mine, base = getattr(cfg.stages, stage), getattr(d.stages, stage)
        check(f"stages.{stage}", _SCREENING_RULES, mine, base)
        policy = mine.screening.human_policy
        if _POLICY_RANK[policy] < _POLICY_RANK[base.screening.human_policy]:
            out.append(Deviation(f"stages.{stage}.screening.human_policy", policy, base.screening.human_policy,
                                 "R6", "most records have one assessor (the AI)"))
            if mine.screening.audit_fraction < base.screening.audit_fraction:
                out.append(Deviation(f"stages.{stage}.screening.audit_fraction", mine.screening.audit_fraction,
                                     base.screening.audit_fraction, "R6"))
    check("stages.extraction", _EXTRACTION_RULES, cfg.stages.extraction, d.stages.extraction)
    if not cfg.protocol.registration:
        out.append(Deviation("protocol.registration", "", "a registration id", "R1", "no registration given"))
    return out
