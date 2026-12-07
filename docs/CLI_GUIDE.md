# Command-line guide: running our scoping review with LitReview

This guide walks through a scoping review from start to finish with LitReview, following how
our team splits the work. Every command is
explained in [README.md](../README.md); the reason behind each rule is in
[WORKFLOW.md](WORKFLOW.md).

## 0. Roles

| Role | Who (example) | Does |
| --- | --- | --- |
| Operator | one person, e.g. Zhaohui | the only one who runs `litreview`: imports searches, draws samples, sends and collects sheets, makes reports |
| Reviewers A and B | Zhaohui, Qinglin | fill CSV sheets: calibration, validation, screening, extraction pilot, checking |
| Adjudicator | a third person, e.g. Yu | fills only adjudication sheets: disagreements, and corrections of AI output |

The operator may also be a reviewer, but then fills only their own sheet like everyone else.
The project is one folder in a place everyone can reach (e.g. Dropbox). **Only the operator
runs commands**, one at a time; the others only put filled sheets into `sheets/inbox/`.

## 1. One-time setup (operator)

```bash
git clone https://github.com/IU-Ultraman/LitReview && cd LitReview
uv sync
source .venv/bin/activate          # litreview then works from any folder
```

The AI steps (drafting the screening prompts, screening, extraction) call models through
OpenRouter. Give the key once in the window's Settings (`litreview gui`; it is kept in
`~/.config/litreview/keys.env`, never in the project folder), or put `OPENROUTER_API_KEY` in the
environment or in a `.env` file in the folder the command runs in or above it, and **never commit
it**. A key in the environment comes first, then the one saved in Settings, then `.env`:

```bash
cp .env.example ~/Dropbox/reviews/.env    # then fill in the key
```

Model calls, with their cost, are logged to `runs/llm_calls.jsonl` in the project folder (or
to the file `LITKIT_LLM_LOG` names). There is no spending cap: the first time with a real model,
try a small step (the validation set, or the charting pilot), look at the cost, then run everything.

**Choosing models**: in `review.toml`, only what changes:

```toml
[llm.strategy]           # per task: abstract, fulltext, extraction; default single for each
abstract = "dual"        # dual: models A and B; when they disagree or either is unsure, each
                         #       reconsiders with the other's reasoning, then a judge
extraction = "single"    # single: one model (reviewer_a / extractor_a); what it is unsure about
                         #         goes to a person
[llm.models]
"screening.reviewer_a" = "claude_haiku_4_5"    # "screening.*" serves both screening stages;
"fulltext.reviewer_a" = "claude_sonnet_4_6"    # "abstract.*" / "fulltext.*" override it
```

Model names come from LitKit's model registry; the defaults are in `[llm.models]` of
`src/lit_review/defaults.toml`. After changing a screening stage's strategy or model, run
`validate run-ai` again if that stage has a validation set; after changing extraction's, pilot
again. `[llm] strategy = "dual"` (one value) sets all three tasks at once.

## 2. The whole process

| # | Stage | Operator runs | Reviewers | PRISMA item |
| --- | --- | --- | --- | --- |
| 1 | Project and protocol | `init`, `protocol draft-prompts`, `protocol lock` | read and edit the screening prompts | protocol, registration |
| 2 | Searches | `search add` (once per database), `dedup` | — | search strategy, records identified |
| 3 | Abstract calibration | `calibrate new abstract` | A and B screen the same 25, blind | screening methods |
| 4 | Abstract validation (optional) | `validate new abstract`, `validate run-ai abstract` | A and B screen 100, blind | use and validation of AI |
| 5 | Abstract screening | `screen run abstract`, `screen export abstract` | each record screened by one of them, blind; disagreements to the adjudicator | records screened and excluded |
| 6 | Full-text retrieval | `fulltext retrieve`, `list`, `upload-folder`, `unavailable`, `parse` | find the missing full texts | reports not retrieved, by reason |
| 7 | Full-text calibration, validation, screening | as 3–5 with `fulltext` | cite the criterion of each exclusion | full-text exclusions, by reason |
| 8 | Data extraction | `form confirm`, `extract ...` | pilot on 3 studies; check every AI record | data collection |
| 9 | Risk of bias (systematic) | `appraise export`, `appraise adjudicate` | appraise every study on every domain, blind | risk of bias (11) |
| 10 | Meta-analysis, certainty (systematic) | `effects ...`, `certainty ...` | chart the effect data; rate GRADE | synthesis, certainty (12-15) |
| 11 | Writing up | `report`, `export` | check the Methods and Results text | flow diagram, Methods, Results |

