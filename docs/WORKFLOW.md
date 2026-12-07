# Workflow: a full PRISMA / JBI review lifecycle

Settings and their defaults: [`src/lit_review/defaults.toml`](../src/lit_review/defaults.toml); a
project's `review.toml` holds only the values it changes.

LitReview runs the machine steps (search, deduplication, classification, retrieval, parsing,
extraction) and sends the model's uncertain outputs to a person. A review needs more: a
protocol, two independent reviewers, a pilot (calibration) before screening, a reported use of
AI, reasons for exclusions, and a flow diagram. These are modules on top of the machine layer
(see [`DESIGN.md`](DESIGN.md)), with a command line that says which step comes next and a
browser window (`litreview gui`) that runs the same commands.

## 1. Principles

1. **Defaults come from the guidelines, not from past practice.** PRISMA 2020 and PRISMA-ScR say
   what must be reported; the JBI Manual (ch. 10), Cochrane MECIR and the RAISE recommendations
   (endorsed by Cochrane, Campbell, JBI and CEE) say how the work should be done. Where no
   guideline gives a number, the team sets it; the agreed reliability threshold is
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
| R1 | A protocol exists before screening; registration reported; amendments with reasons | PRISMA-ScR 5; PRISMA 2020 24 | `protocol` | Screening refuses to start until the protocol is locked; `amend` needs a reason; no registration is a deviation |
| R2 | Eligibility criteria stated and versioned | PRISMA-ScR 6; PRISMA 2020 5 | `protocol` | The screening task hash (from the locked prompts) is stored with every decision |
| R3 | Every database: full search strategy, date, number of records | PRISMA 2020 6–7; PRISMA-S | `identification` | `search add` needs the date; a search without its strategy is a deviation until `search strategy` adds it; `search run` records query, date and hits |
| R4 | Pilot of the screening by the reviewers before screening starts; start at ≥ 75% agreement | JBI 10.2.6 (25 random titles/abstracts) | `screening.calibration` | Gate: latest round κ ≥ 0.80 **and** agreement ≥ 75%, at least 2 rounds |
| R5 | Calibration disagreements resolved by discussion or a third reviewer | JBI 10.2.6; MECIR C39 | `adjudication` | A round is not finished until every disagreement has a consensus label |
| R6 | At least two independent assessors per record; the process for disagreements defined in advance | MECIR C39 (mandatory at full text); JBI 10.2.6 | `screening` + `policy` | Default policy `ai_as_second_reviewer`; a lighter policy is a reported deviation |
| R7 | Automation tools: how they were used, how validated, records they removed | PRISMA 2020 8 and flow diagram; RAISE | `screening.validation` | Validation of the AI against the human consensus (κ ≥ 0.80, sensitivity ≥ 0.95), optional by default; with `required = true` the full run waits for it. Once it has passed, the full run uses only the validated task and classifier |
| R8 | Human reviewers independent of the AI where agreement is measured | PRISMA 2020 8; RAISE | `sheets` | Calibration and validation sheets are blind; each judgment records `saw_model_output` |
| R9 | Reports not retrieved, with reasons | PRISMA 2020 flow | `retrieval` | `unavailable` needs a reason code |
| R10 | Full texts excluded, with reasons | PRISMA 2020 flow and 16b | `screening` | A full-text exclude without a criterion cannot be imported |
| R11 | Charting form piloted on two or three sources; one or two reviewers reported | JBI 10.2.7; PRISMA-ScR 10 | `extraction.pilot` | Extraction refuses to start until the form is confirmed and the pilot passes |
| R12 | Data collected by two people, or one extracts and another verifies | MECIR C45–C46; JBI 10.2.7; PRISMA 2020 9 | `extraction.run` | Default: a person verifies every AI record (AI + human = two) |
| R13 | Critical appraisal: optional for scoping reviews, required for systematic reviews | PRISMA-ScR 12; PRISMA 2020 11 | `appraisal` | On when `type = "systematic"`; two reviewers per study |
| R14 | Flow diagram, including updates and automation removals | PRISMA 2020 16a, flow diagram for updated reviews | `reports` | Generated from the data, split by search round |
| R15 | AI use reported transparently; humans stay responsible | RAISE | `audit`, `reports` | Every AI run records its classifier (strategy, models, prompt version); model calls and their cost go to `runs/llm_calls.jsonl`; every final decision records who made it |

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
│   ├── policy.py              human policies (§5): who must judge each record, when to adjudicate
│   ├── judged.py              items two reviewers judge independently, then adjudication (appraisal, effects, GRADE)
│   ├── editing.py             the main settings of review.toml as a form (GUI)
│   └── keys.py                the user's AI key, kept outside the project folder
├── stages/                    one module per stage, all with the Stage interface (base.py)
│   ├── protocol.py            protocol.md and the screening prompts; the AI drafts the prompts
│   ├── identification.py      search rounds (exports and APIs), dedup (uses preparation.py)
│   ├── screening.py           one class, two instances: abstract and full text (uses classification.py)
│   ├── retrieval.py           (uses preparation.py)
│   ├── extraction.py          (uses extraction.py)
│   ├── appraisal.py
│   └── effects.py             systematic: effect data (uses meta.py) and GRADE certainty
├── impl/                      built-in implementations named in [implementations]
├── reports/                   one HTML page per stage, PRISMA diagram, figures
├── gui/                       `litreview gui`: the browser window
├── synthesis.py               characteristics table and summaries of the charted data
├── meta.py                    meta-analysis
├── export.py                  results/: every step as files
├── workflow.py                the ordered stage list for the review type; status and next step
└── cli.py
```

`preparation.py`, `classification.py`, `extraction.py`, `review.py` and `store.py` are the
machine layer; the stage modules call them.

**Stage interface.** Every stage module implements:

```python
class Stage(Protocol):
    name: str
    def state(self, project) -> StageState            # derived from the data
    def deviations(self, project) -> list[Deviation]  # what it did that is weaker than the defaults
