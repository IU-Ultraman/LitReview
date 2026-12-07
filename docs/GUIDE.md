# Running a scoping review in LitReview, step by step

Everything happens in one browser window on your computer. You write the protocol, put files in
fixed folders, and press the highlighted button; the window sends sheets to the reviewers, and the
AI does the screening and charting under the rules of PRISMA-ScR and JBI.

| Stage | What happens | In the test run |
| --- | --- | --- |
| 1. [Protocol](#1-create-the-review-and-write-the-protocol) | the AI drafts the screening prompts from your protocol; you correct them and lock | v1 locked |
| 2. [Searches](#2-import-the-searches-and-remove-duplicates) | import the database exports, remove duplicates | 130 records → 90 unique (12 exports) |
| 3. [Title and abstract](#3-title-and-abstract-screening) | calibration, AI screening, people, adjudication | 90 screened → 38 included |
| 4. [Full-text retrieval](#4-get-the-full-texts) | open access, then PDFs saved by paper number | 36 of 38 full texts |
| 5. [Full-text screening](#5-full-text-screening) | as stage 3, on full texts | 36 assessed → 21 included |
| 6. [Data charting](#6-data-charting) | form, pilot, AI charting, every value checked | 21 sources × 8 fields |

> **About the example.** This guide follows a complete test run: a new scoping review of 90 papers
> on the evaluation of AI agents in healthcare. The AI steps called real models (Claude Sonnet 4.6
> drafted the prompts; Claude Haiku 4.5 screened and charted). The reviewers Ana and Ben and the
> adjudicator Chen were simulated: they answered with a set of known decisions. Every screenshot
> comes from that run, which can be repeated with `scripts/gui_test/run.py`.

## Before you start

### Open the window

1. Get the code and install: `git clone https://github.com/IU-Ultraman/LitReview`, then
   `cd LitReview` and `uv sync`.
2. Start it: `uv run litreview gui`. Your browser opens `http://127.0.0.1:8765/`. Keep the
   terminal open; Ctrl+C stops it.
3. The window only answers on this computer. Projects are folders under `reviews/`.

### How the window works

- The **stages** are on the left; a green tick means done.
- The card at the top says the **next step**; its button is the one to press.
- Below, every action is grouped by task. A **grey button** cannot be used yet, and says why
  under its name.
- **Output** at the bottom shows each command it ran: the same `litreview` commands as the
  command line.

### The folders you use

| Folder | What goes in it |
| --- | --- |
| `searches/` | the export files from each database; moved to `searches/imported/` once imported |
| `sheets/outbox/` | sheets the window writes for each person; send them |
| `sheets/inbox/` | the filled sheets that come back; then press **Import sheets** |
| `fulltexts/` | PDFs you download, each named by its paper number, e.g. `12.pdf` |
| `reports/`, `results/` | the HTML reports and the exported results |

You never pick a file in a dialog: the window looks in these folders.

## 1. Create the review and write the protocol

Screening cannot start until the protocol is locked. The AI writes the two screening prompts from
your protocol; you read and correct them.

1. Click the project name at the top left, then **New review…**. **Scoping review** is selected
   already; give a name and **Create**.
2. Open **Settings**. Enter the **Reviewers** (at least two, one per line), the **Adjudicator** who
   settles disagreements, and the **registration** number if you have one (empty is listed as a
   deviation). Paste the **OpenRouter API key** once; it stays on this computer, never in the
   project folder. **Save**.
3. Press **Edit the protocol (protocol.md)**. Write the question, the eligibility criteria (PCC),
   the sources and the dates in the editor in the page, and **Save** (or Ctrl+S).

![The New review dialog with Scoping review selected](images/new-review.jpg)
*New review: a scoping review, following the JBI Manual and PRISMA-ScR.*

![Review settings with reviewers Ana and Ben and adjudicator Chen](images/settings.jpg)
*Settings: reviewers Ana and Ben, adjudicator Chen. A changed setting is marked.*

4. Press **AI writes the screening prompts**. In about a minute the AI writes
   `prompts/abstract.md` and `prompts/fulltext.md`: inclusion criteria I1…, exclusion criteria
   E1…, full-text checks FT1…, decision rules and worked examples.
5. **Read both prompts** (**Edit the title and abstract prompt**, **Edit the full-text prompt**)
   and correct them. In the test the AI drew five inclusion and five exclusion criteria from the
   protocol, plus four full-text checks.
6. To change how the AI writes prompts (more examples, another language), use **Edit how the AI
   writes them** and press the AI button again; earlier prompts are kept in `prompts/previous/`.
7. Press **Lock the protocol**. Any later change to the protocol or prompts needs **Amend the
   protocol**, with a reason.

![The protocol open in the editor inside the page](images/protocol-editor.jpg)
*The protocol is edited in the page; Save or Ctrl+S.*

![The title and abstract prompt the AI wrote](images/prompt-drafted.jpg)
*The prompt the AI drafted from the protocol, ready to read and correct.*

## 2. Import the searches and remove duplicates

One export per database and search round, each with the exact strategy, as PRISMA asks.

1. Export the results from each database (RIS, PubMed MEDLINE, BibTeX or CSV) and put the files in
   the project's `searches` folder (**Open the searches folder**). Give files from different
   rounds different names.
2. Press **Import a database export**. Choose the file, the database, the search round (1 for the
   first search, 2 for an update), the date it ran, and paste the **search strategy exactly as
   run**. **Run**. Repeat for each file.
3. Press **Deduplicate**.

![The Import a database export form](images/import-form.jpg)
*Importing the PubMed export of round 1 with its search string.*

> **In the test.** 12 export files from six databases and two rounds, 130 records; deduplication
> left 90 unique records.

## 3. Title and abstract screening

First the two reviewers calibrate on the same random papers; then the AI screens every record;
then people decide with it, and an adjudicator settles every disagreement.

### Calibration (required)

1. Press **New calibration round**. The window draws 25 random papers and writes one sheet per
   reviewer in `sheets/outbox`.
2. Send each reviewer their sheet. They screen blind and fill the columns below, without changing
   the others.
3. Put the returned sheets in `sheets/inbox`. The **Import sheets** button at the top shows how
   many wait; press it.
4. If they disagree, press **Send disagreements to the adjudicator**, send that sheet, and import it
   when it comes back.
5. A round passes at κ ≥ 0.80 and agreement ≥ 75%, after at least two rounds; until then the
   window offers a new round. Two exceptions: a round in which both reviewers gave every paper the
   same label has no κ (100% agreement) and passes the κ threshold; and a last round smaller than the
   round size (the records ran out) is judged together with the earlier rounds.
6. In a review with fewer records than the rounds need (e.g. 20 records, rounds of 25), the rounds
   use up every record. Each record then has two independent decisions, with disagreements
   adjudicated: the stage is done on them, with no AI run, and **New calibration round** is grey
   ("no papers left to draw").

| Column | What the reviewer writes |
| --- | --- |
| `decision` | `include` or `exclude` |
| `confidence` | `high`, `medium` or `low` |
| `failed_criteria` | the criteria an excluded paper fails, e.g. `E1` or `E1; FT1` (required at full text) |
| `notes` | anything for the adjudicator |

![The two calibration sheets written to sheets/outbox](images/calibration-sent.jpg)
*One sheet per reviewer, in sheets/outbox.*

![The stage waiting for the sheets, Import sheets showing 2](images/inbox-ready.jpg)
*Waiting for the sheets; Import sheets counts the files in the inbox.*

> **In the test.** Round 1 had 3 disagreements in 25 papers: κ 0.76, below 0.80, so it did not
> pass; Chen settled the three. Round 2 reached κ 0.83 and passed.

### The AI screens, people decide with it

1. Validation of the AI against the reviewers is optional (Settings); the test skipped it.
2. Press **AI screens every record**. Here it took about 4 minutes for 90 records.
3. Press **Send screening sheets**. By default a person also screens every record the AI
   screened, blind, and the AI counts as the second reviewer.
4. Import the sheets, then **Send disagreements to the adjudicator** and import that sheet. The
   stage is done when every record has a final decision.

![Calibration passed: the next step is AI screens every record](images/gates-passed.jpg)
*Calibration passed: the next step is the AI run.*

> **In the test.** The AI and the person disagreed on 14 records; Chen decided them. 38 of 90 went
> on to full text.

## 4. Get the full texts

The window finds what is open access; you download the rest and save each PDF under its paper
number.

1. Press **Download open-access full texts**. In the test it found 12 of 38.
2. Press **List the full texts to find (by number)**. It writes `fulltexts/to-find.csv`: number,
   file name, title, DOI and a link for each missing paper.
3. Download each and save it in the `fulltexts` folder as `<number>.pdf`, e.g. `12.pdf` (JATS
   `.xml` and `.html` full texts work too).
4. Press **Upload the full texts in the fulltexts folder**. All of them are matched by number at
   once. You can upload in several goes: put in what you have, upload, and press it again when you
   have more; papers that already have a full text are skipped, and files whose name is not a
   paper's number are listed.
5. For papers you cannot get, press **Mark full texts unavailable**, tick them, and give the reason
   (PRISMA reports it).
6. Press **Parse full texts**: the PDFs become text the AI can read.

![Mark full texts unavailable: two papers ticked, reason other](images/unavailable-form.jpg)
*Two papers exist only as abstracts: marked unavailable with the reason.*

![Full-text retrieval done: 36 full texts ready](images/retrieval-done.jpg)
*36 full texts parsed; the stage is done.*

## 5. Full-text screening

The same steps as the abstract stage, on full texts; an exclusion must name its criterion, because
the PRISMA diagram reports the reasons.

1. **New calibration round**: 10 full texts per round, at least two rounds. Import the sheets;
   send disagreements to the adjudicator.
2. **AI screens every record** (about 3 minutes for 36 full texts here).
3. **Send screening sheets**, import, **Send disagreements to the adjudicator**, import.

![Full-text screening with calibration passed](images/fulltext-gates.jpg)
*Both calibration rounds passed (κ 0.80); the AI run is next.*

> **In the test.** 21 included and 15 excluded (8 for E1, 7 for FT1); 5 disagreements between the
> AI and a person went to Chen.

## 6. Data charting

You write the charting form; the reviewers and the AI pilot it on the same papers; then the AI
charts every included source and a person checks every value.

1. Press **Edit the form**. One table row per field: name, type (`text`, `number`,
   `category: a | b`, `list`) and a description the AI follows. The test used 8 fields.
2. Press **Confirm the charting form**. Changing it later makes a new version, and the pilot starts
   again.
3. Press **New pilot round** (3 papers). Both reviewers fill the value of every field; import.
4. Press **AI charts the pilot sources**. The pilot passes when the AI agrees with the reviewers on
   at least 80% of all the pilot's values (the window lists the fields below 80%); after three
   failed rounds **New pilot round** is grey and the window asks you to make the form clearer and
   confirm it again (the new form version starts the pilot again).

![The charting form open in the editor](images/form-editor.jpg)
*The form is a table of fields, edited in the page.*

![Data charting: pilot round 3 did not pass](images/pilot-failed.jpg)
*Three pilot rounds failed: the window asks for a clearer form.*

> **In the test the pilot did not pass at first.** The AI agreed with the reviewers on 50%, 67%
> and 71% of the values in the three rounds of the revised form: many of its answers had been set
> aside because their quote was not found in the paper, and several fields (study design,
> evidence stage, human in the loop) are judgement calls. The run went on with
> `litreview extract run --force` on the command line, which the window lists as a deviation to
> justify in the Methods. With the default `require_quotes = false` a value whose quote is not
> found is kept for the checker; with it, the same review passes the pilot in round 2 at 88%,
> with no forced run.

5. Press **AI charts every included source**.
6. Press **Send checking sheets**. For each value the reviewer writes `correct`, or `wrong` and the
   right value (`NR` if the paper does not report it). The sheet shows the AI's quote next to each
   value; when the quote was not found in the paper, the evidence column ends with
   `[quote not found in the text]`, so check that value against the paper. In Settings, "An AI
   value needs its quote found in the paper" makes such values count as not reported instead (the
   checker then enters them).
7. Import, then **Send disagreements to the adjudicator** and import. The stage is done when every
   value is final; the table is in `data/extraction/table.csv`.

![Data charting done: 21 sources of evidence charted](images/charting-done.jpg)
*21 sources charted; every value checked by a person.*

## 7. Reports and results

The reports are written from the data, with a paragraph for the Methods; regenerate them after any
change.

1. Press **Reports** at the top: the status page opens, linked to the PRISMA-ScR flow diagram and
   one page per stage.
2. Press **Export**: everything goes to `results/`, starting with `results/README.md`.
3. Read the **Deviations from the guidelines** box: each one is a setting weaker than PRISMA-ScR or
   JBI ask, to fix or to justify in the Methods. The test had two: no registration number, and the
   forced charting run.

![The PRISMA flow diagram of the test](images/report-prisma.jpg)
*The PRISMA-ScR flow diagram the test produced: 130 records, 90 screened, 38 sought, 36 assessed,
21 included.*

## When something does not go

| What you see | What to do |
| --- | --- |
| A button is grey | Read the line under it: it says what must happen first. |
| **Import sheets** is grey although the sheets are in the inbox | Come back to the window (it looks again) or press refresh at the top right. |
| "Something needs fixing" after an import | The message names each row and column to correct; fix the sheet in `sheets/inbox` and import again. The other sheets were imported. |
| A calibration round did not pass | Discuss the disagreements, clarify the criteria if needed (then amend the protocol), and start a new round. |
| You need to change the protocol or a prompt after the lock | Edit it, then **Amend the protocol** with the reason; the stages it affects calibrate again. |
| The AI cannot be reached | Check the key in **Settings** and your OpenRouter credit. |
