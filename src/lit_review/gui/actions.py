"""What the GUI offers at each stage: the actions, the parameters each asks for, and the
litreview command each runs. No Qt here, so the catalogue is tested without a display. Every
action is a `litreview` command (or a file to open), so the GUI checks, records and gates
exactly what the command line does."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from lit_review import preparation as prep
from lit_review.core.project import Project
from lit_review.stages import retrieval

Kind = Literal["text", "multiline", "int", "date", "choice", "file", "files", "folder", "bool", "papers", "search",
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
    filter: str = ""  # file dialogs: e.g. "Exports (*.ris *.txt *.nbib *.bib *.csv)"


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
            if p.kind in ("files", "papers"):
                out += [str(x) for x in v]
            elif p.name in self.flags:
                out += [self.flags[p.name], str(v)]
            else:
                out.append(str(v))
        return out


ROUND = Param("round", "Search round", "int", default=1,
              help="1 = the first search; 2, 3 ... = update searches later (only their new records are screened)")
FORCE = Param("force", "Run although the gate has not passed (reported as a deviation)", "bool", required=False)
GIVEN = Param("papers", "Papers chosen by the team", "file", required=False, filter="CSV (*.csv *.txt)",
              help="Usually leave empty: the papers are drawn at random. Give a CSV only when the team has "
                   "chosen the papers itself: a column paper_id (required) and optionally reviewer "
                   "(empty = both reviewers screen that paper).")

IMPORT = Action("import", "Import returned sheets", ("import",),
                (Param("files", "Filled sheets (sheets/inbox)", "files", filter="Sheets (*.csv)"),),
                help="Any returned sheet: the sheet says what it is for.")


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
        [Action(f"calibrate-{stage}", "New calibration round", ("calibrate", "new", stage), (GIVEN,),
               help=f"A pilot before screening, to check that both reviewers read the criteria the same way. "
                    f"Run draws a random sample of {what} (25 by default, Review settings) and writes one sheet "
                    f"per reviewer to sheets/outbox: the same papers, screened independently and blind to the "
                    f"AI. When the filled sheets are imported, the agreement and Cohen's kappa between the two "
                    f"are computed: the round passes at >= 75% agreement and kappa >= 0.80 (by default two "
                    f"rounds must pass). If it fails, discuss the disagreements, sharpen the prompt if needed "
                    f"and start another round.",
               flags={"papers": "--papers"}),
        Action(f"calibrate-withdraw-{stage}", "Withdraw the unfinished calibration round",
               ("calibrate", "withdraw", stage),
               confirm="Withdraw the unfinished calibration round? Sheets the reviewers already filled in "
                       "for it can no longer be imported.",
               help="For a round drawn by mistake or abandoned: it no longer counts, its papers can be drawn "
                    "again and its sheets move to sheets/withdrawn/ (they can no longer be imported). The round "
                    "stays on record.")],
        [Action(f"validate-new-{stage}", "New validation set", ("validate", "new", stage), (GIVEN, FORCE),
               help="Reviewers screen a new random set: the reference the AI is checked against.",
               flags={"papers": "--papers", "force": "--force"}),
        Action(f"validate-withdraw-{stage}", "Withdraw the unfinished validation set",
               ("validate", "withdraw", stage),
               confirm="Withdraw the unfinished validation set? Sheets the reviewers already filled in for it "
                       "can no longer be imported.",
               help="For a set drawn by mistake or abandoned: it no longer counts, its papers can be drawn "
                    "again and its sheets move to sheets/withdrawn/ (they can no longer be imported). The set "
                    "stays on record.")],
        [Action(f"validate-ai-{stage}", "AI screens the validation set", ("validate", "run-ai", stage),
               help="Compares the AI with the reviewers' consensus (kappa, sensitivity)."),
        Action(f"screen-run-{stage}", "AI screens every record", ("screen", "run", stage), (FORCE,),
               help="Refused until calibration and validation have passed, unless forced.",
               flags={"force": "--force"})],
        [Action(f"screen-export-{stage}", "Send screening sheets", ("screen", "export", stage),
                help="Sheets for the people the human policy asks for."),
         _withdraw_sheet(stage)],
        [Action(f"adjudicate-{stage}", "Send disagreements to the adjudicator", ("adjudicate", stage)), IMPORT],
    ]


def _judged(stage: str, command: str, opens: str, what: str) -> list[list[Action]]:
    return [[Action(f"{command}-open", f"Open {opens}", opens=opens)],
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
        [Action("open-form", "Open protocol/extraction_form.md", opens="protocol/extraction_form.md"),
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
         Action("extract-run", every, ("extract", "run"), (FORCE,), flags={"force": "--force"})],
        [Action("extract-export", "Send checking sheets", ("extract", "export")), _withdraw_sheet("extraction")],
        [Action("extract-adjudicate", "Send disagreements to the adjudicator", ("extract", "adjudicate")), IMPORT],
    ]


EXTRACTION = {"scoping": _extraction(True), "systematic": _extraction(False)}

# the actions of each stage in rows of related ones, in the order they are used
STAGE_ROWS: dict[str, list[list[Action]]] = {
    "protocol": [
        [Action("form-settings", "Review settings (reviewers, registration, AI models)…", opens="review.toml",
                form="settings", help="The main settings of review.toml, as a form."),
         Action("open-settings", "Open review.toml as a file (every setting)", opens="review.toml")],
        [Action("open-protocol", "Open protocol/protocol.md (the protocol)", opens="protocol/protocol.md"),
         Action("open-criteria", "Open protocol/criteria.md (a project made before the prompts)",
                opens="protocol/criteria.md", if_exists=True)],
        [Action("open-prompt-abstract", "Open protocol/prompts/abstract.md (title and abstract screening)",
                opens="protocol/prompts/abstract.md",
                help="The whole prompt of title and abstract screening: the criteria (I1.., E1..), the rules, examples."),
         Action("open-prompt-fulltext", "Open protocol/prompts/fulltext.md (full-text screening)",
                opens="protocol/prompts/fulltext.md",
                help="The whole prompt of full-text screening: the same I and E criteria, FT1.., the rules, examples.")],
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
                (Param("file", "Export file (RIS, PubMed MEDLINE, BibTeX or CSV)", "file",
                       filter="Exports (*.ris *.txt *.nbib *.bib *.csv);;All files (*)"),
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
        [Action("dedup", "Deduplicate", ("dedup",), help="Run after every new search.")],
    ],
    "abstract": _screening("abstract"),
    "retrieval": [
        [Action("fulltext-retrieve", "Download open-access full texts", ("fulltext", "retrieve")),
         Action("fulltext-list", "List the full texts to find (by number)", ("fulltext", "list"),
                help="Writes sheets/outbox/fulltexts-to-find.csv: each paper whose full text is still missing, "
                     "with its number and a link. Save each full text as <number>.pdf (e.g. 12.pdf) in one "
                     "folder, then \"Upload a folder of full texts\".")],
        [Action("fulltext-upload-folder", "Upload a folder of full texts", ("fulltext", "upload-folder"),
                (Param("folder", "Folder of full texts named by number (12.pdf)", "folder"),),
                help="Each file named by the paper's number: 12.pdf is the full text of paper 12 (PDF, JATS XML "
                     "or HTML; the numbers are in \"List the full texts to find\"). x"),
         Action("fulltext-unavailable", "Mark full texts unavailable", ("fulltext", "unavailable"),
                (Param("papers", "Papers (tick every one with the same reason)", "papers"), Param("reason", "Reason", "choice", choices=tuple(retrieval.REASONS)),
                 Param("note", "Note (required for 'other')", required=False)),
                flags={"reason": "--reason", "note": "--note"})],
        [Action("fulltext-parse", "Parse full texts", ("fulltext", "parse"))],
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


def papers_without_fulltext(project: Project) -> list[tuple[str, str]]:
    """(paper id, "number. title") of the abstract includes without a retrieved full text, by number."""
    rs, papers = prep.retrievals(project.data), {p.paper_id: p for p in prep.papers(project.data)}
    ns = prep.numbers(project.data)
    return [(pid, f"{ns[pid]}. {papers[pid].title}") for pid in sorted(retrieval.sought(project), key=ns.get)
            if pid in papers and (pid not in rs or rs[pid].status != "retrieved")]
