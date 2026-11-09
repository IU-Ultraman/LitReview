"""Full-text retrievers (LitKit `Retriever`): one source each; `retrieve` tries them in order."""
from __future__ import annotations

from pathlib import Path

from litkit.schemas import Paper, RetrievalAttempt


class EuropePMCRetriever:
    """Open-access JATS XML from Europe PMC by PMCID (looked up from PMID / DOI when missing)."""

    name = "europepmc"

    def retrieve(self, paper: Paper, out_dir: Path) -> RetrievalAttempt:
        raise NotImplementedError
