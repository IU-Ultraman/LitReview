"""Screening classifiers (LitKit `Classifier`). They take their LLM as a LitKit `LLMClient`
and locate the model's quotes with `litkit.evidence.locate`."""
from __future__ import annotations

from litkit.llm import LLMClient
from litkit.schemas import Classification, ClassificationTask, Document, Paper


class LLMClassifier:
    """One model assigns the task's labels (any task: screening, study type, ...), citing failed
    criteria when the task has criteria."""

    strategy = "llm-single"

    def __init__(self, client: LLMClient):
        self.client = client

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        raise NotImplementedError


class DualReviewerClassifier:
    """Reviewer A and B decide independently, reconsider on disagreement, a judge decides
    what is left; every decision is kept in `components`."""

    strategy = "dual-reviewer+judge"

    def __init__(self, client: LLMClient):
        self.client = client

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        raise NotImplementedError
