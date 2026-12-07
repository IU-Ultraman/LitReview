# LitReview

A command line and a browser window for running a scoping or systematic review the way
PRISMA 2020, PRISMA-ScR and the JBI Manual ask: a locked protocol, searches in rounds, calibration of two human reviewers,
validation of the AI against them, screening with a human policy, adjudication, and the
counts and deviations to report. Built on [LitKit](https://github.com/IU-Ultraman/LitKit).

**Authors:** Zhaohui Wang (zw91@iu.edu), Yu Huang (yh60@iu.edu)

**What it covers.** The protocol with AI-drafted screening prompts; search rounds (RIS, PubMed
MEDLINE, BibTeX and CSV import; PubMed, Europe PMC and arXiv through their APIs) and
deduplication; abstract and full-text screening (calibration, optional validation, the three
human policies, adjudication); full-text retrieval (Europe PMC open access, PDFs saved by paper
number) and parsing (PDF, JATS XML, HTML); data extraction (form, pilot, AI run, checking of
every record); critical appraisal; the results tables, and for systematic reviews effect data,
meta-analysis and GRADE; HTML reports with the PRISMA flow diagram; and the browser window. A
whole scoping review can be run end to end through the window as a test (`scripts/gui_test/`).

## Documentation

| Document | For whom | What it covers |
| --- | --- | --- |
| [docs/GUIDE.md](docs/GUIDE.md) | the operator, in the browser window | a whole scoping review step by step, with screenshots: settings, protocol and prompts, searches, screening, full texts, charting, reports |
| [docs/CLI_GUIDE.md](docs/CLI_GUIDE.md) | the operator, on the command line, and the team | the same review with the `litreview` commands, who does what (operator, reviewers, adjudicator), and common situations |
| [docs/WORKFLOW.md](docs/WORKFLOW.md) | anyone checking the method | the stages, gates and rules (R1–R15) and the reason for each, from PRISMA 2020, PRISMA-ScR and the JBI Manual |
| [docs/DESIGN.md](docs/DESIGN.md) | developers | how the steps use LitKit: entry points, implementations, data, human review |
| [docs/API.md](docs/API.md) | developers | the Python functions behind the commands, the packages, the built-in implementations, the tests |

This README covers installing, every command in order, the sheets, the settings and the project
folder.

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
button, grouped by task; a button that cannot be used yet is grey and says why. Each button asks
for what it needs (search strategy, round, ...) and runs the same `litreview` command, its output
in the log at the bottom. Files come from fixed folders of the project (`searches/`,
`fulltexts/`, `sheets/inbox/`), so nothing is picked in a dialog; the protocol, the prompts, the
form and `review.toml` are edited in the page. The toolbar imports returned sheets, opens the
sheets to send, makes the reports and exports the results; Settings holds the review settings
and the AI key.

Step by step, with screenshots of a whole review: [docs/GUIDE.md](docs/GUIDE.md).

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

Then edit two files:

- **review.toml**: the names in `reviewers` (at least two) and `adjudicator` (the third person
  who settles disagreements), and `registration` if the protocol is registered. Any other
  setting you change from the defaults is listed as a deviation.
- **protocol/protocol.md**: the protocol (question, PCC or PICO, sources, planned methods).

With `[protocol] prompts = "ai"` (the default) the AI drafts the two screening prompts
(`protocol/prompts/abstract.md`, `fulltext.md`: the criteria I1.., E1.., FT1.., decision rules and
examples) from `protocol.md`; read and edit them, then lock (`prompts = "manual"`: write them
yourself from the templates). The AI key: `OPENROUTER_API_KEY` in the environment or a `.env`, or
the GUI's Review settings (kept in `~/.config/litreview/keys.env`, never in the project).

```bash
litreview protocol draft-prompts         # model: [llm.models] "protocol.prompts"; earlier prompts go to protocol/prompts/previous/
litreview protocol lock
```

How the AI writes the prompts is in `protocol/prompts/drafting.md` (written with the default
instructions the first time); edit it to change them. Drafting again after the lock works too;
the new prompts count once the protocol is amended.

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
disagreements; if the criteria need changing, `protocol amend`, then draw a new round. A last
round smaller than `round_size` (the records ran out) is judged pooled with the earlier rounds.
When the rounds have drawn every record (a review smaller than the rounds), the stage is final on
the reviewers' decisions and needs no AI run.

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

Every paper has a number, given at deduplication (`data/numbers.json`); full texts found by hand
are saved under it.

```bash
litreview fulltext retrieve                     # tries the configured retrievers (open access)
litreview fulltext list                         # fulltexts/to-find.csv: number, file name, title, DOI, link
# save each full text in fulltexts/ as <number>.pdf (or .xml, .html), then:
litreview fulltext upload-folder                # every file in fulltexts/, matched by number
litreview fulltext unavailable 24 37 --reason other --note "abstract only"   # or cannot-download,
                                                # no-identifier, withdrawn, not-in-language
litreview fulltext parse
```

`status` lists the full texts still to find, by number.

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
when both the reviewers' agreement and the AI's agreement with their consensus reach 80% over
all its values (`stages.extraction.pilot`; the fields below 80% are listed); a free-text field
only has to agree on reported vs not reported. After `max_rounds` failed rounds the form must be
made clearer and confirmed again. The final values are `data/extraction/table.csv`, one row per
study.

Every AI value comes with a quote from the paper, and a quote may join several passages. A value
whose quote is not found in the text is kept for the checker, marked `[quote not found in the
text]` on the checking sheet; with `[stages.extraction.run] require_quotes = true` it counts as
not reported instead (LitKit's evidence rule), and the checker enters it.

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
| `stages.<stage>.validation.required` | `false` | `true`: the full run waits for a passed validation |
| `protocol.prompts` | `ai` | `ai`: the AI drafts the screening prompts from protocol.md; `manual`: you write them |
| `stages.extraction.pilot.size` / `field_agreement_threshold` / `max_rounds` | 3 / 0.80 / 3 | the charting pilot |
| `stages.extraction.run.verification` | `every_record` | or `sample` (`sample_fraction`) |
| `stages.extraction.run.require_quotes` | `false` | `true`: an AI value counts only with its quote found in the paper |
| `llm.strategy.<task>` | `single` | per task (abstract, fulltext, extraction): one model, or `dual`: two and a judge |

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
| `search_importer` | RIS (Embase, Web of Science, IEEE, ACM, arXiv exports), PubMed MEDLINE (.txt / .nbib), BibTeX, CSV |
| `searchers` | PubMed, Europe PMC and arXiv through their APIs (`litreview search run`) |
| `dedup` | same id, PMID, or DOI with a similar title, or the same normalised title |
| `retrievers` | Europe PMC open-access JATS (PMCID, looked up from the PMID or DOI) |
| `parsers` | PDF (text per page, no layout), JATS XML, HTML |
| `classifier` | one model (default), or reviewer A and B, one reconsideration and a judge; not confident = `unsure` |
| `extractor` | one model (default), or extractor A and B per field and a judge on disagreement |

The classifier and extractor call OpenRouter: set the key in the window's Settings, or
`OPENROUTER_API_KEY` in the environment or a `.env` (see `.env.example`). Models are in
`[llm.models]` (names from LitKit's model registry; by default Claude Haiku 4.5, with Gemini 2.5
Flash as model B and Claude Sonnet 4.6 as the judge under `dual`; Sonnet 4.6 also drafts the
prompts). `[llm.strategy]` sets each task (`abstract`, `fulltext`,
`extraction`) to `single`, one model whose `unsure` or low-confidence answers go to a person, or
`dual`, models A and B with a judge. To use your own part, name a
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
├── protocol/            protocol.md, prompts/ (abstract.md, fulltext.md, drafting.md), extraction_form.md
├── searches/            database exports to import (then searches/imported/)
├── fulltexts/           full texts found by hand, as <number>.pdf; to-find.csv
├── sheets/outbox/       sheets for the reviewers;  sheets/inbox/ for the returned ones
├── data/                everything the pipeline stores (JSONL); do not edit by hand
├── reports/             HTML reports (litreview report)
├── results/             every step as CSV, start to end (litreview export)
├── runs/llm_calls.jsonl model calls and their cost
└── audit.jsonl          one line per command that changed data
```

## Tests

```bash
uv run pytest                                     # fake implementations, no network
LITREVIEW_REGRESSION_DATA="<data folder>" uv run pytest tests/test_regression_*.py   # needs data outside the repository
uv run ruff check src tests scripts
```

The whole window, end to end: `scripts/gui_test/run.py` creates a new scoping review and runs every
stage by clicking through the page (Playwright), with the real models (an OpenRouter key must be
set) and simulated reviewers (`people.py`) who answer with a set of known decisions. Its input
(exports, PDFs, protocol, form and those decisions) is a kit made by a local script that is not in
the repository.

```bash
uv run --with playwright python scripts/gui_test/run.py <kit> --name gui-test
# once: uv run --with playwright playwright install chromium (or --chromium <path>)
```
