"""Gates before a full AI run (R4, R5, R7): human calibration rounds, then AI validation
against the human consensus. Verdicts are computed from the stored judgments each time and
hold only for the task version the samples were drawn under."""
from __future__ import annotations

from itertools import combinations

from litkit.schemas import Classification, HumanJudgment
from pydantic import BaseModel

from lit_review.core.agreement import Agreement, agreement, passes
from lit_review.core.config import Calibration, Validation
from lit_review.core.sampling import Sample

PIPELINE = "lit-review"


def ext(h: HumanJudgment) -> dict:
    return h.extensions.get(PIPELINE, {})


def label(h: HumanJudgment) -> str:
    return h.value if isinstance(h.value, str) else h.value[0]


def sample_judgments(sample: Sample, judgments: list[HumanJudgment]
                     ) -> dict[str, tuple[dict[str, HumanJudgment], HumanJudgment | None]]:
    """paper_id -> (latest judgment per reviewer, latest adjudication) within the sample."""
    humans: dict[str, dict[str, HumanJudgment]] = {p: {} for p in sample.paper_ids}
    adj: dict[str, HumanJudgment] = {}
    for h in judgments:
        if ext(h).get("sample_id") != sample.sample_id or h.paper_id not in humans:
            continue
        if ext(h).get("role") == "adjudicator":
            adj[h.paper_id] = h
        else:
            humans[h.paper_id][h.reviewer] = h
    return {p: (humans[p], adj.get(p)) for p in sample.paper_ids}


class RoundResult(BaseModel):
    sample_id: str
    round: int
    n: int
    missing: dict[str, int]  # reviewer -> papers not judged yet
    unresolved: list[str]  # reviewers disagree and no adjudication yet
    pairs: dict[str, Agreement]  # "A|B" -> agreement between two reviewers on shared papers
    consensus: dict[str, str]  # paper_id -> agreed or adjudicated label
    reviewer_labels: dict[str, dict[str, str]]  # reviewer -> paper_id -> label
    failed: list[str] = []  # why the round fails its thresholds

    @property
    def complete(self) -> bool:
        return not any(self.missing.values()) and not self.unresolved


def evaluate_sample(sample: Sample, judgments: list[HumanJudgment]) -> RoundResult:
    by_paper = sample_judgments(sample, judgments)
    labels: dict[str, dict[str, str]] = {r: {} for r in sample.assignments}
    missing = {r: 0 for r in sample.assignments}
    consensus, unresolved = {}, []
    for p, (humans, adj) in by_paper.items():
        for r in sample.reviewers_of(p):
            if r in humans:
                labels[r][p] = label(humans[r])
            else:
                missing[r] += 1
        if any(p not in labels[r] for r in sample.reviewers_of(p)):
            continue  # still waiting for a reviewer
        given = {labels[r][p] for r in sample.reviewers_of(p)}
        if len(given) == 1:
            consensus[p] = given.pop()
        elif adj is not None:
            consensus[p] = label(adj)
        else:
            unresolved.append(p)
    pairs = {}
    for a, b in combinations(sorted(sample.assignments), 2):
        if set(labels[a]) & set(labels[b]):
            pairs[f"{a}|{b}"] = agreement(labels[a], labels[b])
    return RoundResult(sample_id=sample.sample_id, round=sample.round, n=len(sample.paper_ids), missing=missing,
                       unresolved=sorted(unresolved), pairs=pairs, consensus=consensus, reviewer_labels=labels)


class CalibrationGate(BaseModel):
    passed: bool
    rounds: list[RoundResult]
    reasons: list[str]  # why it has not passed
    pooled: dict[str, Agreement] = {}
    below_threshold: bool = False  # the round (or rounds) the gate judges miss κ or agreement
    judged_pooled: bool = False  # judged on all rounds together (gate_on pooled, or a short last round)