Everything below can also be done in the window, `litreview gui` (a page in the browser; step by
step with screenshots in [GUIDE.md](GUIDE.md)): the
stages, their next step and every action as buttons; the commands are shown here because the
window runs exactly these.

Whenever unsure what to do next:

```bash
litreview status      # every stage: where it stands, whom it waits for, deviations, the next command
```

## 3. Step by step

### 3.1 Create the project, lock the protocol

```bash
litreview init my-review --type scoping     # in reviews/my-review of the LitReview folder
# or anywhere: litreview init ~/Dropbox/reviews/my-review --type scoping
cd reviews/my-review                        # or: litreview --project my-review <command>
```

**Choose the type of review first** (`--type`; asked in the terminal if left out; the GUI's New
project window asks too):

| | Scoping `scoping` | Systematic `systematic` |
| --- | --- | --- |
| For | mapping the evidence on a broad question (JBI) | answering a focused question |
| Reported with | PRISMA-ScR | PRISMA 2020 |
| Protocol template | PCC and the PRISMA-ScR sections | PICO, risk of bias, meta-analysis, GRADE |
| Stages | up to data charting; critical appraisal optional | adds risk of bias, effect data and meta-analysis, GRADE |

`status` and the window list only the stages of that type of review, named as in it (data
charting in a scoping review, data extraction in a systematic one).

Edit these files:

- `review.toml`: only what differs from the defaults. At least:

  ```toml
  [review]
  reviewers = ["Zhaohui", "Qinglin"]
  adjudicator = "Yu"
  [protocol]
  registration = "OSF: 10.17605/OSF.IO/XXXXX"   # empty if not registered (a deviation)
  ```

- `protocol/protocol.md`: the protocol (question, PCC, databases, methods).
- The two screening prompts, which hold the eligibility criteria: `protocol/prompts/abstract.md`
  (title and abstract) and `protocol/prompts/fulltext.md` (full text). Each criterion starts a
  line with its id: inclusion `I1.`, `I2.`, ..., exclusion `E1.`, ..., and full-text-only
  exclusions `FT1.`, ... (in `fulltext.md` only). Both prompts have the same I and E ids.

With `[protocol] prompts = "ai"` (the default) the AI drafts both prompts from `protocol.md`;
the team then reads and edits them before the lock:

```bash
litreview protocol draft-prompts    # writes protocol/prompts/abstract.md and fulltext.md
# read and edit both prompts, then:
litreview protocol lock
```

The drafting instructions are in `protocol/prompts/drafting.md` (editable); running
`draft-prompts` again keeps the earlier prompts in `protocol/prompts/previous/`. With
`prompts = "manual"` the team writes both prompts from the templates `init` puts there. A project
with one `protocol/criteria.md` in place of the two prompts uses it for both stages.

Screening cannot start before the lock. To change the protocol or the prompts later:
`litreview protocol amend --reason "why"`. Calibration and validation of the stages it affects
start again, and the amendment appears in the reports.

### 3.2 Searches

**Through the API** (PubMed, Europe PMC, arXiv): LitReview searches the database itself, records
the query, the date limits, the date it ran and the hit count, fetches every record (it refuses
a query with more hits than `--max`, default 10,000), and keeps the raw responses in
`data/searches/<run>/`:

```bash
litreview search run --source pubmed    --round 1 --query '("AI agent"[tiab] OR ...) AND ...' --from 2023-01-01
litreview search run --source europepmc --round 1 --query '...'
litreview search run --source arxiv     --round 1 --query 'abs:"AI agent" AND ...'
```

For PubMed, put `NCBI_EMAIL` (and an `NCBI_API_KEY`, for faster searches) in `.env`.

