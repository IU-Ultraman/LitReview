# Workflow: a full PRISMA / JBI review lifecycle

Status: **partly built** (§10 says which steps). Chinese version: [`WORKFLOW.zh.md`](WORKFLOW.zh.md).
Settings and their defaults: [`src/lit_review/defaults.toml`](../src/lit_review/defaults.toml); a
project's `review.toml` holds only the values it changes.

LitReview today runs the machine steps (search, deduplication, classification, retrieval,
parsing, extraction) and sends the model's uncertain outputs to a person. A review needs more:
a protocol, two independent reviewers, a pilot (calibration) before screening, a validated and
reported use of AI, reasons for exclusions, and a flow diagram. This plan adds them as modules
on top of the existing code (see [`DESIGN.md`](DESIGN.md)), with a command line that says which
step comes next. There is no UI.

## 1. Principles

1. **Defaults come from the guidelines, not from past practice.** PRISMA 2020 and PRISMA-ScR say
   what must be reported; the JBI Manual (ch. 10), Cochrane MECIR and the RAISE recommendations
   (endorsed by Cochrane, Campbell, JBI and CEE in 2025) say how the work should be done. Where
   no guideline gives a number, the team sets it; the agreed reliability threshold is
   **κ ≥ 0.80**.
2. **A step that a guideline requires is enforced by the code.** The command refuses to start,
   or a required field cannot be left empty. A requirement that is only about reporting goes
   into a report.
3. **Weaker settings are allowed but visible.** A project may lower a threshold or choose a
   lighter human policy. Every value weaker than the default is listed as a deviation in the
   stage report and on the status page, so it can be justified in the Methods section.
4. **Every stage is a module with the same interface** (§3). Shared parts (sampling, sheets,
   agreement, gates, human policies, adjudication, audit, reports) are written once.
5. **State is derived from the data, never stored separately**, so it cannot drift.

## 2. Requirements and how they are enforced

| # | Requirement | Source | Module | Enforced by |
| --- | --- | --- | --- | --- |
| R1 | A protocol exists before screening; registration reported; amendments with reasons | PRISMA-ScR 5; PRISMA 2020 24 | `protocol` | Screening refuses to start until the protocol is locked; `amend` needs a reason |
| R2 | Eligibility criteria stated and versioned | PRISMA-ScR 6; PRISMA 2020 5 | `protocol` | The criteria hash is stored with every decision |
| R3 | Every database: full search strategy, date, number of records | PRISMA 2020 6–7; PRISMA-S | `identification` | `search add` needs source, query and date |
| R4 | Pilot of the screening by the reviewers before screening starts; start at ≥ 75% agreement | JBI 10.2.6 (25 random titles/abstracts) | `screening.calibration` | Gate: latest round κ ≥ 0.80 **and** agreement ≥ 75%, at least 2 rounds |
| R5 | Calibration disagreements resolved by discussion or a third reviewer | JBI 10.2.6; MECIR C39 | `adjudication` | A round is not finished until every disagreement has a consensus label |
| R6 | At least two independent assessors per record; the process for disagreements defined in advance | MECIR C39 (mandatory at full text); JBI 10.2.6 | `screening` + `policy` | Default policy `ai_as_second_reviewer`; a lighter policy is a reported deviation |
| R7 | Automation tools: how they were used, how validated, records they removed | PRISMA 2020 8 and flow diagram; RAISE | `screening.validation` | Gate: AI vs human consensus κ ≥ 0.80 and sensitivity ≥ 0.95; the full run uses only the validated task and model |
| R8 | Human reviewers independent of the AI where agreement is measured | PRISMA 2020 8; RAISE | `sheets` | Calibration and validation sheets are blind; each judgment records `saw_model_output` |
| R9 | Reports not retrieved, with reasons | PRISMA 2020 flow | `retrieval` | `unavailable` needs a reason code |
| R10 | Full texts excluded, with reasons | PRISMA 2020 flow and 16b | `screening` | A full-text exclude without a criterion cannot be imported |
| R11 | Charting form piloted on two or three sources; one or two reviewers reported | JBI 10.2.7; PRISMA-ScR 10 | `extraction.pilot` | Extraction refuses to start until the form is confirmed and the pilot passes |
| R12 | Data collected by two people, or one extracts and another verifies | MECIR C45–C46; JBI 10.2.7; PRISMA 2020 9 | `extraction.run` | Default: a person verifies every AI record (AI + human = two) |
| R13 | Critical appraisal: optional for scoping reviews, required for systematic reviews | PRISMA-ScR 12; PRISMA 2020 11 | `appraisal` | On when `type = "systematic"`; two reviewers per study |
| R14 | Flow diagram, including updates and automation removals | PRISMA 2020 16a, flow diagram for updated reviews | `reporting` | Generated from the data, split by search round |
| R15 | AI use reported transparently; humans stay responsible | RAISE | `audit`, `reporting` | Every AI run records model, prompt version, cost; every final decision names who made it |

