"""Deduplication (LitKit's `deduplicate` is a stub, so this pipeline brings its own)."""
from __future__ import annotations

from litkit.schemas import DedupResult, Paper


def deduplicate(papers: list[Paper]) -> DedupResult:
    """Merge records of the same paper (DOI, then PMID, then normalized title); the kept
    record combines the identifiers and fields of the merged ones, and its id must not
    depend on search order."""
    raise NotImplementedError
