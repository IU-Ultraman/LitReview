"""Extraction form design (LitKit `FormDesigner`) and extraction (LitKit `FormExtractor`).
They take their LLM as a LitKit `LLMClient` and locate the model's quotes with
`litkit.evidence.locate`."""
from __future__ import annotations

from litkit.llm import LLMClient
from litkit.schemas import Annotations, Document, ExtractionForm, ExtractionRecord


class LLMFormDesigner:
    """Drafts the form's fields from the review question and a few included full texts."""

    def __init__(self, client: LLMClient):
        self.client = client

    def draft(self, instructions: str, samples: list[Document]) -> ExtractionForm:
        raise NotImplementedError


class LLMFormExtractor:
    """One record per field occurrence: a value with located evidence, or not_reported."""

    strategy = "llm-single"

    def __init__(self, client: LLMClient):
        self.client = client

    def extract(self, document: Document, form: ExtractionForm,
                annotations: Annotations | None) -> list[ExtractionRecord]:
        raise NotImplementedError
