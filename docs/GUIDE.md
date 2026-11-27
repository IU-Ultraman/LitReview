# Guide: running our scoping review with LitReview

This guide walks through a scoping review from start to finish with LitReview, following how
our team splits the work (the 2026 Agentic AI review followed this process). Every command is
explained in [README.md](../README.md); the reason behind each rule is in
[WORKFLOW.md](WORKFLOW.md).

中文版：[GUIDE.zh.md](GUIDE.zh.md)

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

AI screening and extraction call models through OpenRouter. Put the key in the environment or
in a `.env` file in the project folder or above it, and **never commit it**:

```bash
cp .env.example ~/Dropbox/reviews/.env    # then fill in the key
```

Model calls, with their cost, are logged to `runs/llm_calls.jsonl` in the project folder (or
to the file `LITKIT_LLM_LOG` names). There is no spending cap yet: the first time with a real model, run the validation set
(about 100 papers), look at the cost, then run everything.

**Choosing models**: in `review.toml`, only what changes:

```toml
[llm.strategy]           # screening and extraction, each on its own
screening = "dual"       # dual: models A and B, a judge when they disagree or are unsure (default)
extraction = "single"    # single: one model (reviewer_a / extractor_a), cheaper; its unsure or
                         #         low-confidence answers go to a person
[llm.models]
"screening.reviewer_a" = "claude_haiku_4_5"
"screening.reviewer_b" = "gpt_5_mini"
```

Model names come from LitKit's model registry. After changing the screening strategy or a screening
model, run `validate run-ai` again; after changing extraction's, pilot again. The older
`[llm] strategy = "dual"` (one value for both) still works.

## 2. The whole process

| # | Stage | Operator runs | Reviewers | PRISMA item |
| --- | --- | --- | --- | --- |
| 1 | Project and protocol | `init`, `protocol lock` | agree on the criteria | protocol, registration |
| 2 | Searches | `search add` (once per database), `dedup` | — | search strategy, records identified |
| 3 | Abstract calibration | `calibrate new abstract` | A and B screen the same 25, blind | screening methods |
| 4 | Abstract validation | `validate new abstract`, `validate run-ai abstract` | A and B screen 100, blind | use and validation of AI |
| 5 | Abstract screening | `screen run abstract`, `screen export abstract` | A screens all, blind; disagreements to the adjudicator | records screened and excluded |
| 6 | Full-text retrieval | `fulltext retrieve`, `upload`, `unavailable`, `parse` | help find full texts | reports not retrieved, by reason |
| 7 | Full-text calibration, validation, screening | as 3–5 with `fulltext` | cite the criterion of each exclusion | full-text exclusions, by reason |
| 8 | Data extraction | `form confirm`, `extract ...` | pilot on 3 studies; check every AI record | data collection |
| 9 | Risk of bias (systematic) | `appraise export`, `appraise adjudicate` | appraise every study on every domain, blind | risk of bias (11) |
| 10 | Meta-analysis, certainty (systematic) | `effects ...`, `certainty ...` | chart the effect data; rate GRADE | synthesis, certainty (12-15) |
| 11 | Writing up | `report`, `export` | check the Methods and Results text | flow diagram, Methods, Results |

Everything below can also be done in the window, `litreview gui` (a page in the browser; README:
"The window"): the
stages, their next step and every action as buttons; the commands are shown here because the
window runs exactly these.

Whenever unsure what to do next:

```bash
litreview status      # every stage: where it stands, whom it waits for, deviations, the next command
```

## 3. Step by step

### 3.1 Create the project, lock the protocol

```bash
litreview init agentic-ai-2027 --type scoping     # in reviews/agentic-ai-2027 of the LitReview folder
# or anywhere: litreview init ~/Dropbox/reviews/agentic-ai-2027 --type scoping
cd reviews/agentic-ai-2027                        # or: litreview --project agentic-ai-2027 <command>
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

Edit three files:

- `review.toml`: only what differs from the defaults. At least:

  ```toml
  [review]
  reviewers = ["Zhaohui", "Qinglin"]
  adjudicator = "Yu"
  [protocol]
  registration = "OSF: 10.17605/OSF.IO/XXXXX"   # empty if not registered (a deviation)
  ```

- `protocol/protocol.md`: the protocol (question, PCC, databases, methods).
- `protocol/criteria.md`: the eligibility criteria in a fixed form: `## Question`,
  `## Inclusion` (numbered I1, I2, ...), `## Exclusion` (E1, ...), and optionally
  `## Full-text exclusion` (FT1, ..., full-text stage only).

Then lock it:

```bash
litreview protocol lock
```

Screening cannot start before the lock. To change the criteria later:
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
ACM, ...): search on the website, export as RIS, PubMed MEDLINE (.txt), BibTeX or CSV, and import
each file once, with the query copied **exactly**:

```bash
litreview search add exports/embase.ris --round 1 --source Embase           --date 2027-01-10 --query "..."
litreview search add exports/wos.ris    --round 1 --source "Web of Science" --date 2027-01-10 --query "..."
```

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

An update search is `--round 2` with the same commands. Only the new records are screened; with
unchanged criteria and classifier, the earlier calibration and validation still hold.

### 3.3 Title and abstract screening

**a. Calibration** (JBI: the two agree well enough on the same random 25 before screening):

```bash
litreview calibrate new abstract
```

