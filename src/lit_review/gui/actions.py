"""What the GUI offers at each stage: the actions, the parameters each asks for, and the
litreview command each runs (the page, server.py, shows them). Every action is a `litreview`
command (or a file to open), so the GUI checks, records and gates exactly what the command
line does."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from lit_review import preparation as prep
from lit_review.core.project import Project
from lit_review.stages import retrieval

# no kind asks for a file or a folder: files go into the project's fixed folders (sheets/inbox,
# searches/, fulltexts/) and the actions take them from there
Kind = Literal["text", "multiline", "int", "date", "choice", "bool", "papers", "search", "export",
               "sheet"]


@dataclass(frozen=True)
class Param:
    name: str
    label: str
    kind: Kind = "text"
    required: bool = True
    choices: tuple[str, ...] = ()  # kind "sheet": the stage whose sheets are offered; "search": ("all",) for every search
    default: str | int | bool | None = None
    help: str = ""


@dataclass(frozen=True)
class Action:
    key: str  # unique, e.g. "screen-run-abstract"
    label: str
    command: tuple[str, ...] = ()  # the fixed part of the litreview command
    params: tuple[Param, ...] = ()
    opens: str = ""  # instead of a command: a file of the project to open (e.g. protocol/criteria.md)
    form: str = ""  # instead of a command: the file `opens` filled in a form (settings)
    if_exists: bool = False  # shown only when the file `opens` exists
    help: str = ""
    confirm: str = ""  # asked before the command runs
    flags: dict[str, str] = field(default_factory=dict)  # param name -> command option (e.g. "--round")

    def argv(self, values: dict) -> list[str]:
        """The litreview arguments for the values the user gave; ValueError if one is missing."""
        out = list(self.command)
        for p in self.params:
            v = values.get(p.name)
            if p.kind == "bool":
                if v:
                    out.append(self.flags[p.name])
                continue
            if v in (None, "", []):
                if p.required:
                    raise ValueError(f"{p.label}: required")
                continue
            if p.kind == "papers":
                out += [str(x) for x in v]
            elif p.name in self.flags:
                out += [self.flags[p.name], str(v)]
            else:
                out.append(str(v))
        return out


ROUND = Param("round", "Search round", "int", default=1,
              help="1 = the first search; 2, 3 ... = update searches later (only their new records are screened)")
IMPORT = Action("import", "Import returned sheets", ("import",),
                help="Reads every filled sheet in sheets/inbox (each sheet says what it is for); the imported "
                     "ones move to sheets/imported/. A sheet with mistakes stays in sheets/inbox and its mistakes "
                     "are listed: fix them and import again.")


def _withdraw_sheet(stage: str) -> Action:
    return Action(f"sheet-withdraw-{stage}", "Withdraw a sheet not returned", ("withdraw",),
                  (Param("sheet", "Sheet", "sheet", choices=(stage,)),),
                  confirm="Withdraw this sheet? If the reviewer fills it in later, it can no longer be imported.",
                  help="For a sheet sent by mistake, to the wrong person, or that will not come back: its rows "
                       "count as not sent, so the next \"Send\" puts them on a new sheet; the file moves to "
                       "sheets/withdrawn/ and can no longer be imported. Only sheets nothing was imported from "
                       "are listed; the sheets of a calibration, validation or pilot round are withdrawn with "
                       "the round.")


def _screening(stage: str) -> list[list[Action]]:
    """In rows of related actions, in the order they are used."""
    what = "titles and abstracts" if stage == "abstract" else "full texts"
    return [
        [Action(f"calibrate-{stage}", "New calibration round", ("calibrate", "new", stage),
               help=f"A pilot before screening, to check that both reviewers read the criteria the same way. "
                    f"Run draws a random sample of {what} (25 by default, Review settings) and writes one sheet "
                    f"per reviewer to sheets/outbox: the same papers, screened independently and blind to the "
                    f"AI. When the filled sheets are imported, the agreement and Cohen's kappa between the two "
                    f"are computed: the round passes at >= 75% agreement and kappa >= 0.80 (by default two "
                    f"rounds must pass). If it fails, discuss the disagreements, sharpen the prompt if needed "
                    f"and start another round."),
        Action(f"calibrate-withdraw-{stage}", "Withdraw the unfinished calibration round",
               ("calibrate", "withdraw", stage),
               confirm="Withdraw the unfinished calibration round? Sheets the reviewers already filled in "
                       "for it can no longer be imported.",
               help="For a round drawn by mistake or abandoned: it no longer counts, its papers can be drawn "
                    "again and its sheets move to sheets/withdrawn/ (they can no longer be imported). The round "
                    "stays on record.")],
        [Action(f"validate-new-{stage}", "New validation set (optional)", ("validate", "new", stage),
               help="Optional (Review settings: validation required). Reviewers screen a random set, the "
                    "reference the AI is checked against (kappa, sensitivity), before it screens every record."),
        Action(f"validate-withdraw-{stage}", "Withdraw the unfinished validation set",
               ("validate", "withdraw", stage),
               confirm="Withdraw the unfinished validation set? Sheets the reviewers already filled in for it "
                       "can no longer be imported.",
               help="For a set drawn by mistake or abandoned: it no longer counts, its papers can be drawn "
                    "again and its sheets move to sheets/withdrawn/ (they can no longer be imported). The set "
                    "stays on record.")],
        [Action(f"validate-ai-{stage}", "AI screens the validation set (optional)", ("validate", "run-ai", stage),
               help="Compares the AI with the reviewers' consensus (kappa, sensitivity)."),
        Action(f"screen-run-{stage}", "AI screens every record", ("screen", "run", stage),
               help="Once calibration has passed (and validation, when it is required in the Review settings).")],
        [Action(f"screen-export-{stage}", "Send screening sheets", ("screen", "export", stage),
                help="Sheets for the people the human policy asks for."),
         _withdraw_sheet(stage)],
        [Action(f"adjudicate-{stage}", "Send disagreements to the adjudicator", ("adjudicate", stage)), IMPORT],
    ]


def _judged(stage: str, command: str, opens: str, what: str) -> list[list[Action]]:
    return [[Action(f"{command}-open", f"Edit {opens}", opens=opens)],
            [Action(f"{command}-export", f"Send {what} sheets", (command, "export"),
                    help="One sheet per reviewer, blind (the first time, writes a template to edit)."),
             _withdraw_sheet(stage)],
            [Action(f"{command}-adjudicate", "Send disagreements to the adjudicator", (command, "adjudicate")), IMPORT]]


def _extraction(scoping: bool) -> list[list[Action]]:
    """Data charting (scoping review) or data extraction (systematic review): the same commands."""
    form, pilot, every = (("charting form", "AI charts the pilot sources", "AI charts every included source of evidence")
                          if scoping else ("extraction form", "AI extracts the pilot studies",
                                           "AI extracts every included study"))
    return [
        [Action("open-form", "Edit protocol/extraction_form.md", opens="protocol/extraction_form.md"),
         Action("form-confirm", f"Confirm the {form}", ("form", "confirm"),
                help="The first time, writes a template to protocol/extraction_form.md.")],
        [Action("pilot-new", "New pilot round", ("extract", "pilot", "new")),
         Action("pilot-withdraw", "Withdraw the unfinished pilot round", ("extract", "pilot", "withdraw"),
               confirm="Withdraw the unfinished pilot round? Sheets the reviewers already filled in for it can "
                       "no longer be imported.",
               help="For a round drawn by mistake or abandoned: it no longer counts (nor toward the most "
                    "rounds), its papers can be drawn again and its sheets move to sheets/withdrawn/ (they can "
                    "no longer be imported). The round stays on record.")],
        [Action("pilot-ai", pilot, ("extract", "pilot", "run-ai")),
         Action("extract-run", every, ("extract", "run"), help="Once the pilot has passed.")],
        [Action("extract-export", "Send checking sheets", ("extract", "export")), _withdraw_sheet("extraction")],
        [Action("extract-adjudicate", "Send disagreements to the adjudicator", ("extract", "adjudicate")), IMPORT],
    ]


EXTRACTION = {"scoping": _extraction(True), "systematic": _extraction(False)}

# the actions of each stage in rows of related ones, in the order they are used
STAGE_ROWS: dict[str, list[list[Action]]] = {
    "protocol": [
        [Action("form-settings", "Review settings (reviewers, registration, AI models)…", opens="review.toml",
                form="settings", help="The main settings of review.toml, as a form."),
         Action("open-settings", "Edit review.toml (every setting)", opens="review.toml")],
        [Action("open-protocol", "Edit protocol/protocol.md (the protocol)", opens="protocol/protocol.md"),
         Action("open-criteria", "Edit protocol/criteria.md (a project made before the prompts)",
                opens="protocol/criteria.md", if_exists=True)],
        [Action("open-prompt-abstract", "Edit protocol/prompts/abstract.md (title and abstract screening)",
                opens="protocol/prompts/abstract.md",
                help="The whole prompt of title and abstract screening: the criteria (I1.., E1..), the rules, examples."),
         Action("open-prompt-fulltext", "Edit protocol/prompts/fulltext.md (full-text screening)",
                opens="protocol/prompts/fulltext.md",
                help="The whole prompt of full-text screening: the same I and E criteria, FT1.., the rules, examples.")],
        [Action("protocol-draft-prompts", "AI writes the screening prompts from the protocol",
                ("protocol", "draft-prompts"),
                confirm="The AI reads protocol/protocol.md and rewrites both screening prompts (about a minute). "
                        "The prompts there now are kept in protocol/prompts/previous/. If the protocol is locked "
                        "already, screening uses the new prompts only once you amend it. Go on?",
                help="Write protocol/protocol.md first (the question and the eligibility criteria). The AI drafts "
                     "protocol/prompts/abstract.md and fulltext.md: the criteria, decision rules and examples, "
                     "following protocol/prompts/drafting.md. Read and edit both, then lock (or amend). The model "
                     "is in Review settings, AI models."),
         Action("open-drafting", "Edit protocol/prompts/drafting.md (how the AI writes the prompts)",
                opens="protocol/prompts/drafting.md",
                help="The instructions the AI gets to write the screening prompts. Empty it to go back to the "
                     "default.")],
        [Action("protocol-lock", "Lock the protocol", ("protocol", "lock"),
                help="Screening cannot start before the lock."),
         Action("protocol-amend", "Amend the protocol", ("protocol", "amend"),
                (Param("reason", "Why the protocol changes", "multiline"),), flags={"reason": "--reason"},
                help="Calibration and validation of the stages it affects start again.")],
    ],
    "identification": [
        [Action("search-run", "Search a database through its API", ("search", "run"),
                (Param("source", "Database", "choice", choices=("pubmed", "europepmc", "arxiv")), ROUND,
                 Param("query", "Search strategy, exactly as it is to run", "multiline"),
                 Param("date_from", "Published from", "date", required=False,
                       help="Tick to limit the search to papers published on or after this date."),
                 Param("date_to", "Published to", "date", required=False,
                       help="Tick to limit the search to papers published on or before this date."),
                 Param("max", "Refuse more hits than", "int", default=10000,
                       help="If the database reports more hits, nothing is downloaded: narrow the query, split it by "
                            "date, or raise this.")),
                flags={"source": "--source", "round": "--round", "query": "--query", "date_from": "--from",
                       "date_to": "--to", "max": "--max"}),
         Action("search-add", "Import a database export", ("search", "add"),
                (Param("file", "Export (from the searches folder)", "export",
                       help="Put the export (RIS, PubMed MEDLINE, BibTeX or CSV) in the project's searches folder "
                            "first (\"Open the searches folder\"); once imported it moves to searches/imported/."),
                 Param("source", "Database (e.g. Embase, Web of Science)", required=False,
                       help="Empty: read from the file (the RIS database tag, or a database named in the file name)."),
                 ROUND,
                 Param("date", "When the search ran", "date", default="today"),
                 Param("query", "Search strategy, exactly as run", "multiline", required=False,
                       help="Copy it from the database's search history. Empty: the search is imported and listed as "
                            "a deviation until you add it (Add a search strategy)."),
                 Param("other", "Other method (citation searching, websites, ...); empty for a database", required=False)),
                flags={"source": "--source", "round": "--round", "date": "--date", "query": "--query",
                       "other": "--other"})],
        [Action("search-strategy", "Add a search strategy", ("search", "strategy"),
                (Param("search", "Search imported without its strategy", "search"),
                 Param("query", "Search strategy, exactly as run", "multiline")),
                flags={"query": "--query"}, help="For a search imported without its strategy (PRISMA 2020 item 7)."),
         Action("search-withdraw", "Withdraw a search", ("search", "withdraw"),
                (Param("search", "Search", "search", choices=("all",)),),
                confirm="Withdraw this search? Its records leave the review and deduplication runs again.",
                help="For a wrong export or a search imported twice, only before title and abstract screening "
                     "has begun (no calibration round, sheet or AI decision yet). Its records leave the review "
                     "and deduplication runs again; the search stays on record, marked withdrawn. To redo it, "
                     "import the right file.")],
        [Action("open-searches", "Open the searches folder (put exports here)", opens="searches"),
         Action("dedup", "Deduplicate", ("dedup",), help="Run after every new search.")],
    ],
    "abstract": _screening("abstract"),
    "retrieval": [
        [Action("fulltext-retrieve", "Download open-access full texts", ("fulltext", "retrieve")),
         Action("fulltext-list", "List the full texts to find (by number)", ("fulltext", "list"),
                help="Writes fulltexts/to-find.csv: each paper whose full text is still missing, with its number "
                     "and a link. Save each full text in the fulltexts folder as <number>.pdf (e.g. 12.pdf), "
                     "then \"Upload the full texts in the fulltexts folder\".")],
        [Action("open-fulltexts", "Open the fulltexts folder (put PDFs here)", opens="fulltexts"),
         Action("fulltext-upload-folder", "Upload the full texts in the fulltexts folder",
                ("fulltext", "upload-folder"),
                help="Each file named by the paper's number: 12.pdf is the full text of paper 12 (PDF, JATS XML "
                     "or HTML; the numbers are in fulltexts/to-find.csv). Papers that already have a full text "
                     "are skipped; files that name no paper are listed.")],
        [Action("fulltext-unavailable", "Mark full texts unavailable", ("fulltext", "unavailable"),
                (Param("papers", "Papers (tick every one with the same reason)", "papers"),
                 Param("reason", "Reason", "choice", choices=tuple(retrieval.REASONS)),
                 Param("note", "Note (required for 'other')", required=False)),
                flags={"reason": "--reason", "note": "--note"}),
         Action("fulltext-parse", "Parse full texts", ("fulltext", "parse"))],
    ],
    "fulltext": _screening("fulltext"),
    "extraction": EXTRACTION["systematic"],
    "appraisal": _judged("appraisal", "appraise", "protocol/appraisal_tool.md", "appraisal"),
    "effects": _judged("effects", "effects", "protocol/outcomes.md", "effect-data"),
    "certainty": _judged("certainty", "certainty", "protocol/outcomes.md", "GRADE")[1:],
}

REPORT = Action("report", "Make the reports", ("report",))
EXPORT = Action("export", "Export results and figures", ("export",))


def rows(stage: str, review_type: str = "systematic") -> list[list[Action]]:
    """The actions of a stage in rows of related ones, named as in this type of review."""
    return EXTRACTION[review_type] if stage == "extraction" else STAGE_ROWS.get(stage, [])


def for_stage(stage: str, review_type: str = "systematic") -> list[Action]:
    """The actions of a stage, named as in this type of review."""
    return [a for row in rows(stage, review_type) for a in row]


# --- how the page shows them: groups of related actions, in the order they are used ----------
# stage -> [(title, what the group is for, [action key, or (key, a shorter label within the group)])]

def _screening_groups(s: str) -> list:
    return [
        ("Calibration", ("Both reviewers screen the same random papers, blind to the AI, until they agree "
                        "(agreement ≥ 75%, κ ≥ 0.80). Required."),
         [(f"calibrate-{s}", "New calibration round"), (f"calibrate-withdraw-{s}", "Withdraw the unfinished round")]),
        ("Validation", ("Optional: the AI against the reviewers' consensus on a random set, before it screens "
                       "everything."),
         [(f"validate-new-{s}", "New validation set"), (f"validate-ai-{s}", "AI screens the validation set"),
          (f"validate-withdraw-{s}", "Withdraw the unfinished set")]),
        ("AI screening", "The AI screens every record once calibration has passed.", [f"screen-run-{s}"]),
        ("People", ("Sheets for the reviewers (what the AI was unsure about) and the adjudicator; filled sheets "
                   "go back in sheets/inbox."),
         [f"screen-export-{s}", f"adjudicate-{s}", "import", f"sheet-withdraw-{s}"]),
    ]


def _judged_groups(stage: str, command: str, what: str) -> list:
    return [(what, "The template to fill in once, before the sheets.", [f"{command}-open"]),
            ("People", "Two reviewers judge every item, blind; disagreements go to the adjudicator.",
             [f"{command}-export", f"{command}-adjudicate", "import", f"sheet-withdraw-{stage}"])]


GROUPS: dict[str, list] = {
    "protocol": [
        ("Settings", "Reviewers, adjudicator, registration, the AI models and the AI key.",
         [("form-settings", "Review settings…"), ("open-settings", "Edit review.toml (every setting)")]),
        ("Protocol and prompts", ("Write the protocol; the AI drafts the two screening prompts from it; read and "
                                 "edit both."),
         [("open-protocol", "Edit the protocol (protocol.md)"),
          ("protocol-draft-prompts", "AI writes the screening prompts"),
          ("open-drafting", "Edit how the AI writes them"),
          ("open-prompt-abstract", "Edit the title and abstract prompt"),
          ("open-prompt-fulltext", "Edit the full-text prompt"),
          ("open-criteria", "Edit criteria.md")]),
        ("Lock", "Screening starts once the protocol is locked; every later change is an amendment.",
         ["protocol-lock", "protocol-amend"]),
    ],
    "identification": [
        ("Search", ("Put database exports in the searches folder, then import them; or search a database through "
                   "its API."),
         [("open-searches", "Open the searches folder"), "search-add", "search-run"]),
        ("Deduplicate", "After every new search.", ["dedup"]),
        ("Fix a search", "Before screening starts.", ["search-strategy", "search-withdraw"]),
    ],
    "abstract": _screening_groups("abstract"),
    "retrieval": [
        ("Get the full texts", ("Download what is open access; find the rest by hand, saved in the fulltexts "
                               "folder as <number>.pdf."),
         ["fulltext-retrieve", "fulltext-list", ("open-fulltexts", "Open the fulltexts folder"),
          ("fulltext-upload-folder", "Upload the full texts in the folder")]),
        ("Not found", "Full texts that cannot be had, with the reason (PRISMA flow diagram).",
         ["fulltext-unavailable"]),
        ("Prepare", "Turn the full texts into text for screening.", ["fulltext-parse"]),
    ],
    "fulltext": _screening_groups("fulltext"),
    "extraction": [
        ("Form", "The fields to extract, in protocol/extraction_form.md; confirm it after every change.",
         [("open-form", "Edit the form"), "form-confirm"]),
        ("Pilot", "The reviewers and the AI extract the same few papers until they agree. Required.",
         ["pilot-new", "pilot-ai", ("pilot-withdraw", "Withdraw the unfinished round")]),
        ("AI extraction", "Once the pilot has passed.", ["extract-run"]),
        ("People", "A reviewer checks every AI record; corrections in dispute go to the adjudicator.",
         ["extract-export", "extract-adjudicate", "import", "sheet-withdraw-extraction"]),
    ],
    "appraisal": _judged_groups("appraisal", "appraise", "Appraisal tool"),
    "effects": _judged_groups("effects", "effects", "Outcomes"),
    "certainty": _judged_groups("certainty", "certainty", "GRADE")[1:],
}


def groups(stage: str, review_type: str = "systematic") -> list[tuple[str, str, list[tuple[Action, str]]]]:
    """The stage's actions in groups: (title, what for, [(action, label shown)]). Every action of
    the stage is in one group."""
    by_key = {a.key: a for a in for_stage(stage, review_type)}
    out = []
    for title, note, items in GROUPS.get(stage, []):
        shown = []
        for item in items:
            key, label = (item, None) if isinstance(item, str) else item
            if key in by_key:
                shown.append((by_key[key], label or by_key[key].label))
        out.append((title, note, shown))
    return out


def next_actions(stage: str, command: str, review_type: str = "systematic") -> list[Action]:
    """The actions a `status` next step names: one for a command, one per file for "edit A and B"."""
    if command.startswith(("edit ", "revise ")):
        actions = for_stage(stage, review_type)
        paths = [w.rstrip(",") for w in command.split()[1:] if "/" in w or "." in w]
        return [a for a in (next((a for a in actions if a.opens == p), None) for p in paths) if a]
    a = next_action(stage, command, review_type)
    return [a] if a else []


def next_action(stage: str, command: str, review_type: str = "systematic") -> Action | None:
    """The action a `status` next step names ("litreview screen run abstract", "edit
    protocol/criteria.md", "litreview import <filled sheet>"): for a file, its form if it has one."""
    actions = for_stage(stage, review_type)
    if command.startswith(("edit ", "revise ")):
        path = command.split()[1].rstrip(",")
        return next((a for a in actions if a.opens == path), None)
    words = command.removeprefix("litreview ").split()
    if words[:1] == ["import"]:
        return IMPORT
    return next((a for a in actions if a.command and tuple(words[:len(a.command)]) == a.command), None)


def default(p: Param) -> str | int | bool | None:
    return date.today().isoformat() if p.default == "today" else p.default


def _describe_search(r) -> str:
    return f"{r.run.source}, round {prep.search_round(r)}, {len(r.papers):,} records, {r.run.run_at:%Y-%m-%d}"


def searches(project: Project) -> list[tuple[str, str]]:
    """(search id, description) of every search."""
    return [(r.run.provenance.run_id, _describe_search(r)) for r in prep.searches(project.data)]


def searches_without_strategy(project: Project) -> list[tuple[str, str]]:
    """(search id, description) of the searches imported without their strategy."""
    from lit_review.stages import identification
    return [(r.run.provenance.run_id, _describe_search(r)) for r in identification.without_strategy(project)]


def sheets_to_withdraw(project: Project, stage: str) -> list[tuple[str, str]]:
    """(sheet, description) of the stage's sent sheets that can be withdrawn."""
    from lit_review.core import sheets
    return [(s.sheet, f"{s.sheet}  ({s.reviewer}, {len(s.rows)} rows, {s.created_at[:10]})")
            for s in sheets.withdrawable(project, stage)]


def exports_to_import(project: Project) -> list:
    """The files in the project's searches folder (not imported yet: imported ones move away)."""
    project.folders()
    return sorted((f for f in project.searches.iterdir() if f.is_file() and not f.name.startswith(".")),
                  key=lambda f: f.name.lower())


def search_rounds(project: Project) -> list[int]:
    return [prep.search_round(r) for r in prep.searches(project.data)]


def papers_without_fulltext(project: Project) -> list[tuple[str, str]]:
    """(paper id, "number. title") of the abstract includes without a retrieved full text, by number."""
    rs, papers = prep.retrievals(project.data), {p.paper_id: p for p in prep.papers(project.data)}
    ns = prep.numbers(project.data)
    return [(pid, f"{ns[pid]}. {papers[pid].title}") for pid in sorted(retrieval.sought(project), key=ns.get)
            if pid in papers and (pid not in rs or rs[pid].status != "retrieved")]
