"""The LLM client of the built-in classifier and extractor."""
from __future__ import annotations

from litkit.llm import LLMClient, OpenRouterClient

from lit_review.core.config import Config


def client(cfg: Config) -> LLMClient:
    """OpenRouter, one model per operation (`[llm.models]` in review.toml)."""
    return OpenRouterClient(cfg.llm.resolved_models())
