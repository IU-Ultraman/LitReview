# Python API (module reference)

The functions behind the `litreview` command line, for use from Python. For how to run a review,
see the [README](../README.md) and the [guide](GUIDE.md).

LitReview is built on [LitKit](https://github.com/IU-Ultraman/LitKit) (pinned: `2198384`, 0.1.0)
and works for any set of articles: primary studies, reviews, or any other papers. A systematic or
scoping review (search, screening on criteria, PRISMA counts) is one way to use it; reading a
given set of papers by study type is another. [`DESIGN.md`](DESIGN.md) explains the design.

## Packages

| Part | What it holds |
| --- | --- |
| `preparation.py`, `classification.py`, `extraction.py`, `review.py`, `report.py`, `store.py` | the step functions below, one file per LitKit module: they take the project's data folder and an implementation, and store LitKit records |
| `stages/` | one module per stage of a review (protocol, identification, screening, retrieval, extraction, appraisal, effects): its state, gates, sheets and deviations |
| `core/` | the project and its settings (`project.py`, `config.py`, `editing.py`, `keys.py`), sampling, agreement (Cohen's κ), gates, human policies, sheets |
| `workflow.py` | the stages in order, `status` and `next` |
| `cli.py` | the `litreview` command line |
| `gui/` | the browser window (`litreview gui`): server, actions, availability, page |
| `reports/`, `synthesis.py`, `meta.py`, `export.py` | HTML reports and the PRISMA diagram, results tables, meta-analysis, `litreview export` |
| `impl/` | the built-in implementations of LitKit's interfaces |

## Pipeline at a glance

Each box is a step: the file in this repo that runs it, the LitKit module and calls it
uses (LitKit is the interface: types, entry points, checks), and the implementation that
does the work: shared ones from LitKit, this pipeline's own in `impl/`. Arrows are the data passed on; `paper_ids` lets the result of
one step choose the papers of the next. Classification is one step used at two points: a
task that reads abstracts runs before the full text is retrieved, a task that reads full
texts (e.g. full-text screening) runs on the parsed documents afterwards.

```
             LitReview step (file)            LitKit module: calls                         implementation
    ┌──────────────────────────────────────┐
    │ Papers               preparation.py  │  1 preparation: search, SearchImporter.load,  impl/search_api.py (PubMed, Europe PMC, arXiv)
    │  search / import a search  ─► dedup  │    DedupResult, check_search_result           impl/search.py (export import)
    │  or import_papers (a given set)      │                                               impl/search.py (deduplicate)
    └──────────────────┬───────────────────┘
                       │ papers.jsonl (Paper)
                       ▼
    ┌──────────────────────────────────────┐
┌─► │ Classification   classification.py   │  2 classification: ClassificationTask,        classifiers.py
│   │  any task: screening (the prompts),  │    classify, Document.from_abstract             (LLMClassifier,
│   │  study type, topic ...               │                                                 DualReviewerClassifier)
│   │  abstract tasks run before the full  │
│   │  text, full-text tasks after it      │
│   └──────────────────┬───────────────────┘
│                      │ with_label(task, label) ─► paper_ids
│                      ▼
│   ┌──────────────────────────────────────┐
│   │ Full text            preparation.py  │  1 preparation: retrieve, register_upload,    impl/retrieval.py (Europe PMC OA)
│   │  retrieve ─► upload / unobtainable   │    mark_not_retrieved, parse                  impl/parsing.py (PDF, JATS, HTML)
│   │  ─► parse                            │
│   └──────────────────┬───────────────────┘
│                      │ documents.jsonl (Document)
└── full-text tasks ───┤
                       ▼
    ┌──────────────────────────────────────┐
    │ Extraction            extraction.py  │  3 extraction: FormDesigner, ExtractionForm,  extractors.py
    │  draft form ─► edit ─► confirm       │    extract, check_records                       (LLMFormDesigner,
    │  ─► extract                          │                                                 SingleExtractor, DualExtractor)
    └──────────────────┬───────────────────┘
                       │ records.jsonl (ExtractionRecord)
                       ▼
    ┌──────────────────────────────────────┐
    │ Report                    report.py  │  evaluation: summarize_preparation            —
    │  counts per step and task            │
    └──────────────────────────────────────┘

 After every classification task and the extraction:
    ┌──────────────────────────────────────┐
    │ Human review               review.py │  review: create_review_items ─► CSV sheet ─►  —
    │                                      │    HumanJudgment ─► finalize_classification /
    │                                      │    finalize                                     (FinalClassification, FinalResult)
    └──────────────────────────────────────┘
 Under every step: store.py saves LitKit records as JSONL (StepResult outputs, failures, leads).
 Everywhere: models give quotes, implementations locate them (litkit.evidence.locate).
```

## How it runs

Every step is a function that takes the project's data folder (and, when it calls an
implementation, the implementation and a `run_id`) and saves LitKit records under the data
folder. Classification, full-text retrieval, form drafting and extraction take `paper_ids`
(default: all papers), so the output of one task can choose the input of the next.
Re-running classification, retrieval, parsing or extraction only processes what is not
done yet; outputs made stale by a changed task, a new upload or a new parser version are
made again. Deduplication always rebuilds `papers.jsonl` from all searches. A parser only
takes the file formats it supports, so run one parser per format.

**Papers** come from a search, from a search a person ran elsewhere, or from a given list:

```python
from pathlib import Path
from lit_review import classification as cl, extraction as ex, preparation as prep, review
from lit_review.report import report
from lit_review.impl import classifiers, extractors
from lit_review.impl.parsing import JatsParser, PdfParser
from lit_review.impl.retrieval import EuropePMCRetriever
from lit_review.impl.search import deduplicate
from lit_review.impl.search_api import PubMedSearcher

data = Path("data/my-review")
client = ...  # any litkit.llm.LLMClient, e.g. litkit.llm.OpenRouterClient

prep.run_search(data, PubMedSearcher(), "biobank[tiab]", 500, run_id="r1")
prep.run_dedup(data, deduplicate)
# or: prep.import_papers(data, Path("my-papers.jsonl"))     # LitKit Paper records, no search
```

**Classification tasks** are any LitKit `ClassificationTask`: labels, optional criteria, and
whether the model reads the abstract or the full text. For example, study type:

```python
from litkit.schemas import ClassificationTask

cl.save_task(data, ClassificationTask(task_id="study-type", input="abstract",
                                      instructions="What kind of study is this paper?",
                                      labels=["primary", "review", "other"]))
cl.classify_papers(data, "study-type", classifiers.LLMClassifier(client), run_id="r2")
cl.export_review(data, "study-type", Path("sheets/study-type-1.csv"))   # reviewers fill the sheet
review.import_review(data, Path("sheets/study-type-1.csv"))
cl.finalize_task(data, "study-type", run_id="r3")
primary = cl.with_label(data, "study-type", "primary")
```

For screening on inclusion / exclusion criteria, `cl.screening_tasks_from_prompts(abstract,
fulltext)` builds the two usual tasks, `abstract-screening` and `fulltext-screening`, from the two
screening prompts (each given to the model whole; the criteria are the lines `I1. NAME. ...`,
`E1. ...`, `FT1. ...`). `cl.screening_tasks(criteria_md)` builds them from an older
`criteria.md` (`## Question`, `## Inclusion`, `## Exclusion`, numbered lists).

```python
prompts = Path("protocol/prompts")
for task in cl.screening_tasks_from_prompts((prompts / "abstract.md").read_text(),
                                            (prompts / "fulltext.md").read_text()):
    cl.save_task(data, task)
cl.classify_papers(data, "abstract-screening", classifiers.LLMClassifier(client), run_id="r2")
# ... review, finalize_task; then full text of the includes:
included = cl.with_label(data, "abstract-screening", "include")
```

**Full text, then extraction**, for the papers chosen above:

```python
prep.retrieve_fulltexts(data, [EuropePMCRetriever()], run_id="r4", paper_ids=primary)
prep.upload(data, "PMID:123", Path("paper.pdf"), run_id="r5")              # papers that need an upload
prep.parse_fulltexts(data, JatsParser(), run_id="r6")                      # XML from Europe PMC
prep.parse_fulltexts(data, PdfParser(), run_id="r6b")                      # uploaded PDFs

ex.draft_form(data, extractors.LLMFormDesigner(client), "What to extract", paper_ids=primary)
ex.confirm_form(data)                                                      # after editing form.json
ex.run_extraction(data, extractors.SingleExtractor(client), run_id="r7", paper_ids=primary)
ex.export_review(data, Path("sheets/extraction-1.csv"))
review.import_review(data, Path("sheets/extraction-1.csv"))
ex.finalize_extraction(data, run_id="r8")                                  # -> extraction/table.csv

report(data, run_id="r9")                                                  # counts per step and task
```

## Data folder

```
<data>/
├── tasks.json                  ClassificationTasks by task_id
├── search_results.jsonl        SearchResult: one per search (query, limits, hits, records)
├── dedup.json                  DedupResult: which records were merged
├── papers.jsonl                Paper: the papers (deduplicated, or imported)
├── classification/<task_id>/   decisions.jsonl (Classification) · final.jsonl (FinalClassification)
├── retrieval.jsonl             RetrievalResult per paper (latest counts)
├── files/                      retrieved full texts
├── documents.jsonl             Document: parsed full texts
├── extraction/                 form.json · records.jsonl · final.jsonl (FinalResult) · table.csv
├── judgments.jsonl             HumanJudgment from imported sheets
├── leads.jsonl                 SearchLead found by any step
├── failures.jsonl              per-item failures of every step, and reviewed values that were not applied
├── done/                       inputs a multi-output step has finished, one file per step
└── report.json                 counts per step and task
```

## Files and functions

`data` is always the project's data folder; `run_id` names the run in every record's
provenance. Functions starting with `_` are internal.

### `src/lit_review/store.py` — JSONL storage

| Function | What it does |
| --- | --- |
| `load(path, model)` | Reads a JSONL file into records of `model`; `[]` if the file does not exist. |
| `append(path, items)` | Appends records to a JSONL file (files are append-only). |
| `write(path, items)` | Replaces a JSONL file with the given records (used for final results). |
| `latest(items, key)` | Dict `key(item) -> item` where the last record per key wins. |
| `save(data, result, out)` | Saves a LitKit `StepResult`: outputs to `out`, leads to `leads.jsonl`, failures to `failures.jsonl`. |
| `log_failures(data, step, run_id, failures)` | Appends failures to `failures.jsonl` with the step and run. |
| `save_complete(data, result, out, done_step, item_ids, item_of)` | For steps with several outputs per input: an input with any failure keeps none of its outputs (retried next run); inputs without failures are marked done, also when they gave no outputs. |
| `done_ids(data, step)` / `mark_done(data, step, ids)` | Read / add the inputs a step has finished (`done/<step>.txt`). |

### `src/lit_review/preparation.py` — LitKit module 1: papers and full texts

| Function | What it does |
| --- | --- |
| `run_search(data, searcher, query, max_results, *, run_id, date_from, date_to)` | Runs one query with a `Searcher` through LitKit `search` and saves the `SearchResult`. |
| `import_search(data, importer, path, source, query, run_at, *, run_id)` | Loads a search a person ran in a database's own interface with a `SearchImporter`; checks that it is for this source, query, date and run, then saves it. |
| `searches(data)` | All saved `SearchResult`s. |
| `run_dedup(data, dedup)` | Deduplicates the records of all searches with the given function (e.g. LitKit's `deduplicate`); saves `dedup.json` and `papers.jsonl`. |
| `dedup_result(data)` | The saved `DedupResult`, or `None`. |
| `import_papers(data, papers_jsonl)` | Instead of search and dedup: takes a given set of papers (LitKit `Paper` records as JSONL). |
| `papers(data)` | The papers. |
| `retrievals(data)` | Latest `RetrievalResult` per paper. |
| `retrieve_fulltexts(data, retrievers, *, run_id, paper_ids)` | Retrieves full texts of the given papers (default: all) that have no retrieval state yet, trying the retrievers in order. A paper no retriever has becomes `needs_upload`. |
| `upload(data, paper_id, path, *, run_id)` | Records a full text a person uploaded (keeps the earlier attempts). |
| `mark_unobtainable(data, paper_id, *, run_id)` | Marks a `needs_upload` paper `not_retrieved` (it could not be obtained). |
| `parse_fulltexts(data, parser, *, run_id)` | Parses every retrieved main file into a `Document` once per parser version (a new upload or a new parser version is parsed again). |
| `fulltext_documents(data)` | Latest parsed `Document` per paper. |

### `src/lit_review/classification.py` — LitKit module 2: classification tasks

| Function | What it does |
| --- | --- |
| `decisions_file(task_id)` / `final_file(task_id)` | Paths of a task's decisions and final decisions (`classification/<task_id>/...`). |
| `_task_dir(task_id)` | The task's folder; rejects a `task_id` that is not letters, digits, `-` and `_` (it names a folder). |
| `screening_tasks_from_prompts(abstract, fulltext)` | Preset for screening on criteria: builds `abstract-screening` and `fulltext-screening` from the two screening prompts (labels include / exclude / unsure; criteria `I1..`, `E1..`, `FT1..`; full-text exclusions must cite criteria). |
| `screening_tasks(text)` | The same from an older `criteria.md`. |
| `tasks(data)` | All saved tasks, by `task_id`. |
| `save_task(data, task)` | Adds or replaces a task in `tasks.json`; a changed task makes its earlier decisions stale. |
| `load_task(data, task_id)` | One task. |
| `decisions(data, task_id)` | Latest decision per paper under the current task version. |
| `finals(data, task_id)` | The task's final decisions made from current decisions (stale ones no longer count). |
| `with_label(data, task_id, label)` | Ids of the papers whose final decision has the label, e.g. `("abstract-screening", "include")` or `("study-type", "primary")`. |
| `classify_papers(data, task_id, classifier, *, run_id, paper_ids, limit)` | Classifies the given papers (default: all) without a current decision on their current document, through LitKit `classify`. An abstract task reads the search record (`Document.from_abstract`); a full-text task only papers with a parsed full text. |
| `export_review(data, task_id, path, threshold)` | Writes a sheet of the decisions that need a person (abstain label, low or no confidence); returns the number of rows. |
| `finalize_task(data, task_id, *, run_id, threshold)` | Turns each decision plus its judgments into a `FinalClassification` with LitKit `finalize_classification`; pending decisions wait for the next run. |
| `_describe(d)` | One line showing a decision on the sheet. |

### `src/lit_review/extraction.py` — LitKit module 3: extraction

| Function | What it does |
| --- | --- |
| `load_form(data)` | The extraction form. |
| `draft_form(data, designer, instructions, *, paper_ids, n_samples)` | Drafts `form.json` with a `FormDesigner` from a few full texts of the given papers (default: any); refuses to overwrite an existing form. |
| `confirm_form(data)` | Marks the form confirmed (extraction runs only on a confirmed form). |
| `records(data)` | Extraction records of the current form version from the current full texts. |
| `_documents(data, paper_ids)` / `_done_step(form)` | The current full texts of the given papers; the done-marker name of a form version (a new form version extracts again). |
| `run_extraction(data, extractor, *, run_id, paper_ids)` | Fills the form for the full texts of the given papers (default: all) not done yet, through LitKit `extract`; a document with any failure keeps no records and is retried. |
| `export_review(data, path, threshold)` | Writes a sheet of the records with low or no confidence; returns the number of rows. |
| `finalize_extraction(data, *, run_id, threshold)` | Turns each record plus its judgments into a `FinalResult` with LitKit `finalize`, and writes the applied values to `table.csv`; pending records wait for the next run. A corrected value of the wrong type for its field is left out and logged in `failures.jsonl`. |
| `_describe(r)` | One line showing a record on the sheet. |

### `src/lit_review/review.py` — reviewer sheets and judgments (used by modules 2 and 3)

Reviewers fill `reviewer`, `role` (`reviewer` or `adjudicator`; empty means reviewer),
`action` (`accept` / `correct` / `reject` / `abstain`), `value` (for `correct`: a label, a
value or JSON) and, for tasks with criteria, `failed_criteria` (e.g. `E1; I2`). Rows without an
action are skipped.

| Function | What it does |
| --- | --- |
| `write_sheet(path, items, shown)` | Writes LitKit `ReviewItem`s as a CSV sheet, with what the model said; never overwrites a sheet. |
| `read_sheet(path)` | Turns the filled rows into `HumanJudgment`s; raises one error listing every bad row. |
| `role(h)` | Whether a judgment came from a reviewer or the adjudicator. |
| `import_review(data, path)` | Reads a filled sheet and stores its judgments in `judgments.jsonl`. |
| `judgments_by_target(data)` | For each reviewed output: the latest judgment per reviewer and the latest adjudication. |
| `_value(text)` | Reads a cell as JSON when it is JSON (numbers, lists, objects), else as text. |

### `src/lit_review/report.py` — counts

| Function | What it does |
| --- | --- |
| `report(data, *, run_id)` | Writes `report.json`: number of papers; search, dedup and retrieval counts from LitKit `summarize_preparation`; per task the classified and final counts, labels and cited criteria; extraction counts; number of leads. For a screening review these are the PRISMA flow numbers. |
| `_task(data, task_id)` | Counts of one classification task. |
| `_extraction(data)` | Extraction counts, or `None` before there is a form. |

### `src/lit_review/impl/` — the built-in implementations

`[implementations]` in `defaults.toml` names each; a project can name its own instead
(`module:function`, given the settings, returning the object).

| File | Class / function | Interface | What it does |
| --- | --- | --- | --- |
| `search.py` | `ExportImporter`, `importer(cfg)` | `SearchImporter` | Reads database exports: RIS, PubMed MEDLINE, BibTeX, CSV. |
| | `deduplicate`, `dedup(cfg)` | — | Merges records with the same id, PMID, DOI with a similar title, or normalised title. |
| `search_api.py` | `PubMedSearcher`, `EuropePMCSearcher`, `ArxivSearcher`, `searchers(cfg)` | `Searcher` | Searches through the databases' APIs and returns every record. |
| `retrieval.py` | `EuropePMCRetriever`, `retrievers(cfg)` | `Retriever` | Open-access full texts (JATS) from Europe PMC; anything else becomes `needs_upload`. |
| `parsing.py` | `PdfParser`, `JatsParser`, `HtmlParser`, `parsers(cfg)` | `Parser` | Full texts into `Document`s with sections. |
| `classifiers.py` | `LLMClassifier(client)` | `Classifier` | One model assigns the task's labels (screening, study type, ...). |
| | `DualReviewerClassifier(client)` | `Classifier` | Models A and B, a reconsideration, then a judge. |
| | `ScreeningClassifier`, `classifier(cfg)` | `Classifier` | The one or two models each stage's `[llm.strategy]` asks for. |
| `extractors.py` | `LLMFormDesigner(client)` | `FormDesigner` | Drafts the form's fields. |
| | `SingleExtractor(client)`, `DualExtractor(client)`, `extractor(cfg)` | `FormExtractor` | Fills the form, one record per field; a quote may join several passages, each located in the text (`locate_quote`). |
| `llm.py` | `client(cfg)` | `LLMClient` | OpenRouter, with the models of `[llm.models]`. |
| `replay.py` | `ReplayClassifier`, `ReplayExtractor` | `Classifier`, `FormExtractor` | Recorded AI outputs given back instead of calling a model (`LITREVIEW_REPLAY`), e.g. to rerun an earlier review. |

Models give quotes; implementations locate them in the text, never trusting positions from a
model.

### `tests/`

| File | What it covers |
| --- | --- |
| `conftest.py` | Fake implementations (no network, no LLM) and `fill`, which fills a sheet as reviewers would. |
| `test_pipeline.py` | The step functions with fakes: a screening review end to end, a given set of papers by study type, re-runs, stale decisions, sheet errors. |
| `test_workflow.py` | The review through the command line with fakes: protocol and AI-drafted prompts, search rounds, calibration and validation gates, the human policies, adjudication, retrieval, extraction, export. |
| `test_gui.py` | The browser window's actions and its server, over HTTP. |
| `test_editing.py` | The settings form over `review.toml`. |
| `test_impl_*.py` | Each built-in implementation: export import and dedup, API searchers, retrieval, parsers, the LLM classifiers and extractor (scripted replies), replay. |
| `test_meta.py` | Meta-analysis against published reference values. |
| `test_regression_*.py` | Regression on a real review's data, which stays outside the repository (skipped without `LITREVIEW_REGRESSION_DATA`). |

The whole browser window, end to end with real models: `scripts/gui_test/run.py` (README, Tests).

## Development

With [uv](https://docs.astral.sh/uv/):

```bash
uv sync
uv run pytest
uv run ruff check .
```

Without uv (Python 3.11+, pip):

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt    # pinned versions, LitKit from git, this package (editable), pytest, ruff
pytest
ruff check .
```

`requirements.txt` is exported from `uv.lock`; after changing dependencies, regenerate it
with `uv export --no-hashes --format requirements-txt -o requirements.txt`.