Two sheets appear in `sheets/outbox/`: `abstract-calibration-1-Zhaohui.csv` and
`abstract-calibration-1-Qinglin.csv`. The operator sends each to its reviewer; they fill them
**independently** (no discussion, no AI output shown) and put them in `sheets/inbox/`:

```bash
litreview import sheets/inbox/abstract-calibration-1-*.csv
litreview adjudicate abstract                       # if they disagree: a sheet for the adjudicator
litreview import sheets/inbox/abstract-adjudication-01.csv
```

`status` shows the round's κ and agreement. The latest round must reach κ ≥ 0.80 and 75%
agreement, after at least two rounds. If it fails: discuss the disagreements, `protocol amend` if
the criteria need it, then `calibrate new abstract` again.

**b. Validation** (the AI against the reviewers' consensus, before the full run):

```bash
litreview validate new abstract                     # 100 new papers; both reviewers screen them blind
litreview import sheets/inbox/abstract-validation-1-*.csv
litreview adjudicate abstract                       # disagreements to the adjudicator, then import
litreview validate run-ai abstract                  # the AI screens the same 100; prints κ, sensitivity, specificity
```

It passes at κ ≥ 0.80 and sensitivity ≥ 0.95. If not, change the prompt or the models and run
`validate run-ai abstract` again. A changed model or prompt must pass validation again.

**c. Full run** (default: the AI is the second reviewer):

```bash
litreview screen run abstract                       # the AI screens every record; refuses unless a and b passed
litreview screen export abstract                    # sheets: reviewer A screens every record blind
litreview import sheets/inbox/abstract-screening-01-*.csv
litreview adjudicate abstract                       # person vs AI disagreements and AI unsure, to the adjudicator
litreview import sheets/inbox/abstract-adjudication-02.csv
```

Done when `status` shows `✔ abstract`.

### 3.4 Full-text retrieval

```bash
litreview fulltext retrieve                         # open-access full texts from Europe PMC first
litreview status                                    # lists the papers to find by hand
litreview fulltext upload M00123 ~/Downloads/paper.pdf
litreview fulltext unavailable M00456 --reason cannot-download
litreview fulltext parse
```

Reasons: `cannot-download`, `no-identifier`, `withdrawn`, `not-in-language`, `other` (with
`--note "..."`). They appear in the PRISMA flow diagram.

### 3.5 Full-text screening

The same three steps with `fulltext` in place of `abstract`: 10 papers per calibration round,
80 for validation. Every full-text exclusion needs a criterion (e.g. `E2` or `FT3`), from a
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
litreview import sheets/inbox/extraction-pilot-1-*.csv
litreview extract pilot run-ai            # the AI charts the same 3
litreview extract adjudicate              # reviewer disagreements to the adjudicator, then import
litreview extract run                     # after the pilot passed: the AI charts every included study
litreview extract export                  # sheets: a reviewer checks every AI record
litreview import sheets/inbox/extraction-verification-01-*.csv
litreview extract adjudicate              # corrections to the adjudicator, then import
```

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
litreview import sheets/inbox/appraisal-judgment-01-*.csv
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
litreview import sheets/inbox/effects-judgment-01-*.csv
litreview effects adjudicate     # numbers the two charted differently
litreview certainty export       # GRADE per outcome: risk of bias, inconsistency, indirectness, imprecision,
                                 # publication bias (and the upgrades for observational evidence)
litreview import sheets/inbox/certainty-judgment-01-*.csv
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
| The criteria must change | `litreview protocol amend --reason "..."`, then calibrate and validate again as `status` says |
| Update search half a year later | `search add ... --round 2`, `dedup`, then `screen run` and `screen export` |
| Calibration keeps failing | discuss, clarify the criteria (`protocol amend`), `calibrate new` |
| A gate failed but the step must run | add `--force`; it is recorded as a deviation and shown in the reports |
| New model or prompt | `validate run-ai` again; `screen run` refuses until it passes |
| A full text cannot be found | `fulltext unavailable <id> --reason ...` |
| Who did what, when | `audit.jsonl`: one line per command that changed data |

## 6. Continuing the 2026 Agentic AI review

```bash
uv run python scripts/import_agentic_2026.py "<2026 - Agentic AI Evaluation Review folder>" ai2026
litreview --project ai2026 status
```

`status` then lists the remaining work, roughly:

1. `litreview adjudicate abstract`: the two abstract calibration disagreements never resolved
   (M00016, M00028).
2. `litreview adjudicate fulltext`: the full-text calibration disagreement (M00095).
3. The round-2 UNSURE sheets sent again in `sheets/outbox/` (`fulltext-screening-01-ai-Zhaohui.csv`
   and `...-Qinglin.csv`, 45 papers each): the returned sheets are not in the folder; have the
   same reviewers fill them, or copy in the decisions from the originals if found.
4. `litreview extract run`: 208 included studies have no extraction yet (needs the API key).
   Then `extract export` to have the records of Xuguang's and Yuhang's papers that were not
   checked in 2026 checked.
5. The deviation list: fix or justify each. WORKFLOW.md §9 lists which 2026 numbers reproduce
   and which do not.

## 7. Not there yet

- Network meta-analysis, subgroup analysis and meta-regression.
- Searching databases through their APIs (for now: search on the website, export, import).
- A cap on LLM spending.
- The classifier and extractor are tested with scripted replies only: check them on a
  validation set the first time they run on a real model.