## 3. Module structure

```
lit_review/
├── defaults.toml              every setting and its default
├── core/                      shared, used by every stage
│   ├── config.py              reads review.toml over the defaults, lists deviations from the defaults
│   ├── project.py             the project folder, `init`, and audit.jsonl (one line per command that changes data)
│   ├── sampling.py            seeded draws that never reuse a paper from another sample; reviewer splits
│   ├── sheets.py              registered CSV sheets out (blind or not) and back in
│   ├── agreement.py           % agreement, Cohen's κ with 95% CI, PABAK, 2×2, sensitivity, specificity
│   ├── gates.py               consensus per sample (adjudication included) and the gate verdicts
│   └── policy.py              human policies (§5): who must judge each record, when to adjudicate
├── stages/                    one module per stage, all with the Stage interface (base.py)
│   ├── protocol.py
│   ├── identification.py      search rounds, dedup (uses preparation.py)
│   ├── screening.py           one class, two instances: abstract and full text (uses classification.py)
│   ├── retrieval.py           (uses preparation.py)
│   ├── extraction.py          (uses extraction.py)
│   ├── appraisal.py
│   └── reporting.py
├── reports/                   one HTML template per stage, PRISMA diagram
├── workflow.py                the ordered stage list for the review type; status and next step
└── cli.py
```

The existing `preparation.py`, `classification.py`, `extraction.py`, `review.py` and `store.py`
stay as the machine layer; the stage modules call them.

**Stage interface.** Every stage module implements:

```python
class Stage(Protocol):
    name: str
    def state(self, project) -> StageState            # derived from the data
    def deviations(self, project) -> list[Deviation]  # what it did that is weaker than the defaults
    # to come with the reports: def report(self, project) -> Path
```

