# Design

Goal: review literature of any kind (primary studies, reviews, or any other set of
papers): find or take the papers, put them into categories, read the full texts, and
extract data into a table. A systematic or scoping review (search, screening on criteria,
PRISMA counts) is one way to use it; reading a given set of papers by study type is
another. Every step uses LitKit (pinned `2198384`, 0.1.0) and stores LitKit types.
Implementations (searchers, classifiers, extractors, ...) come later; this repo fixes the
structure.

LitKit offers two kinds of things:

- **Entry points**: `search`, `retrieve`, `parse`, `classify`, `extract`. They run an
  injected implementation and return a `StepResult`, which lives in memory only; this
  pipeline saves it (`outputs` to JSONL, `failures` to `failures.jsonl`, `leads` to
  `leads.jsonl`).
- **Interfaces (Protocols)**: `SearchImporter` and `FormDesigner` have no entry point; the
  pipeline calls the implementation directly.
- **Evidence**: models give verbatim quotes; implementations turn them into
  `EvidenceSpan`s with `evidence.locate`, never trusting positions from a model.

## What lives where

LitKit holds the interfaces (data types, entry points, checks, evidence locating, review and
evaluation functions) and the implementations every pipeline needs in the same form, in
`litkit.preparation`, each in the file of its step (stubs in LitKit; this pipeline's working
versions are in `impl/` until they move to LitKit): `search` (PubMed, Europe PMC
and arXiv searchers, RIS importer, `deduplicate`), `retrieval` (Europe PMC open access) and
`parsing` (JATS, PDF).
They depend only on a data source or file format, not on a review. This pipeline's `impl/` holds
what is its own: the classifiers (prompts, screening protocol) and the form designer and
extractor. A new implementation goes into LitKit when two pipelines need the same one.

## Layout

One file per LitKit module:

```
src/lit_review/
├── preparation.py     module 1: search, import of searches or of given papers, dedup, retrieval, upload, parsing
├── classification.py  module 2: classification tasks (any labels; screening on criteria is a preset), final decisions
├── extraction.py      module 3: extraction form, extraction, final values, table.csv
├── review.py          reviewer sheets (CSV) and stored judgments, used by modules 2 and 3
├── report.py          counts per step and task (PRISMA numbers for a screening review)
├── store.py           JSONL storage
└── impl/              built-in implementations: search import + dedup, retrieval, parsing, LLM classifiers and extractor
    ├── classifiers.py LLMClassifier(client), DualReviewerClassifier(client) (Classifier)
    └── extractors.py  LLMFormDesigner(client) (FormDesigner); LLMFormExtractor(client) (FormExtractor)
```

Dependencies run one way: preparation ← classification ← extraction ← report. Each step
that calls an implementation takes it as an argument. Classification, full-text retrieval, form
drafting and extraction take `paper_ids` (default: all), so the result of one task chooses
the input of the next, e.g.
`with_label(data, "study-type", "primary")` or `with_label(data, "abstract-screening", "include")`.

## Steps

The steps are building blocks; a review uses the ones it needs, in this order.

| Step | LitKit | Implementation needed | Output |
| --- | --- | --- | --- |
| Papers: search | `search`; manual searches via `SearchImporter.load` | `Searcher`, `SearchImporter` | `search_results.jsonl` |
| Papers: deduplication | `DedupResult` (LitKit's `deduplicate` is a stub) | LitKit `search.deduplicate` (a stub), or any function returning the full `DedupResult` | `dedup.json`, `papers.jsonl` |
| Papers: given set (instead of the two above) | `Paper` records | — | `papers.jsonl` |
| Tasks | `ClassificationTask`: labels, optional criteria, `input` abstract or full text; `screening_tasks(criteria.md)` gives `abstract-screening` and `fulltext-screening` | — | `tasks.json` |
| Classification on abstracts | `classify(..., documents=...)`; abstracts become documents with `Document.from_abstract` so evidence can be located | `Classifier` | `classification/<task_id>/decisions.jsonl` |
| Full-text retrieval | `retrieve`; `register_upload` for `needs_upload`, `mark_not_retrieved` when a paper cannot be obtained | `Retriever` | `retrieval.jsonl`, `files/` |
| Parsing | `parse` | `Parser` | `documents.jsonl` |
| Classification on full texts | `classify(..., documents=...)` with the parsed documents | `Classifier` | `classification/<task_id>/decisions.jsonl` |
| Extraction form | `FormDesigner` drafts, a person edits, then confirms the `ExtractionForm` | `FormDesigner` | `extraction/form.json` |
| Extraction | `extract` | `FormExtractor` | `extraction/records.jsonl` |
| Report | `summarize_preparation` for search, dedup and retrieval counts | — (task counts come from the final decisions) | `report.json` |

Re-running classification, retrieval, parsing or extraction only processes what is not
done yet; outputs made stale by a changed task, a new upload or a new parser version are
made again. Deduplication always rebuilds `papers.jsonl` from all searches.

## Human review (after classification and extraction)

1. `create_review_items` picks the outputs that need a person (classification: with the
   task and threshold — abstain label, low or no confidence; extraction records: with the
   threshold).
2. The pipeline writes them to a CSV sheet; filled rows come back as `HumanJudgment`s.
3. Final results:
   - classification: `finalize_classification(decision, humans, adjudication, task, threshold, run_id)`;
   - extraction: `finalize(record, judgments, review_required=..., run_id=...)` returns a
     `FinalResult`, which the pipeline applies to the record (`table.csv`).
4. Both may return `None` (still waiting for a person); those outputs are finalized on a
   later run. Outputs not routed to review take the model's result. Extraction needs two
   agreeing reviewers or one adjudicator (a single reviewer is entered as the adjudicator).

A corrected extraction value must fit its field's type; one that does not is left out and
logged in `failures.jsonl`. Sheet format, reviewer assignment and blinding are this
pipeline's choices.

## Optional (skipped in the first version; nothing depends on them)

- Snowballing: `snowball` returns citation edges and `SearchLead`s; accepted papers are
  deduplicated and then classified.
- Evaluation: with human labels, `evaluate_classifier` and `score_extraction` compare
  implementations; `cohen_kappa` measures agreement.

## Not yet

CLI (it needs real implementations to choose from), UI, calibration gates (e.g. κ ≥ 0.8),
risk of bias, meta-analysis. The full review lifecycle (protocol, calibration and validation
gates, human policies, search updates, CLI, per-stage HTML reports) is planned in
[`WORKFLOW.md`](WORKFLOW.md) ([中文](WORKFLOW.zh.md)), with defaults in
[`defaults.toml`](../src/lit_review/defaults.toml).

## Build order

1. Skeleton and storage with fake implementations; tests run a screening review and a
   study-type review of given papers. **Done.**
2. Stubs for every implementation in `impl/`, each raising `NotImplementedError`. **Done.**
3. Fill in one stub at a time and use it in place of the matching fake, adding a test for each.
