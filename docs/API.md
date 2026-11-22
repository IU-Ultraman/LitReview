# Python API (module reference)

The step functions behind the `litreview` command line, for use from Python. For how to run a
review, see the [README](../README.md).


A general literature review pipeline built on [LitKit](https://github.com/IU-Ultraman/LitKit)
(pinned: `2198384`, 0.1.0), for any kind of article: primary studies, reviews, or any other
set of papers. A systematic or scoping review (search, screening on criteria, PRISMA counts)
is one way to use it; reading a given set of papers by study type is another.
[`DESIGN.md`](DESIGN.md) explains the design: steps, LitKit calls, review rules.

**State.** The step order, storage and review sheets are done. Implementations are stubs
that raise `NotImplementedError` until they are written: the shared ones (searchers, RIS
importer, retriever, parsers, dedup) in LitKit's `litkit.preparation`, this pipeline's own
(classifiers, form designer and extractor) in `src/lit_review/impl/`. The tests
run the pipeline with fake implementations.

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
    │ Papers               preparation.py  │  1 preparation: search, SearchImporter.load,  LitKit search.py (PubMed, Europe PMC, arXiv)
    │  search / import a search  ─► dedup  │    DedupResult, check_search_result           LitKit search.py (RIS import)
    │  or import_papers (a given set)      │                                               LitKit search.py (deduplicate)
    └──────────────────┬───────────────────┘
                       │ papers.jsonl (Paper)
                       ▼
    ┌──────────────────────────────────────┐
┌─► │ Classification   classification.py   │  2 classification: ClassificationTask,        classifiers.py
│   │  any task: screening (criteria.md),  │    classify, Document.from_abstract             (LLMClassifier,
│   │  study type, topic ...               │                                                 DualReviewerClassifier)
│   │  abstract tasks run before the full  │
│   │  text, full-text tasks after it      │
│   └──────────────────┬───────────────────┘
│                      │ with_label(task, label) ─► paper_ids
│                      ▼
│   ┌──────────────────────────────────────┐
│   │ Full text            preparation.py  │  1 preparation: retrieve, register_upload,    LitKit retrieval.py (Europe PMC OA)
│   │  retrieve ─► upload / unobtainable   │    mark_not_retrieved, parse                  LitKit parsing.py (JATS, PDF)
│   │  ─► parse                            │
│   └──────────────────┬───────────────────┘
│                      │ documents.jsonl (Document)
└── full-text tasks ───┤
                       ▼
    ┌──────────────────────────────────────┐
    │ Extraction            extraction.py  │  3 extraction: FormDesigner, ExtractionForm,  extractors.py
    │  draft form ─► edit ─► confirm       │    extract, check_records                       (LLMFormDesigner,
    │  ─► extract                          │                                                 LLMFormExtractor)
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
 Everywhere: models give quotes, implementations locate them with litkit.evidence.locate.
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
from litkit.preparation.parsing import JatsParser, PdfParser
from litkit.preparation.retrieval import EuropePMCRetriever
from litkit.preparation.search import PubMedSearcher, deduplicate
from lit_review.impl import classifiers, extractors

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

For screening on inclusion / exclusion criteria, `cl.screening_tasks(criteria_md)` builds
the two usual tasks, `abstract-screening` and `fulltext-screening`, from `criteria.md`:

```markdown
## Question
The research question and background, as given to the models.
## Inclusion
1. ...        <- criterion I1
## Exclusion
1. ...        <- criterion E1
```

```python
for task in cl.screening_tasks(Path("criteria.md").read_text()):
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
ex.run_extraction(data, extractors.LLMFormExtractor(client), run_id="r7", paper_ids=primary)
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
| `screening_tasks(text)` | Preset for screening on criteria: builds `abstract-screening` and `fulltext-screening` from `criteria.md` (labels include / exclude / unsure; criteria `I1..`, `E1..`; full-text exclusions must cite criteria). |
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

### `src/lit_review/impl/` — this pipeline's own implementations (stubs)

Implementations every pipeline needs come from LitKit (`litkit.preparation`, stubs there
too), in the file of their step: `search` (`PubMedSearcher`, `EuropePMCSearcher`,
`ArxivSearcher`, `RisImporter`, `deduplicate`), `retrieval` (`EuropePMCRetriever`), `parsing`
(`JatsParser`, `PdfParser`).
`impl/` holds only this pipeline's own implementations.

| File | Class / function | Interface | What it will do |
| --- | --- | --- | --- |
| `classifiers.py` | `LLMClassifier(client)` | `Classifier` | One model assigns the task's labels (any task: screening, study type, ...). |
| | `DualReviewerClassifier(client)` | `Classifier` | Reviewer A and B, reconciliation, then a judge. |
| `extractors.py` | `LLMFormDesigner(client)` | `FormDesigner` | Drafts the form's fields. |
| | `LLMFormExtractor(client)` | `FormExtractor` | Fills the form, one record per field with located evidence. |

Each class has the one method its interface defines (`classify`, `draft` or `extract`), with the interface's
signature; the method raises `NotImplementedError` for now. Classes that use an LLM take a
LitKit `LLMClient`. Models give quotes; implementations
locate them with `litkit.evidence.locate`.

### `tests/`

| File | What it covers |
| --- | --- |
| `conftest.py` | Fake implementations (searcher, dedup, classifier, retriever, parser, form designer, extractor) and `fill`, which fills a sheet as reviewers would. |
| `test_pipeline.py` | A screening review with fakes (search to report, a reviewer correction, two reviewers agreeing); a given set of papers classified by study type with only primary studies extracted; re-runs doing nothing, sheet errors, an unobtainable paper, revised criteria making decisions stale, a new parser version re-parsing and re-screening, a correction of the wrong type not applied. |
| `test_impl.py` | Every stub in `impl/` raises `NotImplementedError`. |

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
