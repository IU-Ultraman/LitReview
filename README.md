# LitReview

A command line for running a scoping or systematic review the way PRISMA 2020, PRISMA-ScR and
the JBI Manual ask: a locked protocol, searches in rounds, calibration of two human reviewers,
validation of the AI against them, screening with a human policy, adjudication, and the
counts and deviations to report. Built on [LitKit](https://github.com/IU-Ultraman/LitKit).

**Authors:** Zhaohui Wang (zw91@iu.edu), Yu Huang (yh60@iu.edu)

**How to run a review with it, step by step: [docs/GUIDE.md](docs/GUIDE.md).**

中文版：[README.zh.md](README.zh.md). Design and the reasons behind each rule:
[docs/WORKFLOW.md](docs/WORKFLOW.md). Python functions: [docs/API.md](docs/API.md).

**State (2026-11-21).** Built: protocol, search rounds (RIS, PubMed MEDLINE and BibTeX import,
deduplication), abstract and full-text screening (calibration, validation, the three human
policies, adjudication), full-text retrieval (Europe PMC open access, manual upload) and parsing
(PDF, JATS XML, HTML), data extraction (form, pilot, AI run, checking of every record), the
`status` / `next` commands, HTML reports with the PRISMA flow diagram, and the import of the 2026
Agentic AI review. The LLM classifier and extractor (two models and a judge, through OpenRouter)
are tested with scripted replies only; they have not been run against a real model yet. Also
done: the results tables (characteristics, summaries), critical appraisal, and for systematic
reviews effect data, meta-analysis and GRADE. Not yet: database searches through APIs.

## Install

```bash
git clone https://github.com/IU-Ultraman/LitReview && cd LitReview
uv sync
uv run litreview --help
```

To use `litreview` from any folder, activate the environment once per terminal:

```bash
source .venv/bin/activate      # inside the LitReview folder; `litreview` is then on the PATH
```

Without it, run `uv run litreview ...` from inside the LitReview folder and name the project
with `--project <folder>`. Every command takes `--project` (default: the current folder); the
examples below run inside the project folder.

Where projects go: `litreview init <name>` with a bare name creates `reviews/<name>` in the
LitReview folder (git ignores `reviews/`), and `--project <name>` finds it there. Give a path
(`./x`, `~/x`, `/x`, `a/b`) to put a project anywhere else, or set `LITREVIEW_HOME` to change
the default folder.

## The window (GUI, in the browser)

Instead of typing commands, the operator can use the window, a page in the browser served from
this computer only (127.0.0.1): every stage on the left with its
state, the selected stage on the right with its next step highlighted and every action as a
button; each button asks for what it needs (files, search strategy, round, ...) and runs the same
`litreview` command, its output in the log at the bottom. The toolbar imports returned sheets,
opens the sheets to send, makes the reports and exports the results.

Step by step, with screenshots of a whole review: [docs/manual/README.md](docs/manual/README.md).

```bash
uv run litreview gui                      # opens the last project, or: --project <name or folder>
# --port 8765 (default), --no-browser: only print the address; Ctrl+C stops it
```

## The one command to remember

```bash
litreview status    # every stage: where it stands, what it waits for, the deviations, the next command
litreview next      # only the next command
```

Run `status` whenever you are unsure what to do. Example:

```
✔ protocol        v1 locked 2026-11-20
✔ identification  300 unique records
▶ abstract        calibration round 1: 2 disagreements to resolve (R5)
      calibration round 1: κ 0.75 (0.42–1.00), agreement 92%, n 25
      → litreview adjudicate abstract
· retrieval       no abstract includes yet
deviations from the defaults (justify in the Methods or fix):
  R4 stages.fulltext.calibration.round_size = 6 (default 10)
next: litreview adjudicate abstract
```

`✔` done · `▶` in progress · `…` waiting for people · `✘` failed (read the message) · `·` blocked
(an earlier stage first).

## A review, step by step

### 0. Create the project and lock the protocol

```bash
litreview init my-review --type scoping  # or --type systematic (asked if left out); in reviews/my-review of the
                                         # LitReview folder, or give a path
cd my-review
```

Then edit three files:

- **review.toml**: the names in `reviewers` (at least two) and `adjudicator` (the third person
  who settles disagreements), `registration` if the protocol is registered, and
  `[implementations]`. Any other setting you change from the defaults is listed as a deviation.
- **protocol/protocol.md**: the protocol (question, PCC or PICO, sources, planned methods).
- **protocol/criteria.md**: the eligibility criteria, in this form:

  ```markdown
  ## Question
  The research question, as given to the reviewers and the AI.
  ## Inclusion
  1. ...                      <- I1
  ## Exclusion
  1. ...                      <- E1
  ## Full-text exclusion      (optional: checks that need the full text)
  1. ...                      <- FT1
  ```

With `[protocol] prompts = "ai"` (the default) the AI drafts the two screening prompts
(`protocol/prompts/abstract.md`, `fulltext.md`: the criteria I1.., E1.., FT1.., decision rules and
examples) from `protocol.md`; read and edit them, then lock (`prompts = "manual"`: write them
yourself from the templates). The AI key: `OPENROUTER_API_KEY` in the environment or a `.env`, or
the GUI's Review settings (kept in `~/.config/litreview/keys.env`, never in the project).

```bash
litreview protocol draft-prompts         # model: [llm.models] "protocol.prompts"; earlier prompts go to protocol/prompts/previous/
litreview protocol lock
```

Screening cannot start before the lock. If the criteria change later:
`litreview protocol amend --reason "why"`. The calibration and validation of the stages it
affects then start again.

### 1. Searches

One command per database export, then deduplication across all rounds:

```bash
litreview search run --source pubmed --round 1 --query "<the strategy>"   # through the API: pubmed, europepmc, arxiv
litreview search add pubmed.txt  --round 1 --source pubmed --query "<the strategy exactly as run>" --date 2026-05-01
litreview search add embase.ris  --round 1 --source embase --query "..." --date 2026-05-01
litreview dedup
```

A later update is round 2 with the same commands. Only the new records are screened, and if
the criteria and the classifier are unchanged, the earlier calibration and validation still
hold.

### 2. Title and abstract screening

**a. Calibration** (both reviewers screen the same papers, blind to the AI):

```bash
litreview calibrate new abstract         # draws 25 papers; one sheet per reviewer in sheets/outbox/
# reviewers fill their sheets (see "Filling a sheet") and return them, e.g. to sheets/inbox/
litreview import                         # every sheet in sheets/inbox (or name them); imported ones move to sheets/imported/
litreview adjudicate abstract            # if they disagree: a sheet for the adjudicator
litreview import sheets/inbox/abstract-adjudication-01.csv
```

A round passes at κ ≥ 0.80 and agreement ≥ 75%. Repeat `calibrate new abstract` until the
latest round passes and there are at least two rounds. If a round fails, discuss the
disagreements; if the criteria need changing, `protocol amend`, then draw a new round.

**b. Validation** (optional by default: the AI against the two reviewers' consensus;
`[stages.abstract.validation] required = true` makes the full run wait for it):

```bash
litreview validate new abstract          # draws 100 new papers; sheets for both reviewers
litreview import sheets/inbox/abstract-validation-1-*.csv
litreview adjudicate abstract            # if needed, then import the adjudicator's sheet
litreview validate run-ai abstract       # the AI screens the same papers; prints κ, sensitivity, specificity
```

It passes at κ ≥ 0.80 and sensitivity ≥ 0.95. If it fails, change the classifier or its prompt
and run `validate run-ai abstract` again.

**c. Full run:**

```bash
litreview screen run abstract            # the AI screens every record; refuses unless a passed (and b, if required)
litreview screen export abstract         # sheets for the people the human policy asks for
litreview import sheets/inbox/abstract-screening-01-*.csv
litreview adjudicate abstract            # disagreements, then import the adjudicator's sheet
```

The stage is done when `status` shows `✔ abstract`. After a new search round, run
`screen run` and `screen export` again for the new records.

### 3. Full texts

```bash
litreview fulltext retrieve                                   # tries the configured retrievers
litreview fulltext upload <paper_id> paper.pdf                # a full text found by hand (.pdf, .xml, .html)
litreview fulltext unavailable <paper_id> --reason cannot-download   # or no-identifier, withdrawn,
                                                              # not-in-language, other --note "..."
litreview fulltext parse
```

`status` lists the papers still waiting for an upload.

### 4. Full-text screening

The same three steps with `fulltext` in place of `abstract`: `calibrate new fulltext` (10 per
round), `validate new fulltext` (80) and `validate run-ai fulltext`, then `screen run`,
`screen export`, `import`, `adjudicate`. Every full-text exclusion needs a criterion
(e.g. `E1` or `FT2`), from the AI or the reviewer.

### 5. Reports

```bash
litreview report                 # all reports into reports/; or name some: litreview report prisma status
litreview export                 # the whole review, start to end, as CSV files in results/ (one folder per step)
                                 # results/10-synthesis + reports/synthesis.html: characteristics table, summaries
                                 # results/figures: PRISMA flow, charts, forest plots (PDF, PNG 300 dpi, SVG)
litreview appraise export|adjudicate      # critical appraisal (protocol/appraisal_tool.md), two reviewers
litreview effects export|adjudicate       # systematic: effect data per study and outcome (protocol/outcomes.md)
litreview certainty export|adjudicate     # systematic: GRADE per outcome; meta-analysis in reports/meta-analysis.html
```

One self-contained HTML file per report (open in a browser, mail to co-authors):
`status.html`, `prisma.html` (the PRISMA 2020 / PRISMA-ScR flow diagram, split by search round),
`protocol.html`, `identification.html`, `retrieval.html`, and for each screening stage
`<stage>-calibration.html`, `<stage>-validation.html` and `<stage>-screening.html`. Each stage
report ends with a paragraph for the Methods section, generated from the data. The diagram
says "Not final" and shows the waiting records in grey until every stage is done. Run it again
after any change.

### 6. Data extraction (charting)

```bash
litreview form confirm                  # first time: writes a template to protocol/extraction_form.md
# edit protocol/extraction_form.md, then:
litreview form confirm                  # a changed form becomes a new version (pilot and records start again)
litreview extract pilot new             # pilot (JBI): both reviewers chart the same 3 studies, blind
litreview import sheets/inbox/extraction-pilot-1-*.csv
litreview extract pilot run-ai          # the AI charts the same studies
litreview extract adjudicate            # reviewer disagreements, then import the adjudicator's sheet
litreview extract run                   # the AI charts every included study; refuses until the pilot passed
litreview extract export                # sheets: a reviewer checks every AI record
litreview import sheets/inbox/extraction-verification-01-*.csv
litreview extract adjudicate            # corrections go to the adjudicator, then import that sheet
```

The form is a markdown table, one row per field:

```markdown
| Field | Type | Description |
| --- | --- | --- |
| study_design | category: rct \| cohort \| other | Overall design |
| country | list | Countries where the data were collected |
| sample_size | number | Participants analysed |
| aim | text | The study aim, as stated |
```

Types: `text`, `number`, `boolean`, `category: a \| b`, `list` or `list: a \| b`. The pilot passes
when both the reviewers' agreement and the AI's agreement with their consensus reach 80%
(`stages.extraction.pilot`); a free-text field only has to agree on reported vs not reported.
The final values are `data/extraction/table.csv`, one row per study. Appraisal is not built yet.

## Filling a sheet

Sheets are CSV files in `sheets/outbox/`, named `<stage>-<purpose>-<round or batch>-<reviewer>.csv`.
Each reviewer fills only these columns and leaves the others as they are:

| Column | What to write |
| --- | --- |
| `decision` | `include` or `exclude` (no "unsure": a person decides) |
| `failed_criteria` | the criteria an exclusion fails, e.g. `E1` or `E1; FT2` (required at full text) |
| `confidence` | `high`, `medium` or `low` (optional) |
| `notes` | anything worth keeping, e.g. where in the paper |

`text` is the abstract, or the path of the full text. `shown` is the AI's decision, and is
empty on blind sheets (calibration, validation, and screening under the default policy). Rows
without a decision are skipped, so a sheet can come back in parts and be imported again (the
latest answer per reviewer counts). Import refuses the whole sheet, naming every bad row, when a
row is for a paper not on the sheet, the reviewer name was changed, a decision is not
include/exclude, a criterion is unknown, or a required reason is missing.

Extraction sheets have their own columns. Pilot: write the value in `value` (`NR` = not
reported, a list as `a; b`, a boolean as yes / no). Checking: `check` = `correct`, or `wrong`
and the right value in `value`. Adjudication: `check` = the name of the reviewer (or `ai`) who
is right, or `value` and the right value.

## Settings

All settings and their defaults are in [`src/lit_review/defaults.toml`](src/lit_review/defaults.toml);
`review.toml` only needs what you change. The main ones:

| Setting | Default | Meaning |
| --- | --- | --- |
| `stages.<stage>.calibration.round_size` | 25 (abstract), 10 (full text) | papers per calibration round |
| `stages.<stage>.calibration.min_rounds` | 2 | rounds before the gate can open |
| `stages.<stage>.calibration.kappa_threshold` / `agreement_threshold` | 0.80 / 0.75 | per round |
| `stages.<stage>.calibration.gate_on` | `latest` | `latest`: the latest round must pass; `pooled`: all rounds together |
| `stages.<stage>.validation.size` | 100 / 80 | validation papers |
| `stages.<stage>.validation.kappa_threshold` / `min_sensitivity` | 0.80 / 0.95 | AI vs human consensus |
| `stages.<stage>.screening.human_policy` | `ai_as_second_reviewer` | see below |
| `stages.fulltext.screening.require_reasons` | `["exclude"]` | decisions that need criteria |

Human policies for the full run:

| Policy | Who decides each record |
| --- | --- |
| `ai_as_second_reviewer` | One reviewer screens every record blind; the AI is the second assessor; disagreements go to the adjudicator. |
| `dual_human` | Two reviewers screen every record; the AI assists. |
| `ai_plus_uncertain` | The AI decides; its `unsure` records go to one reviewer; `audit_fraction` of its excludes are re-checked. Listed as a deviation. |

When both reviewers give every paper of a round the same label, κ cannot be computed; the
round counts as passing the κ threshold and is reported as "κ undefined (100% agreement)".

## Implementations

The built-in implementations are the defaults (`[implementations]` in
[`defaults.toml`](src/lit_review/defaults.toml), code in `src/lit_review/impl/`):

| Part | Built in |
| --- | --- |
| `search_importer` | RIS (Embase, Web of Science, IEEE, ACM, arXiv exports), PubMed MEDLINE (.txt / .nbib), BibTeX |
| `dedup` | same id, PMID, or DOI with a similar title, or the same normalised title |
| `retrievers` | Europe PMC open-access JATS (PMCID, looked up from the PMID or DOI) |
| `parsers` | PDF (text per page, no layout), JATS XML, HTML |
| `classifier` | reviewer A and B, one reconsideration, a judge; not confident = `unsure` |
| `extractor` | extractor A and B per field, a judge on disagreement |

The classifier and extractor call OpenRouter: set `OPENROUTER_API_KEY` (see `.env.example`) and, to change models,
`[llm.models]` in review.toml (names from LitKit's model registry). `[llm.strategy] screening = "single"`
(or `extraction = "single"`, each on its own) uses one model (`screening.reviewer_a`,
`extraction.extractor_a`) in place of A, B and a judge;
its `unsure` or low-confidence answers go to a person. To use your own part, name a
Python function (`module:function`) that gets the settings and returns the object:

```toml
[implementations]
classifier = "my_review.impl:classifier"            # a LitKit Classifier
```

The validation gate is tied to the classifier and its models: change either and `screen run`
refuses until it is validated again.

## Project folder

```
my-review/
├── review.toml          settings that differ from the defaults
├── protocol/            protocol.md, criteria.md, extraction_form.md
├── sheets/outbox/       sheets for the reviewers;  sheets/inbox/ for the returned ones
├── data/                everything the pipeline stores (JSONL); do not edit by hand
├── reports/             HTML reports (litreview report)
├── results/             every step as CSV, start to end (litreview export)
├── runs/llm_calls.jsonl model calls and their cost
└── audit.jsonl          one line per command that changed data
```

## The 2026 Agentic AI review

```bash
uv run python scripts/import_agentic_2026.py "<2026 - Agentic AI Evaluation Review>" ai2026
uv run litreview --project ai2026 status
```

This imports the review as it was done (searches, screening, retrieval, and the extraction with
the reviewers' checks) and shows where it stands and what deviated from the guidelines. Nothing
is rerun: the 2026 AI outputs are imported as LitReview records. What it reproduces and what not: [docs/WORKFLOW.md §9](docs/WORKFLOW.md).

## Tests

```bash
uv run pytest                                     # fake implementations, no network
LITREVIEW_REGRESSION_DATA="<2026 folder>" uv run pytest tests/test_regression_*.py
uv run ruff check src tests scripts
```

The whole window, end to end: `scripts/gui_test/run.py` creates a new scoping review and runs every
stage by clicking through the page (Playwright), with the real models (an OpenRouter key must be
set) and simulated reviewers (`people.py`) who answer with the decisions of the 2026 review. Its
input is a kit made from the 2026 folder by a local script that is not in the repository.

```bash
uv run --with playwright python scripts/gui_test/run.py <kit> --name gui-test
# once: uv run --with playwright playwright install chromium (or --chromium <path>)
```