```

`StageState` holds a status (`blocked`, `in-progress`, `waiting-for-people`, `failed`, `done`),
a short message, the actions that move the stage on (the first is the next command), what it
is waiting for (for example a reviewer's sheet) and detail lines (κ per round, counts).
`workflow.py` asks each stage in order; the first one that is not `done` gives the next
command. A stage whose input is not there yet is `blocked`.

**Shared parts, not copies.** `ScreeningStage` is one class with two instances, `abstract` and
`fulltext`; calibration, validation and the full run are its parts, built on the shared `core`
modules (sampling, sheets, agreement, gates, policy). Extraction uses the same sampling and
sheets for its pilot, with its own agreement per field; appraisal, effect data and GRADE share
`core/judged.py`. A new screening-like stage is a new instance, not new code.

The review type chooses the stage list:

| Type | Stages |
| --- | --- |
| scoping | protocol → identification → abstract → retrieval → fulltext → extraction (→ appraisal if enabled) |
| systematic | protocol → identification → abstract → retrieval → fulltext → extraction → appraisal → effects → certainty |

## 4. Stages

### 4.1 Protocol

The screening criteria are two prompt files, `protocol/prompts/abstract.md` and
`protocol/prompts/fulltext.md`, each given whole to the model. Every criterion has an id:
inclusion I1, I2, ...; exclusion E1, E2, ... (the same ids in both prompts); full-text checks
FT1, FT2, ... only in the full-text prompt. With `[protocol] prompts = "ai"` (default) the AI
drafts both from `protocol/protocol.md` (`protocol draft-prompts`, with the instructions in
`protocol/prompts/drafting.md`; an earlier version is kept in `protocol/prompts/previous/`), and
the team reads and edits them before the lock. With `"manual"` the team writes them from the
templates `init` puts there. An older project has one `protocol/criteria.md` for both stages
instead.

`protocol lock` stores protocol.md and the screening prompts with their hashes, the screening
tasks built from them, the date and the registration id. Screening cannot start before the
lock, nor while the files differ from the locked version. `protocol amend --reason "..."`
stores a new version. The task hashes change, so earlier decisions become stale and the gates
of the affected stages have to be passed again. Earlier versions stay on record and appear in
the protocol report.

### 4.2 Identification

`search add --round N --date ... [--source <db>] [--query ...] <file>` per database export
(RIS, PubMed MEDLINE, BibTeX or CSV). The source is read from the export when not given; a
strategy left out is added later with `search strategy` and is a deviation until then. An
export saved in `searches/` can be given by its file name and moves to `searches/imported/`.
`--other` marks records found another way (citation searching, websites, ...), counted apart in
the flow diagram. `search run --round N --source pubmed|europepmc|arxiv --query ...` searches
through the database's API: it records the query, the date limits and the hit count, keeps the
raw responses, and refuses a query with more than `--max` hits. `search withdraw` removes a
search imported by mistake, only before screening has begun.

`dedup` keeps paper ids stable across rounds, marks for each record its first round, and gives
every paper a number (`data/numbers.json`) that never changes, used to name its full text. A
new round only adds records to screen; the gates hold as long as the screening tasks are
unchanged.

### 4.3 Screening (abstract and full text)

**Calibration (R4, R5, R8).** Each round draws `round_size` papers at random from papers in no
earlier sample. Both reviewers screen them on blind sheets. After the round, each disagreement
goes to the reviewers for discussion or to the adjudicator, until every paper has a consensus
label. The round passes when κ ≥ `kappa_threshold` **and** agreement ≥ `agreement_threshold`,
and the gate opens when the latest round passes and there are at least `min_rounds` rounds.
When both reviewers give every paper of a round the same label, κ is undefined (0/0: chance
agreement is also 100%); the round counts as passing the κ threshold, and reports show
"κ undefined (100% agreement)", never 1.0. A last round smaller than `round_size` (the records
ran out) is too small to judge alone: the gate judges it pooled with the earlier rounds. When the
rounds have drawn every record of the stage, every record has two independent decisions with
disagreements adjudicated; the stage is final on them (`basis` human or adjudicated) and needs no
AI run, and the screening report's Methods text says so.
If the round fails, the team discusses the disagreements, amends the criteria if needed, and
starts a new round. Calibration papers keep their consensus labels as final decisions.
Calibration is required: the full run refuses without a passed gate.

**Validation (R7, R8), optional by default.** The AI screens `size` new papers that both
reviewers also screen blind; disagreements between the reviewers are adjudicated, so every
paper has a consensus label. The calibration consensus papers are scored too. Gate: AI vs
consensus κ ≥ threshold and sensitivity ≥ `min_sensitivity`, with the AI's `unsure` counted as
configured (default: counted as include, because an unsure paper goes on to a person). The
report also gives the other ways of counting unsure and human vs human κ on the validation set.
With `required = false` (default) the full run does not wait for validation; with `true` it
waits for a passed gate. A passed gate is bound to the task hash and the classifier signature
(strategy, models, prompt version): the full run then refuses any other task or classifier.

**The AI.** The built-in classifier and extractor use `[llm.strategy]`, set per task
(`abstract`, `fulltext`, `extraction`), default `single`: one model, and what it is unsure of
goes to a person. `dual`: models A and B; when they disagree or either is unsure, each
reconsiders with the other's reasoning, then a judge decides.

**Run (R6, R10).** The AI screens every remaining record. People then judge records as the
human policy says (§5). Disagreements go to the adjudicator. A full-text exclusion needs a
criterion, from the AI or from the person. Final decisions use LitKit
`finalize_classification` (adjudication > agreeing reviewers > model).

### 4.4 Retrieval

Every paper is named by its number (or its id). `fulltext retrieve` fetches open-access full
texts of the abstract includes; a paper no retriever provides needs an upload. `fulltext list`
writes `fulltexts/to-find.csv`, the full texts still missing, by number; a person saves each as
`fulltexts/<number>.pdf` and `fulltext upload-folder` uploads them (a paper that already has a
full text is skipped). `fulltext upload <number> <file>` uploads one. `fulltext unavailable
<number>... --reason <code>` marks one or more papers not retrieved. Reason codes:
`cannot-download`, `no-identifier`, `withdrawn`, `not-in-language`, `other` (with a note).
`fulltext parse` parses the retrieved files for full-text screening.

### 4.5 Extraction (charting)

1. The form is a markdown table in `protocol/extraction_form.md`; `form confirm` locks it.
   Changing a confirmed form makes a new version: the pilot and all records start again.
2. **Pilot (R11)**: the two reviewers chart the same `size` papers blind, and the AI charts them
   too (`extract pilot new`, `extract pilot run-ai`); reviewer disagreements go to the
   adjudicator. The pilot passes when both the reviewers' agreement and the AI's agreement with
   their consensus reach `field_agreement_threshold` over all the pilot's values; agreement per
   field is in the report and fields below it are listed. A free-text field only has to agree
   on reported vs not reported (its wording is checked in step 3). The pilot judges the AI's
   answer itself and reports the share of its answers with a quote found in the text. After a
   failed round, clarify the field descriptions and run another, up to `max_rounds`; then the
   form must be revised.
3. **Run (R12)**: the AI charts every included study (`extract run`); a reviewer checks every
   AI record (`extract export`), or a sample (a reported deviation). With
   `adjudicate_corrections` (default) every correction goes to the adjudicator. The final values
   are `data/extraction/table.csv`.

The AI quotes the passage behind each value; a quote may join several passages, each looked
for in the text. With `require_quotes = false` (default) a value whose quote is not found is
kept for the checker, who sees the quote or its absence; with `true` it counts as not reported.

### 4.6 Appraisal

Off for scoping reviews unless enabled; on for systematic reviews. The tool is
`protocol/appraisal_tool.md`, one domain per row with its judgements from best to worst. Two
reviewers judge every study on every domain independently; disagreements go to the
adjudicator. A study's overall judgement is its worst domain.

### 4.7 Effect data, meta-analysis and certainty (systematic reviews)

The outcomes are `protocol/outcomes.md` (outcome, measure, design). Two reviewers chart every
outcome's data from every included study independently, with adjudication (`effects`). The
meta-analysis pools by inverse variance (fixed effect and DerSimonian-Laird random effects),
with Q, τ², I² and Egger's test. Two reviewers judge every outcome on the GRADE domains, with
adjudication (`certainty`).

### 4.8 Reporting

`litreview report` writes every stage report, the PRISMA flow diagram and the status page (§7);
`litreview export` writes the whole review as files in `results/`.

## 5. Human policies

| Policy | Assessors per record | Compliance |
| --- | --- | --- |
| `ai_as_second_reviewer` (default) | One human screens every record independently, the AI is the second assessor; conflicts to the adjudicator | Two independent assessors (R6) |
| `dual_human` | Two humans screen every record; the AI only assists | Classic dual screening |
| `ai_plus_uncertain` | The AI alone, except `route_to_human` labels (one human) and an `audit_fraction` sample of AI excludes | **Deviation from R6**: most records have one assessor. The report states it and gives the audit result; acceptable only with a justification in the Methods |

## 6. Command line

`litreview <command> --project <dir>` (argparse, registered in `pyproject.toml`). A bare
project name is a project under `reviews/` in the LitReview folder (or `$LITREVIEW_HOME`).

```
litreview init <dir> [--type scoping|systematic]   the type is asked if not given
litreview gui [--port N] [--no-browser]   the browser window: every stage, its next step and actions
litreview status                       every stage, what it waits for, deviations, the next command
litreview next                         the next command only
litreview protocol draft-prompts | lock | amend --reason "..."
litreview search add --round N --date YYYY-MM-DD [--source <db>] [--query "..."] [--other "..."] <file>
litreview search run --round N --source pubmed|europepmc|arxiv --query "..." [--from] [--to] [--max]
litreview search strategy <search> --query "..." | withdraw <search>
litreview dedup
litreview calibrate new|withdraw <stage> [--papers <csv>]     stage = abstract | fulltext
litreview validate new|run-ai|withdraw <stage> [--papers <csv>] [--force]
litreview screen run|export <stage> [--force]
litreview adjudicate <stage>               every unresolved disagreement of the stage, one sheet
litreview import [<sheet>...]              default: every sheet in sheets/inbox; the sheet says what it is for
litreview withdraw <sheet>                 a sent sheet nobody returned; its rows are sent again
litreview fulltext retrieve | list | upload <number> <file> | upload-folder [<folder>]
litreview fulltext unavailable <number>... --reason <code> [--note] | parse
litreview form confirm                     protocol/extraction_form.md; a changed form is a new version
litreview extract pilot new|run-ai|withdraw | run [--force] | export | adjudicate
litreview appraise export|adjudicate       critical appraisal, two reviewers per study and domain
litreview effects export|adjudicate        systematic: effect data, two reviewers
litreview certainty export|adjudicate      systematic: GRADE per outcome, two reviewers
litreview report [<name>...]
litreview export                           results/: every step as CSV, start to end
```

`--force` runs a step whose gate has not passed; it is logged and shown as a deviation.
`--papers` uses given papers instead of a random draw, also a deviation. The audit sample of
`ai_plus_uncertain` needs no command: `screen export` picks each AI-only exclude with
probability `audit_fraction` (seeded, so the pick never changes). Implementations (classifier,
extractor, search importer, API searchers, dedup, retrievers, parsers) are named in
`[implementations]` of review.toml as `module:function`; the built-in ones are in
`src/lit_review/impl/`. `litreview gui` offers the same actions; each runs the same `litreview`
command, so it checks, records and gates exactly what the command line does.

```
$ litreview status
my-review · scoping review (JBI, PRISMA-ScR) · reviewers: Ann, Ben
✔ Protocol [protocol]                      v1 locked 2026-10-08
      v1 2026-10-08: initial version