**Databases without an API** (Embase, Web of Science, Scopus, CINAHL, PsycINFO, Cochrane, IEEE,
ACM, ...): search on the website, export as RIS, PubMed MEDLINE (.txt), BibTeX or CSV, put the
file in the project's `searches/` folder, and import each file once, with the query copied
**exactly**. A bare file name is looked for in `searches/`; once imported, the file moves to
`searches/imported/`:

```bash
litreview search add embase.ris --round 1 --source Embase           --date 2027-01-10 --query "..."
litreview search add wos.ris    --round 1 --source "Web of Science" --date 2027-01-10 --query "..."
```

`--source` defaults to what the export names. A query left out can be given later with
`litreview search strategy <search id> --query "..."` (the id is in `litreview status`).

A CSV needs a header row with `title` and any of `authors` (separated by `;`), `year`, `journal`,
`doi`, `pmid`, `abstract`, `id`: any source can be put into that table.

**Other methods** (PRISMA 2020: citation searching, websites, organisations, experts): import the
records with `--other`, and say in `--query` how they were found. The flow diagram counts them
apart from the databases:

```bash
litreview search add refs.csv --round 1 --source "reference lists" --other "citation searching" \
    --date 2027-02-01 --query "backward citation searching of the included studies"
litreview dedup
```

Deduplication gives every paper a number (1, 2, ...) that never changes; full texts are named
by it. An update search is `--round 2` with the same commands. Only the new records are
screened; with unchanged criteria and classifier, the earlier calibration and validation still
hold.

### 3.3 Title and abstract screening

**a. Calibration** (JBI: the two agree well enough on the same random 25 before screening):

```bash
litreview calibrate new abstract
```

Two sheets appear in `sheets/outbox/`: `abstract-calibration-1-Zhaohui.csv` and
`abstract-calibration-1-Qinglin.csv`. The operator sends each to its reviewer; they fill them
**independently** (no discussion, no AI output shown) and put them in `sheets/inbox/`:

```bash
litreview import                                    # every sheet in sheets/inbox/; imported ones move to sheets/imported/
litreview adjudicate abstract                       # if they disagree: a sheet for the adjudicator
litreview import                                    # the adjudicator's sheet, once it is in sheets/inbox/
```

`status` shows the round's κ and agreement. The latest round must reach κ ≥ 0.80 and 75%
agreement, after at least two rounds. If it fails: discuss the disagreements, `protocol amend` if
the criteria need it, then `calibrate new abstract` again. A round where both reviewers gave every
paper the same label has no κ and passes the κ threshold; a last round smaller than the round size
(the records ran out) is judged pooled with the earlier rounds. When the rounds have drawn every
record, the stage is final on the reviewers' decisions, with no AI run.