`StageState` holds a status (`blocked`, `in-progress`, `waiting-for-people`, `failed`, `done`),
a short message, the actions that move the stage on (the first is the next command), what it
is waiting for (for example a reviewer's sheet) and detail lines (κ per round, counts).
`workflow.py` asks each stage in order; the first one that is not `done` gives the next
command. A stage whose input is not there yet is `blocked`.

**Shared parts, not copies.** `ScreeningStage` is one class with two instances, `abstract` and
`fulltext`; calibration, validation and the full run are its parts, built on the shared `core`
modules (sampling, sheets, agreement, gates, policy). Extraction will reuse the same core
modules for its pilot with a per-field agreement measure, and appraisal with the appraisal
tool's items. A new screening-like stage is a new instance, not new code.

The review type chooses the stage list:

| Type | Stages |
| --- | --- |
| scoping | protocol → identification → abstract → retrieval → fulltext → extraction → reporting (appraisal if enabled) |
| systematic | the same, with appraisal always on |

## 4. Stages

### 4.1 Protocol

`protocol lock` stores protocol.md and criteria.md with their hashes, the date and the
registration id. Nothing after identification can start before the lock. `protocol amend
--reason "..."` stores a new version. The criteria hash changes, so earlier decisions become
stale (LitKit already does this) and the gates of the affected stages have to be passed again.
Earlier rounds stay as history and appear in the report.

### 4.2 Identification

`search add --round N --source <db> --query ... --date ... <file>` per database export. `dedup`
keeps paper ids stable across rounds and marks for each record its first round and whether an
earlier round already had it. A new round only adds records to screen. If the criteria and
the classifier are unchanged, the earlier gates still hold and the reports say they were
reused; otherwise the status asks for calibration or validation again.

### 4.3 Screening (abstract and full text)

**Calibration (R4, R5, R8).** Each round draws `round_size` papers at random from papers in no
earlier sample. Both reviewers screen them on blind sheets. After the round, each disagreement
goes to the reviewers for discussion or to the adjudicator, until every paper has a consensus
label. The round passes when κ ≥ `kappa_threshold` **and** agreement ≥ `agreement_threshold`,
and the gate opens when the latest round passes and there are at least `min_rounds` rounds.
When both reviewers give every paper of a round the same label, κ is undefined (0/0: chance
agreement is also 100%); the round counts as passing the κ threshold, and reports show
"κ undefined (100% agreement)", never 1.0 (team decision, 2026-11-20).
If the round fails, the team discusses the disagreements, amends the criteria if needed, and
starts a new round. Calibration papers keep their consensus labels as final decisions.

**Validation (R7, R8).** The AI screens `size` new papers that both reviewers also screen
blind; disagreements between the reviewers are adjudicated, so every paper has a consensus
label. The calibration consensus papers are scored too. Gate: AI vs consensus κ ≥ threshold and
sensitivity ≥ `min_sensitivity`, with the AI's `unsure` counted as configured (default:
counted as include, because an unsure paper goes on to a person). The report also gives the
other two ways of counting unsure, human vs human κ on the validation set, and the cost.
The gate is bound to the task hash and the classifier signature (models, prompt version):
the full run refuses to start with any other task or classifier.

**Run (R6, R10).** The AI screens every remaining record. People then judge records as the
human policy says (§5). Disagreements go to the adjudicator. A full-text exclusion needs a
criterion, from the AI or from the person. Final decisions use LitKit
`finalize_classification` (adjudication > agreeing reviewers > model).

### 4.4 Retrieval

`fulltext retrieve`, `upload <paper> <pdf>`, `unavailable <paper> --reason <code>`. Reason codes:
`cannot-download`, `no-identifier`, `withdrawn`, `not-in-language`, `other` (with a note).

### 4.5 Extraction (charting)

1. The form is a markdown table in `protocol/extraction_form.md`; `form confirm` locks it.
   Changing a confirmed form makes a new version: the pilot and all records start again.
2. **Pilot (R11)**: the two reviewers chart the same `size` papers blind, and the AI charts them
   too (`extract pilot new`, `extract pilot run-ai`); reviewer disagreements go to the
   adjudicator. The pilot passes when both the reviewers' agreement and the AI's agreement with
   their consensus reach `field_agreement_threshold`; agreement per field is in the report and
   fields below it are listed. A free-text field only has to agree on reported vs not reported
   (its wording is checked in step 3). After a failed round, clarify the field descriptions and
   run another, up to `max_rounds`; then the form must be revised.
3. **Run (R12)**: the AI charts every included study (`extract run`); a reviewer checks every
   AI record (`extract export`), or a sample (a reported deviation). With
   `adjudicate_corrections` (default) every correction goes to the adjudicator. The final values
   are `data/extraction/table.csv`.

### 4.6 Appraisal

Off for scoping reviews unless enabled; on for systematic reviews. Two reviewers per study with
the configured tool, the same calibration part and adjudication.

### 4.7 Reporting

Writes every stage report, the PRISMA flow diagram and the status page (§7).

## 5. Human policies

| Policy | Assessors per record | Compliance |
| --- | --- | --- |
| `ai_as_second_reviewer` (default) | One human screens every record independently, the AI is the second assessor; conflicts to the adjudicator | Two independent assessors (R6), with a validated AI (R7) |
| `dual_human` | Two humans screen every record; the AI only assists or is off | Classic dual screening |
| `ai_plus_uncertain` | The AI alone, except `route_to_human` labels (one human) and an `audit_fraction` sample of AI excludes | **Deviation from R6**: most records have one assessor. The report states it and gives the validated sensitivity and the audit result; acceptable only with a justification in the Methods |