✔ Searches [identification]                1,977 unique records
      round 1: 1,711 records → 1,266 unique
      round 2: 1,020 records → 711 unique
✘ Title and abstract screening [abstract]  calibration: round 2: Ann|Ben: κ 0.77 < 0.80
      calibration round 1: κ 0.89 (0.67–1.00), agreement 95%, n 20 — passed
      calibration round 2: κ 0.77 (0.34–1.00), agreement 95%, n 20 — Ann|Ben: κ 0.77 < 0.80
      → discuss the disagreements; amend the protocol if the criteria change
      → litreview calibrate new abstract   (draw the next calibration round)
· Full-text retrieval [retrieval]          no abstract includes yet
· Full-text screening [fulltext]           no abstract includes with a parsed full text yet
· Data charting [extraction]               no included sources of evidence with a parsed full text yet
deviations from the defaults (justify in the Methods or fix):
  R1 protocol.registration = '' (default 'a registration id'): no registration given
next: discuss the disagreements; amend the protocol if the criteria change
```

## 7. Reports (HTML)

`litreview report [names]` writes self-contained files under `reports/` (inline CSS and SVG,
light and dark), from the data each time. Every stage report ends with a paragraph for the
Methods section.

| Report | Content |
| --- | --- |
| `protocol.html` | Versions, amendments and reasons, registration, the screening prompts |
| `identification.html` | Per round × database: strategy, date, records; deduplication |
| `<stage>-calibration.html` | Per round: n, % agreement, κ (95% CI), PABAK, disagreements and their resolution, verdict |
| `<stage>-validation.html` | AI vs consensus: 2×2, κ, sensitivity, specificity, every way of counting unsure; human vs human; classifier |
| `<stage>-screening.html` | Policy used; decisions by AI / human / adjudicator; overturn rate; audit; exclusion reasons |
| `retrieval.html` | Sought, retrieved, not retrieved by reason |
| `extraction.html` | Pilot agreement per round, fields below the threshold; checking and corrections by field |
| `synthesis.html` | Characteristics of the included sources; the charted data field by field |
| `appraisal.html` | Judgements by study and domain, overall per study |
| `meta-analysis.html` | Per outcome: pooled effect, heterogeneity, forest plot; summary of findings with GRADE |
| `prisma.html` | PRISMA 2020 / PRISMA-ScR flow diagram (SVG), by search round, with automation removals |
| `status.html` | Overview, open items, every deviation with the requirement it touches |

## 8. Project layout

```
<project>/
├── review.toml          only the settings that differ from defaults.toml
├── protocol/            protocol.md, prompts/abstract.md, prompts/fulltext.md, prompts/drafting.md,
│                        extraction_form.md (appraisal_tool.md, outcomes.md)
├── searches/            database exports to import; imported ones move to searches/imported/
├── fulltexts/           full texts found by hand, <number>.pdf; to-find.csv
├── data/                LitKit JSONL (search_results, papers, classification/, ...), plus
│   ├── numbers.json     every paper's number
│   ├── protocol.jsonl   locked versions and amendments
│   ├── samples.jsonl    calibration rounds, validation sets, extraction pilots
│   ├── sheets.jsonl     every sheet written: stage, purpose, reviewer, blind, rows
│   ├── judgments.jsonl  every human judgment (calibration, validation, screening, extraction, adjudication)
│   └── screening/<stage>/ai_runs.jsonl, assignments.jsonl
├── sheets/              outbox/ (sheets for reviewers), inbox/ (returned ones), imported/, withdrawn/
├── reports/
├── results/             litreview export
├── runs/llm_calls.jsonl model calls and their cost
└── audit.jsonl
```

## 9. Sources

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
- PRISMA-ARP `docs/DESIGN.md` §4 (κ-gated stages).