def calibration_gate(rounds: list[Sample], judgments: list[HumanJudgment], cfg: Calibration) -> CalibrationGate:
    results = [evaluate_sample(s, judgments) for s in rounds]
    for r in results:
        if r.complete:
            r.failed = [f"{pair}: {w}" for pair, a in r.pairs.items()
                        for w in passes(a, cfg.kappa_threshold, cfg.agreement_threshold)]
            if not r.pairs:
                r.failed = ["needs two reviewers on the same papers"]
    pooled: dict[str, Agreement] = {}
    pair_names = {p for r in results for p in r.pairs}
    for pair in pair_names:
        a, b = pair.split("|")
        la = {p: v for r in results for p, v in r.reviewer_labels.get(a, {}).items()}
        lb = {p: v for r in results for p, v in r.reviewer_labels.get(b, {}).items()}
        pooled[pair] = agreement(la, lb)
    reasons, below, pooled_used = [], False, False
    if not results:
        reasons.append("no calibration round yet")
    elif not results[-1].complete:
        reasons.append(f"round {results[-1].round} is not finished")
    else:
        # a last round smaller than round_size (the records ran out) is too small to judge alone:
        # it is judged together with the earlier rounds
        short = results[-1].n < cfg.round_size and len(results) > 1
        pooled_used = cfg.gate_on == "pooled" or short
        if not pooled_used:
            miss = [f"round {results[-1].round}: {w}" for w in results[-1].failed]
        else:
            note = f" (round {results[-1].round} has {results[-1].n} papers, fewer than {cfg.round_size})" if short else ""
            miss = [f"pooled {pair}: {w}{note}" for pair, a in pooled.items()
                    for w in passes(a, cfg.kappa_threshold, cfg.agreement_threshold)]
        below = bool(miss)
        reasons += miss
        if len(results) < cfg.min_rounds:
            reasons.append(f"{len(results)} of at least {cfg.min_rounds} rounds")
    return CalibrationGate(passed=not reasons, rounds=results, reasons=reasons, pooled=pooled,
                           below_threshold=below, judged_pooled=pooled_used)


class ValidationGate(BaseModel):
    passed: bool
    reasons: list[str]
    rounds: list[RoundResult]  # validation sets (human vs human where two reviewers labelled)
    gold: dict[str, str]  # paper_id -> consensus label (calibration and validation papers)
    ai: Agreement | None = None  # AI vs consensus, unsure counted as configured
    ai_views: dict[str, Agreement] = {}  # the same, under each way of counting unsure
    missing_ai: list[str] = []  # gold papers without a decision from the validation run
    signature: str | None = None


def ai_label(d: Classification, abstain: str, unsure: str) -> str | None:
    """The AI's label for scoring; None when the paper is left out (unsure = "drop"). leaning:
    the label the model leaned to (include when it did not say)."""
    if abstain not in d.labels:
        return d.label
    if unsure == "leaning":
        return d.extensions.get("lit-review", {}).get("leaning") or "include"
    return {"as_include": "include", "as_labelled": abstain, "drop": None}[unsure]


def validation_gate(calibration: list[RoundResult], validation: list[Sample], judgments: list[HumanJudgment],
                    decisions: dict[str, Classification], run_id: str | None, signature: str | None,
                    cfg: Validation, abstain: str) -> ValidationGate:
    """decisions: current AI decision per paper; run_id / signature: the latest validation run."""
    rounds = [evaluate_sample(s, judgments) for s in validation]
    gold = {p: v for r in [*calibration, *rounds] for p, v in r.consensus.items()}
    out = ValidationGate(passed=False, reasons=[], rounds=rounds, gold=gold, signature=signature)
    if not rounds:
        out.reasons.append("no validation set yet")
        return out
    if not all(r.complete for r in rounds):
        out.reasons.append("validation set not finished by the reviewers")
        return out
    out.missing_ai = sorted(p for p in gold if p not in decisions or decisions[p].provenance.run_id != run_id)
    if run_id is None or out.missing_ai:
        out.reasons.append("the AI has not screened the validation set")
        return out
    for mode in ("as_include", "as_labelled", "drop", "leaning"):
        pred = {p: lab for p in gold if (lab := ai_label(decisions[p], abstain, mode)) is not None}
        out.ai_views[mode] = agreement(pred, gold)
    out.ai = out.ai_views[cfg.unsure]
    out.reasons += [f"AI vs consensus: {w}" for w in passes(out.ai, cfg.kappa_threshold, 0.0, cfg.min_sensitivity)]
    out.passed = not out.reasons
    return out