## 6. Command line

`litreview <command> --project <dir>` (argparse, registered in `pyproject.toml`).

```
litreview init <dir> --type scoping|systematic
litreview status                       every stage, what it waits for, deviations, the next command
litreview next                         the next command only
litreview protocol lock | amend --reason "..."
litreview search add --round N --source <db> --query "..." --date YYYY-MM-DD <file>
litreview dedup
litreview calibrate new <stage>            stage = abstract | fulltext
litreview validate new|run-ai <stage>
litreview screen run|export <stage> [--force]
litreview adjudicate <stage>               every unresolved disagreement of the stage, one sheet
litreview import <sheet>...                any returned sheet; the sheet says what it is for
litreview fulltext retrieve | parse | upload <paper> <file> | unavailable <paper> --reason <code> [--note]
litreview form confirm                     protocol/extraction_form.md; a changed form is a new version
litreview extract pilot new|run-ai | run [--force] | export | adjudicate
litreview report [<name>...]
litreview export                           results/: every step as CSV, start to end
litreview appraise export|adjudicate       critical appraisal, two reviewers per study and domain
litreview effects export|adjudicate        systematic: effect data, two reviewers
litreview certainty export|adjudicate      systematic: GRADE per outcome, two reviewers
```

`--force` runs a step whose gate has not passed; it is logged and shown as a deviation. The
audit sample of `ai_plus_uncertain` needs no command: `screen export` picks each AI-only
exclude with probability `audit_fraction` (seeded, so the pick never changes).
Implementations (classifier, search importer, dedup, retrievers, parsers) are named in
`[implementations]` of review.toml as `module:function`.

```
$ litreview status
agentic-ai-eval · scoping · criteria v2 (locked 2026-10-08)
✔ protocol   ✔ identification (round 1: 1,711 → 1,266; round 2: 1,020 → 711)
▶ abstract / calibration round 2: κ 0.77, agreement 95% → failed (needs κ ≥ 0.80)
    disagreements resolved: 1 of 1
next: litreview calibrate new abstract        (round 3, 25 papers)
deviations: none
```

## 7. Reports (HTML)

`litreview report [names]` writes self-contained files under `reports/` (inline CSS and SVG,
light and dark), from the data each time. Every stage report ends with a paragraph for the
Methods section. Built so far: status, prisma, protocol, identification, retrieval, and the
three reports of each screening stage; extraction and appraisal come with their stages.

| Report | Content |
| --- | --- |
| `protocol.html` | Versions, amendments and reasons, registration |
| `identification.html` | Per round × database: strategy, date, records; deduplication |
| `<stage>-calibration.html` | Per round: n, % agreement, κ (95% CI), PABAK, disagreements and their resolution, verdict |
| `<stage>-validation.html` | AI vs consensus: 2×2, κ, sensitivity, specificity, three ways of counting unsure; human vs human; model, prompt, cost |
| `<stage>-screening.html` | Policy used; decisions by AI / human / adjudicator; overturn rate; audit; exclusion reasons |
| `retrieval.html` | Sought, retrieved, not retrieved by reason |
| `extraction.html` | Pilot agreement per field and round; verification changes |
| `appraisal.html` | Ratings and agreement |
| `prisma.html` | PRISMA 2020 / PRISMA-ScR flow diagram (SVG), by search round, with automation removals |
| `status.html` | Overview, open items, every deviation with the requirement it touches |

## 8. Project layout

```
<project>/
├── review.toml          only the settings that differ from defaults.toml
├── protocol/            protocol.md, criteria.md
├── data/                LitKit JSONL as before (search_results, papers, classification/, ...), plus
│   ├── protocol.jsonl   locked versions and amendments
│   ├── samples.jsonl    calibration rounds and validation sets
│   ├── sheets.jsonl     every sheet written: stage, purpose, reviewer, blind, rows
│   ├── judgments.jsonl  every human judgment (calibration, validation, screening, adjudication)
│   └── screening/<stage>/ai_runs.jsonl, assignments.jsonl
├── sheets/outbox/       sheets for reviewers; sheets/inbox/ for the returned ones (any folder works)
├── reports/
└── audit.jsonl
```

