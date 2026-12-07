"""The built-in implementations of the LitKit interfaces, named in [implementations] of
defaults.toml: search import and deduplication (search), full-text retrieval (retrieval),
parsing (parsing), the LLM screening classifiers (classifiers) and the extractor (extractors).
LLM calls go through OpenRouter with the models of [llm.models] (llm). See docs/DESIGN.md."""