**b. Validation, optional** (the AI against the reviewers' consensus, before the full run). By
default it is optional (`[stages.abstract.validation] required = false`): the full run does not
wait for it, and `status` shows its result when there is one. With `required = true` the full run
waits until it passes.

```bash
litreview validate new abstract                     # 100 new papers; both reviewers screen them blind
litreview import
litreview adjudicate abstract                       # disagreements to the adjudicator, then import
litreview validate run-ai abstract                  # the AI screens the same 100; prints κ, sensitivity, specificity
```

It passes at κ ≥ 0.80 and sensitivity ≥ 0.95. If not, change the prompt or the models and run
`validate run-ai abstract` again. Once a stage has passed validation, a changed model or prompt
must pass it again.

**c. Full run** (default: the AI is the second reviewer):

```bash
litreview screen run abstract                       # the AI screens every record; refuses unless a passed (and b, if required)
litreview screen export abstract                    # sheets: each record to one reviewer, blind, shared between A and B
litreview import
litreview adjudicate abstract                       # person vs AI disagreements and AI unsure, to the adjudicator
litreview import
```

Done when `status` shows `✔ abstract`.

### 3.4 Full-text retrieval

```bash
litreview fulltext retrieve                         # open-access full texts from Europe PMC
litreview fulltext list                             # writes fulltexts/to-find.csv: the papers still to find
# save each as fulltexts/<number>.pdf, e.g. fulltexts/12.pdf, then:
litreview fulltext upload-folder                    # uploads every <number>.pdf in fulltexts/
litreview fulltext unavailable 45 67 --reason cannot-download
litreview fulltext parse
```

`fulltexts/to-find.csv` has one row per paper: its number, the file name to save it as, the
title, year, DOI and a link to look for it. `upload-folder` skips papers that already have a
full text and names files that match no paper. One paper at a time:
`litreview fulltext upload 12 ~/Downloads/paper.pdf` (this also replaces a full text).

`unavailable` takes any number of papers. Reasons: `cannot-download`, `no-identifier`,
`withdrawn`, `not-in-language`, `other` (with `--note "..."`; a note may go with any reason).
They appear in the PRISMA flow diagram.

### 3.5 Full-text screening

The same three steps with `fulltext` in place of `abstract`: 10 papers per calibration round,
80 for the (optional) validation. Every full-text exclusion needs a criterion (e.g. `E2` or `FT3`), from a
person or the AI.

### 3.6 Data extraction

```bash
litreview form confirm          # the first time, writes a template to protocol/extraction_form.md
```

Edit `protocol/extraction_form.md`, one row per field:

```markdown
| Field | Type | Description |
| --- | --- | --- |
| study_design | category: benchmark \| retrospective \| prospective \| other | Study design, pick one |
| clinical_domain | list | Clinical domains, any number |
| dataset_size_total | number | Cases evaluated in total |
| study_aim | text | The study aim, verbatim |
```

```bash
litreview form confirm                    # locks the form (a later change is a new version)
litreview extract pilot new               # pilot: both reviewers chart the same 3 studies, blind
litreview import
litreview extract pilot run-ai            # the AI charts the same 3
litreview extract adjudicate              # reviewer disagreements to the adjudicator, then import
litreview extract run                     # after the pilot passed: the AI charts every included study
litreview extract export                  # sheets: a reviewer checks every AI record
litreview import
litreview extract adjudicate              # corrections to the adjudicator, then import
```

The pilot passes when both the reviewers' agreement with each other and the AI's agreement with
their consensus reach 0.80, over all the pilot's values. After 3 failed rounds the form must be
revised (`form confirm` again).

An AI value whose quote is not found in the paper's text is kept for the checker
(`[stages.extraction.run] require_quotes = false`, the default); the checking sheet marks it `[quote not found in the text]` in the `evidence` column. With
`require_quotes = true` such a value counts as not reported.

The final values are `data/extraction/table.csv`: one row per study, one column per field.

### 3.7 Risk of bias (systematic reviews)

Systematic reviews only (`type = "systematic"`); name the tool in `[stages.appraisal] tool = "RoB 2"`
for the Methods text. Scoping reviews do not appraise (PRISMA-ScR item 12 lists it as optional; a
team that does can set `[stages.appraisal] enabled = true` in review.toml).

```bash
litreview appraise export        # the first time, writes a RoB 2 template to protocol/appraisal_tool.md
```

Edit `protocol/appraisal_tool.md` to the protocol's tool (RoB 2, ROBINS-I, a JBI checklist, ...),
one domain per row, the judgements from best to worst:

```markdown
| Domain | Question | Judgements |
| --- | --- | --- |
| D1 Randomisation | Bias arising from the randomisation process? | low \| some concerns \| high |
```

```bash
litreview appraise export        # one sheet per reviewer: every study x domain, blind
litreview import
litreview appraise adjudicate    # disagreements to the adjudicator, then import
```

A study's overall judgement is its worst domain. Results: `reports/appraisal.html`,
`results/11-appraisal/`.

### 3.8 Meta-analysis and certainty of evidence (systematic reviews)

List the outcomes in `protocol/outcomes.md` (the first `litreview effects export` writes a
template):

```markdown
| Outcome | Measure | Design | Description |
| --- | --- | --- | --- |
| mortality | RR | rct | All-cause mortality at 30 days |
```

Measures: OR, RR, RD (events and totals per group), MD, SMD (mean, SD, n per group), HR or
ratio (estimate and 95% CI), difference (estimate and 95% CI). Design (rct or observational)
is where GRADE starts.

```bash
litreview effects export         # each reviewer charts every outcome's numbers from every study (NR if not reported)
litreview import
litreview effects adjudicate     # numbers the two charted differently
litreview certainty export       # GRADE per outcome: risk of bias, inconsistency, indirectness, imprecision,
                                 # publication bias (and the upgrades for observational evidence)
litreview import
litreview certainty adjudicate
litreview report                 # reports/meta-analysis.html: forest plots, summary of findings
```

Pooling is inverse-variance random effects (DerSimonian-Laird), with the fixed-effect result,
Q, tau² and I²; Egger's test from 10 studies. Results: `results/12-meta-analysis/`.

### 3.9 Writing up

```bash
litreview report
litreview export      # every step as CSV in results/, for the supplementary material
```

`results/` has one numbered folder per step (00-protocol, 01-identification, 02-deduplication,
03-abstract-screening, 04-fulltext-retrieval, 05-fulltext-screening, 06-extraction, 07-prisma,
08-reports, 09-audit, 10-synthesis); `results/README.md` lists every file and the PRISMA numbers.

**Results (PRISMA-ScR items 18, 20, 21):** `reports/synthesis.html` and `results/10-synthesis/`
hold the characteristics table (one row per included source: first author, year, title,
journal, database and the charted fields), the summary of each field (sources per value with
percentages; median, IQR and range of numbers; reported or not), the sources by year, and a
first draft of the Results paragraph. Choose the fields in `review.toml`:

```toml
[synthesis]
characteristics = ["study_design", "clinical_domain", "task_type"]   # [] = every field
summarize = []                                                       # [] = every non-text field
```

A value still waiting for a person is counted as "awaiting", never as not reported.

**Figures:** `litreview export` also writes `results/figures/`, each figure as PDF (vector), PNG
(300 dpi) and SVG: the PRISMA flow diagram, sources by year, one chart per charted field
(`[synthesis] figures = [...]` picks the fields; default: those summarized), and, when the
review has them, the appraisal traffic-light and summary plots and each outcome's forest plot
(and funnel plot from 10 studies). `reports/synthesis.html` shows the charts too.

Open `reports/status.html`; its navigation leads to every report:

- `prisma.html`: the PRISMA 2020 / PRISMA-ScR flow diagram; marked "Not final" while records
  still wait.
- **"For the Methods section"** at the end of each stage report: a Methods paragraph generated
  from the data (κ, rounds, validation results, who decided what). Check it before use.
- The deviation list at the end of `status.html`: fix each one or justify it in the manuscript.

## 4. Rules for filling sheets (send to the reviewers)

- Fill only your own sheet; its name has your name in it.
- Screening: `decision` is `include` or `exclude`; for an exclusion, `failed_criteria` gives the
  criteria, e.g. `E1` or `E1; FT2` (required at full text); `confidence` may be `high`, `medium`
  or `low`; `notes` is free.
- Extraction pilot: the value in `value`; `NR` if not reported, several values as `a; b`, yes or
  no for a boolean.
- Checking: `check` is `correct`, or `wrong` with the right value in `value`.
- Adjudication: screening uses `decision`; extraction `check` is the name of the person who is
  right (or `ai`), or `value` with the right value.
- Do not change other columns, delete rows or rename the file. A sheet can be filled and
  returned in parts: empty rows are skipped and counted the next time.

When a sheet has a problem, `import` refuses the whole sheet and names every bad row; fix and
import again.

## 5. Common situations

| Situation | What to do |
| --- | --- |
| A reviewer filled half the sheet | import it; `status` shows how many rows are left |
| The criteria must change | edit the prompts, `litreview protocol amend --reason "..."`, then calibrate (and validate) again as `status` says |
| Update search half a year later | `search add ... --round 2`, `dedup`, then `screen run` and `screen export` |
| Calibration keeps failing | discuss, clarify the criteria (`protocol amend`), `calibrate new` |
| A gate failed but the step must run | add `--force`; it is recorded as a deviation and shown in the reports |
| New model or prompt after a passed validation | `validate run-ai` again; `screen run` refuses until it passes |
| A full text cannot be found | `fulltext unavailable <number> ... --reason ...` |
| Who did what, when | `audit.jsonl`: one line per command that changed data |

## 6. Not covered

- Network meta-analysis, subgroup analysis and meta-regression.
- Searching through an API beyond PubMed, Europe PMC and arXiv (other databases: search on the
  website, export, import).
- A cap on LLM spending.