## 9. First real case: the 2026 Agentic AI review

`scripts/import_agentic_2026.py <2026 folder> <new project>` imports the review as it was done:
both search rounds per database (`merged_all_sources_*.csv`), the deduplication onto the 1,977
master records (`master_sheet.csv`, paper_id = `master_id`), the V5 abstract decisions, every
retrieval and full-text decision (V5–V8), every human judgment, and a `review.toml` with the
settings the review used. Nothing is made up: a decision the files do not hold stays missing.
`tests/test_regression_2026.py` runs it when `LITREVIEW_REGRESSION_DATA` names the 2026 folder
(skipped otherwise; the data stays outside the repository). criteria.md gets the full-text
checks FT1–FT6 of the full-text prompt v2 as a `## Full-text exclusion` section.

**What the import reproduces (checked by the regression test):**

| Check | 2026 report | Pipeline on the imported data |
| --- | --- | --- |
| Identified → unique, round 1 / round 2 | 1,711 → 1,266 / 1,020 → 711; 754 duplicates | same |
| Abstract calibration, Zhaohui vs Qinglin | 0.89 (0.67–1.00), 0.77 (0.34–1.00), pooled 0.86 (0.66–1.00), PABAK 0.90 | same |
| Full-text calibration, pooled | κ 0.83, n 20 | same (0.50–1.00) |
| Full-text AI vs humans, V6, UNSURE left out | κ 0.90, sens 0.98, spec 0.92, n 63 | same |
| Abstract final decisions | 911 include / 1,066 exclude | the same paper by paper, except the 2 unresolved calibration disagreements (M00016, M00028: no final yet) |
| Retrieval | 116 not screened, by reason | same (cannot download 45 + login page 1, no identifier 9, removed 2, abstract only 58, not English 1) |

**What it does not reproduce, and why:**

| Check | 2026 | Pipeline | Why |
| --- | --- | --- | --- |
| Abstract AI (V5) vs humans, n 138 | κ 0.881, sens 0.931, spec 0.950; κ 1.0 on 104 not flagged | κ 0.955, sens 0.966, spec 0.988; κ 1.0 on 113 not flagged | The stored V5-r3 decisions score higher than reported; the report was probably computed on an earlier run. To check before the manuscript cites it. |
| Full-text included | 564 (status page) | 499 final, 91 waiting | The returned round-2 UNSURE sheets (90 papers) are not in the folder (`V8_round2_human_queue_unsure_*.csv` have no decisions); they go out again as LitReview sheets with the same reviewers. M00095 (calibration "split") was never adjudicated. |
| Full-text final per paper | — | 2 papers differ | V6 validation papers where the one reviewer disagreed with the AI: 2026 kept the AI decision; the pipeline uses the human label. |
| Full-text screened | 833 | 793 in the stage | 38 papers excluded by the V5 abstract screen were screened at full text anyway (9 included); they are not counted, and are listed as a deviation (R14). |

**Extraction.** The import turns `_extract/schema.py` into `protocol/extraction_form.md` (94
fields; enum, bool and rob become categories, multi a list), each field of each of the 302
papers in `_raw_results.json` into an AI record (extractor A, B and the judge as components), and
the files in `Human Validated/` into the reviewers' checks. Qinglin, Hao and Zhaohui returned
whole rows (60, 60 and 58 papers): every field of those papers counts as checked, a changed value
as a correction. Xuguang and Yuhang returned lists of errors: only the listed extraction errors
and normalisations are imported, as corrections; the other records of their papers stay
unchecked. Result: 16,944 checks, 305 corrections (most in evaluation_paradigm 21%,
dataset_size_total 18%, clinical_domain 18%, task_type 17%). "Human Confirmed.xlsx" is
identical to "Original.xlsx": the corrections were never applied to the summary; here they are.
291 of the 302 papers are final includes in the pipeline (the other 11 came in through the
missing round-2 sheets); 208 includes have no extraction yet. There was no pilot of the form
(R11, a deviation), and corrections were not confirmed by a second person.

