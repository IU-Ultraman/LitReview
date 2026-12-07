"""The main settings of review.toml as a form (used by the GUI), read into values and written
back. review.toml keeps its comments and every other setting (tomlkit); a change is checked
against the settings schema before it is written.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from typing import Any, Literal

import tomlkit

from lit_review.core.config import Config, _merge, default_text, defaults
from lit_review.core.project import CONFIG, Project

# --- review.toml -----------------------------------------------------------------


@dataclass(frozen=True)
class Setting:
    path: tuple[str, ...]  # the keys in review.toml, e.g. ("llm", "models", "screening.judge")
    label: str
    kind: Literal["text", "names", "fields", "choice", "model", "bool", "int", "float"] = "text"
    choices: tuple = ()  # a choice (or an int with fixed values)
    labels: tuple = ()  # what the form shows for each choice (default: the choice itself)
    help: str = ""
    group: str = "Review"  # a heading within the tab
    systematic: bool | None = None  # only for this type of review (None: both)
    tab: str = "Review"

    @property
    def key(self) -> str:
        return ".".join(self.path)


STRATEGY_HELP = ("single: model A only; the papers it is unsure about go to a person. dual: models A and B; when "
                 "they disagree or either is unsure, each reconsiders with the other's reasoning, then a judge.")
TASK_NAMES = {"abstract": "title and abstract screening", "fulltext": "full-text screening",
              "extraction": "data extraction"}


def _ai(task: str, roles: list[tuple[str, str]], note: str) -> list[Setting]:
    group = TASK_NAMES[task].capitalize()
    return [Setting(("llm", "strategy", task), "Strategy", "choice", ("single", "dual"),
                    help=STRATEGY_HELP + " " + note, group=group, tab="AI models"),
            *[Setting(("llm", "models", f"{task}.{role}"), label, "model", group=group, tab="AI models")
              for role, label in roles]]


def _screening(stage: str) -> list[Setting]:
    """Calibration, validation and the full run of a screening stage."""
    tab, p = TASK_NAMES[stage].capitalize(), ("stages", stage)
    cal = lambda k, label, kind="text", choices=(), help_="": Setting(
        (*p, "calibration", k), label, kind, choices, help_, "Calibration (the two reviewers, before screening)", tab=tab)
    val = lambda k, label, kind="text", choices=(), help_="": Setting(
        (*p, "validation", k), label, kind, choices, help_, "Validation (the AI against the reviewers)", tab=tab)
    run = lambda k, label, kind="text", choices=(), help_="": Setting(
        (*p, "screening", k), label, kind, choices, help_, "Screening every record", tab=tab)
    return [
        cal("round_size", "Papers per round", "int", help_="JBI: 25 titles and abstracts per round."),
        cal("min_rounds", "Rounds at least", "int"),
        cal("blind", "Reviewers do not see the AI decision", "bool"),
        cal("kappa_threshold", "Cohen's kappa at least", "float", help_="Between the two reviewers."),
        cal("agreement_threshold", "Agreement at least", "float", help_="JBI: start screening at 75% agreement."),
        cal("gate_on", "Passes on", "choice", ("latest", "pooled"),
            "latest: the latest round must pass; pooled: all rounds together."),
        val("required", "Required before the AI screens every record", "bool",
            help_="Off (the default): validation is optional; the AI screens every record once calibration has "
                  "passed. On: the full run waits until the AI has passed the validation set."),
        val("size", "Validation papers", "int"),
        val("reviewers_per_paper", "Reviewers per paper", "int", (1, 2),
            "2: both reviewers label every paper and their disagreements are adjudicated."),
        val("blind", "Reviewers do not see the AI decision", "bool"),
        val("kappa_threshold", "Cohen's kappa at least", "float", help_="The AI against the reviewers' consensus."),
        val("min_sensitivity", "Sensitivity at least", "float",
            help_="Share of the consensus includes the AI does not exclude."),
        val("unsure", "An AI unsure counts as", "choice", ("as_include", "as_labelled", "drop", "leaning"),
            "as_include: as include; as_labelled: as a third label; drop: left out; leaning: as the decision the "
            "AI leaned to (as 2026 scored it)."),
        run("human_policy", "Who screens besides the AI", "choice",
            ("ai_as_second_reviewer", "dual_human", "ai_plus_uncertain"),
            "ai_as_second_reviewer: one reviewer screens every record, the AI is the second; dual_human: both "
            "reviewers screen every record; ai_plus_uncertain: the AI screens, a person checks what it is unsure "
            "about."),
        run("route_to_human", "AI labels sent to a person (ai_plus_uncertain)", "names", help_="One per line."),
        run("audit_fraction", "Share of AI-only excludes re-checked (ai_plus_uncertain)", "float"),
        run("require_reasons", "Decisions that must name the failed criteria", "names",
            help_="One per line, e.g. exclude. PRISMA 2020 asks for the reasons of full-text exclusions."),
    ]


def _extraction() -> list[Setting]:
    tab, p = "Data extraction", ("stages", "extraction")
    pilot, check = "Pilot (the form tried on a few studies)", "Checking the AI records"
    return [
        Setting((*p, "pilot", "size"), "Pilot studies", "int", group=pilot, tab=tab,
                help="JBI: try the form on two or three sources."),
        Setting((*p, "pilot", "reviewers"), "Reviewers in the pilot", "int", group=pilot, tab=tab),
        Setting((*p, "pilot", "field_agreement_threshold"), "Agreement per field at least", "float", group=pilot,
                tab=tab, help="Per required field, the AI against the reviewers' consensus."),
        Setting((*p, "pilot", "max_rounds"), "Pilot rounds at most", "int", group=pilot, tab=tab,
                help="Then the form must be revised by hand."),
        Setting((*p, "run", "verification"), "Checked by a person", "choice", ("every_record", "sample"),
                group=check, tab=tab, help="JBI: one extracts, another verifies."),
        Setting((*p, "run", "sample_fraction"), "Share checked (sample)", "float", group=check, tab=tab),
        Setting((*p, "run", "adjudicate_corrections"), "A disputed correction goes to the adjudicator", "bool",
                group=check, tab=tab),
        Setting((*p, "run", "require_quotes"), "An AI value needs its quote found in the paper", "bool",
                group=check, tab=tab,
                help="Off (default): a value whose quote is not found in the text is kept, and the checker sees "
                     "it marked so. On: such a value counts as not reported and the checker enters it."),
    ]


def _results() -> list[Setting]:
    group, tab = "Tables and figures: which fields of the extraction form", "Results"
    return [
        Setting(("synthesis", "characteristics"), "Characteristics table (one row per included study)", "fields",
                group=group, tab=tab, help="The columns after first author, year, title and journal."),
        Setting(("synthesis", "summarize"), "Summary table (counts and percentages per value)", "fields",
                group=group, tab=tab, help="Each field summarized value by value; a number by median and range."),
        Setting(("synthesis", "figures"), "Charts (results/figures/)", "fields", group=group, tab=tab,
                help="One chart per field, after the PRISMA flow diagram and the studies by year."),
    ]


FIELD_DEFAULTS = {  # what an empty list of fields means
    "synthesis.characteristics": ("every field", lambda f: True),
    "synthesis.summarize": ("every field that is not free text", lambda f: f.type != "text"),
    "synthesis.figures": ("the fields of the summary table", None),
}


def form_fields(project: Project) -> list:
    """The fields of the extraction form: the confirmed one, else protocol/extraction_form.md as
    it stands ([] if neither exists or the file cannot be read)."""
    from lit_review.stages import extraction
    f = extraction.form(project)
    if f is not None:
        return list(f.fields)
    path = project.protocol_dir / extraction.FORM_FILE
    try:
        return extraction.parse_form(path.read_text()) if path.exists() else []
    except ValueError:
        return []


SETTINGS = [
    Setting(("review", "reviewers"), "Reviewers", "names",
            help="At least two; one name per line. Each gets their own sheets."),
    Setting(("review", "adjudicator"), "Adjudicator", help="The third person who decides disagreements."),
    Setting(("protocol", "registration"), "Registration",
            help="e.g. OSF: 10.17605/OSF.IO/XXXXX or a PROSPERO id; empty is listed as a deviation."),
    Setting(("protocol", "prompts"), "Who writes them", "choice", ("ai", "manual"),
            ("The AI, from protocol.md (you then edit them)", "We write them ourselves"),
            group="Screening prompts",
            help="The screening prompts are the instructions the AI screens each paper with: the inclusion and "
                 "exclusion criteria, decision rules and examples (protocol/prompts/abstract.md and fulltext.md). "
                 "The AI: once protocol/protocol.md is written, Protocol: \"AI writes the screening prompts\" "
                 "drafts both; you read and edit them before the lock. Ourselves: you fill in the templates."),
    Setting(("llm", "models", "protocol.prompts"), "Model that writes them", "model", group="Screening prompts",
            help="Used only when the AI writes them, once per draft."),
    Setting(("stages", "appraisal", "tool"), "Risk of bias tool",
            help="Its name for the Methods text, e.g. RoB 2, ROBINS-I; its domains are protocol/appraisal_tool.md.",
            systematic=True),
    *[x for stage in ("abstract", "fulltext") for x in _ai(
        stage, [("reviewer_a", "Model A"), ("reviewer_b", "Model B"), ("judge", "Judge")],
        "Changing the strategy or a model means validating this stage again.")],
    *_ai("extraction", [("extractor_a", "Model A"), ("extractor_b", "Model B"), ("judge", "Judge")],
         "Changing it means piloting again."),
    *_screening("abstract"), *_screening("fulltext"), *_extraction(),
    Setting(("stages", "appraisal", "reviewers_per_paper"), "Reviewers per study", "int", group="Risk of bias",
            tab="Data extraction", systematic=True),
    *_results(),
]


def settings_for(project: Project) -> list[Setting]:
    systematic = project.config.review.type == "systematic"
    return [s for s in SETTINGS if s.systematic is None or s.systematic == systematic]


def read_settings(project: Project) -> dict[str, Any]:
    """The current value of every setting (review.toml over the defaults)."""
    return _values(project.config)


def default_settings() -> dict[str, Any]:
    """The default of every setting (defaults.toml)."""
    return _values(defaults())


def _values(cfg: Config) -> dict[str, Any]:
    raw = cfg.model_dump()
    out = {}
    for s in SETTINGS:
        if s.path[:2] == ("llm", "strategy"):
            out[s.key] = cfg.llm.strategy_for(s.path[2])
            continue
        if s.path[:2] == ("llm", "models"):
            out[s.key] = cfg.llm.model_for(s.path[2])
            continue
        v = raw
        for k in s.path:
            v = v.get(k) if isinstance(v, dict) else None
        out[s.key] = v
    return out


def write_settings(project: Project, values: dict[str, Any]) -> list[str]:
    """Sets the given settings (key -> value) in review.toml, keeping its comments and the rest;
    the settings that changed. ValueError (nothing written) if the result is not valid."""
    path = project.root / CONFIG
    doc = tomlkit.parse(path.read_text())
    old = doc.get("llm", {}).get("strategy")
    if isinstance(old, str):  # one strategy for every task (an older review.toml): one per task
        doc["llm"]["strategy"] = {t: str(old) for t in TASK_NAMES}
    by_key, current, changed = {s.key: s for s in SETTINGS}, read_settings(project), []
    for key, value in values.items():
        s = by_key[key]
        if s.kind in ("names", "fields"):
            value = [x.strip() for x in value if x.strip()]
        elif s.kind == "int":
            value = int(value)
        elif s.kind == "float":
            value = round(float(value), 4)
        elif isinstance(value, str):
            value = value.strip()
        if value == current.get(key):
            continue
        t = doc
        for k in s.path[:-1]:
            if k not in t:
                t[k] = tomlkit.table(True)
            t = t[k]
        t[s.path[-1]] = value
        changed.append(key)
    if not changed:
        return []
    text = tomlkit.dumps(doc)
    check_config(text)
    path.write_text(text)
    return changed


def check_config(text: str) -> None:
    """ValueError if the text is not a valid review.toml."""
    try:
        Config.model_validate(_merge(tomllib.loads(default_text()), tomllib.loads(text)))
    except Exception as e:
        raise ValueError(f"not saved: {e}") from e


def model_names() -> list[str]:
    """The model names of LitKit's registry (empty if it cannot be read)."""
    try:
        from litkit.llm import load_models
        return sorted(load_models())
    except Exception:  # noqa: BLE001 (the field stays free text)
        return []