**Deviations** `litreview status` lists for the imported review (each needs fixing or a
justification in the manuscript): abstract calibration passed on the pooled κ while round 2 was
0.77 (R4); calibration disagreements never resolved (R5); validation labelled by one reviewer per
paper (R7); no sensitivity threshold (R7); full-text calibration and validation sheets showed
the AI output (R8); `ai_plus_uncertain` without audit (R6); full-text exclusions without required
reasons (R10); 38 papers screened at full text outside the stage (R14); no registration (R1);
157 abstract decisions rest on a low-confidence human judgment (shown, team to decide). Not
visible in the data and so not listed: the prompt changes V3 → V5 during screening and the
earlier pipeline that kept 19 human includes from full text (both noted in protocol.md).

## 10. Build order

Each step ends with passing tests.

1. **Done.** `core/config.py`, the Stage interface, `workflow.py`, `status` / `next`.
2. **Done.** `stages/protocol.py`, audit log. Screening refuses before the lock; an amendment
   makes the gates stale.
3. **Done.** `core/sampling.py`, `core/sheets.py`, `core/agreement.py`, `core/gates.py`;
   calibration and validation in `stages/screening.py`. κ and CI reproduce the 2026 numbers
   (0.89, 0.77, pooled 0.86 with 0.66–1.00); the full run refuses without a passed gate.
4. **Done.** `core/policy.py` and the full run with the three policies and adjudication.
5. **Done.** `stages/identification.py` with rounds; `stages/retrieval.py` with reasons.
6. **Done.** `stages/extraction.py` (form, pilot, run, verification, adjudication) and
   `extraction.html`; `stages/appraisal.py` (any tool as a table, two reviewers, overall = worst
   domain) and `appraisal.html`; for systematic reviews `stages/effects.py` and `meta.py` (effect
   data, DerSimonian-Laird random effects, I², Egger, GRADE) and `meta-analysis.html`.
7. **Done.** Reports and the PRISMA diagram (`litreview report`, `src/lit_review/reports/`).
8. **Done.** Importer and regression tests (§9), including the extraction.
9. **Done.** Built-in implementations (`src/lit_review/impl/`): RIS / MEDLINE / BibTeX import and
   dedup (checked on the 2026 exports: every file count matches; 1,975 unique vs 1,977, the
   two differences are preprints renamed under the same DOI), Europe PMC retrieval, PDF / JATS /
   HTML parsers (25 of 25 sampled 2026 PDFs parse), the dual-model classifier and extractor with
   a judge (tested with scripted LLM replies; not yet run on a real model).

Not done: database searches through APIs, a real-model run of the classifier and extractor,
network meta-analysis, subgroup analysis and meta-regression.

## 11. Sources

- PRISMA 2020 and PRISMA-ScR: <https://www.prisma-statement.org/>; item 8:
  <https://resources.equator-network.org/reporting-guidelines/prisma/items/selection-process.html>;
  item 9: <https://resources.equator-network.org/guidelines/prisma/items/data-collection-process.html>
- PRISMA-ScR: Tricco et al. 2018, Ann Intern Med 169(7):467–473, doi:10.7326/M18-0850
- JBI Manual 10.2.6, source of evidence selection:
  <https://jbi-global.atlassian.net/wiki/spaces/MANUAL/pages/355862749/10.2.6+Source+of+evidence+selection>
- JBI Manual 10.2.7, data extraction:
  <https://jbi-global.atlassian.net/wiki/spaces/MANUAL/pages/355862769/10.2.7+Data+extraction>
- JBI Scoping Review Network: <https://jbi.global/scoping-review-network/resources>
- Cochrane MECIR C39–C42 and C43–C51:
  <https://www.cochrane.org/authors/handbooks-and-manuals/mecir-manual/standards-conduct-new-cochrane-intervention-reviews-c1-c75/performing-review-c24-c75/collecting-data-included-studies-c43-c51>
- Position statement on AI in evidence synthesis (Cochrane, Campbell, JBI, CEE, 2025; RAISE):
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC12594113/>
- PRISMA-ARP `docs/DESIGN.md` §4 (κ-gated stages); 2026 review files and
  `review_status_2026-11-15.html`.
